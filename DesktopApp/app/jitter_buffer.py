"""
Thread-safe bounded jitter buffer for real-time reliable TCP/WebSocket PCM frames.

Guarantees:
- Smooth playback absorption of mobile internet jitter (~40-160 ms target).
- Bounded maximum latency: drops oldest frames if lag exceeds max_buffer_ms
  so audio never drifts seconds behind live speech.
- Click-free underrun handling (gentle fade to silence rather than hard cuts).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import threading


@dataclass(slots=True)
class JitterStats:
    received_frames: int = 0
    played_frames: int = 0
    dropped_late_frames: int = 0
    underrun_frames: int = 0
    seq_gaps: int = 0
    buffered_ms: float = 0.0
    target_ms: int = 60


class AdaptiveJitterBuffer:
    def __init__(self, target_ms: int = 120, max_ms: int = 360, sample_rate: int = 16000):
        self._lock = threading.Lock()
        self._target_ms = max(20, min(260, int(target_ms)))
        self._max_ms = max(self._target_ms * 2, int(max_ms))
        self._sample_rate = sample_rate
        self._queue: deque[bytes] = deque()
        self._queued_bytes = 0
        self._primed = False
        self._last_seq: int | None = None
        self._last_sample: int = 0

        self.received_frames = 0
        self.played_frames = 0
        self.dropped_late_frames = 0
        self.underrun_frames = 0
        self.seq_gaps = 0

    def _bytes_per_ms(self) -> float:
        return (self._sample_rate * 2) / 1000.0

    def set_sample_rate(self, sample_rate: int) -> None:
        with self._lock:
            if sample_rate != self._sample_rate:
                self._sample_rate = sample_rate
                self._reset_locked()

    def set_target_ms(self, target_ms: int) -> None:
        with self._lock:
            self._target_ms = max(20, min(260, int(target_ms)))
            self._max_ms = max(self._target_ms + 180, 360)

    def reset(self) -> None:
        with self._lock:
            self._reset_locked()

    def _reset_locked(self) -> None:
        self._queue.clear()
        self._queued_bytes = 0
        self._primed = False
        self._last_seq = None
        self._last_sample = 0

    def push(self, pcm_bytes: bytes, seq: int | None = None) -> None:
        if not pcm_bytes:
            return
        with self._lock:
            self.received_frames += 1
            if seq is not None:
                if self._last_seq is not None:
                    expected = (self._last_seq + 1) & 0xFFFFFFFF
                    if seq != expected:
                        # Count gaps (ignore resets to 0 on new stream)
                        delta = (seq - expected) & 0xFFFFFFFF
                        if delta < 1000:
                            self.seq_gaps += delta
                self._last_seq = seq

            self._queue.append(pcm_bytes)
            self._queued_bytes += len(pcm_bytes)

            # Enforce hard upper bound to prevent runaway latency
            max_bytes = int(self._max_ms * self._bytes_per_ms())
            while self._queued_bytes > max_bytes and len(self._queue) > 1:
                old = self._queue.popleft()
                self._queued_bytes -= len(old)
                self.dropped_late_frames += 1

            target_bytes = int(self._target_ms * self._bytes_per_ms())
            if not self._primed and self._queued_bytes >= target_bytes:
                self._primed = True

    def pop_chunk(self, num_bytes: int) -> tuple[bytes, bool]:
        """Returns (pcm_bytes_of_exact_length, is_real_audio)."""
        if num_bytes <= 0:
            return b"", False

        with self._lock:
            if not self._primed or self._queued_bytes < num_bytes:
                if self._queued_bytes == 0:
                    self._primed = False
                self.underrun_frames += 1
                return self._fade_silence_locked(num_bytes), False

            # Zero-copy fast path for exact frame-size matches (common 640-byte case)
            head = self._queue[0]
            if len(head) == num_bytes:
                self._queue.popleft()
                self._queued_bytes -= num_bytes
                if num_bytes >= 2:
                    self._last_sample = int.from_bytes(head[-2:], "little", signed=True)
                self.played_frames += 1
                return head, True

            out = bytearray()
            while len(out) < num_bytes and self._queue:
                head = self._queue[0]
                need = num_bytes - len(out)
                if len(head) <= need:
                    out.extend(head)
                    self._queue.popleft()
                    self._queued_bytes -= len(head)
                else:
                    out.extend(head[:need])
                    self._queue[0] = head[need:]
                    self._queued_bytes -= need

            if len(out) < num_bytes:
                out.extend(bytes(num_bytes - len(out)))

            if len(out) >= 2:
                self._last_sample = int.from_bytes(out[-2:], "little", signed=True)
            self.played_frames += 1
            return bytes(out), True

    def _fade_silence_locked(self, num_bytes: int) -> bytes:
        if self._last_sample == 0:
            return bytes(num_bytes)
        samples = num_bytes // 2
        if samples <= 0:
            return bytes(num_bytes)
        fade_len = min(samples, 64)
        out = bytearray(num_bytes)
        start = self._last_sample
        for i in range(fade_len):
            val = int(start * (1.0 - (i + 1) / fade_len))
            out[i * 2 : i * 2 + 2] = val.to_bytes(2, "little", signed=True)
        self._last_sample = 0
        return bytes(out)

    def stats(self) -> JitterStats:
        with self._lock:
            bpm = self._bytes_per_ms()
            buf_ms = (self._queued_bytes / bpm) if bpm > 0 else 0.0
            return JitterStats(
                received_frames=self.received_frames,
                played_frames=self.played_frames,
                dropped_late_frames=self.dropped_late_frames,
                underrun_frames=self.underrun_frames,
                seq_gaps=self.seq_gaps,
                buffered_ms=buf_ms,
                target_ms=self._target_ms,
            )
