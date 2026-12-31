"""
Thread-safe bounded jitter buffer with adaptive continuous clock-drift regulation.

Guarantees:
- Smooth playback absorption of mobile internet jitter (~40-260 ms target).
- Adaptive continuous drift compensation (gentle +-1% to +-6% linear rate nudge
  with cross-chunk sample continuity) so phone-vs-PC crystal clock skew and brief
  OS scheduling hiccups NEVER pin the buffer at its ceiling or drop speech words.
- Zero-copy bit-exact fast path when buffered latency sits inside the healthy deadband.
- Bounded emergency maximum latency: trims back near target_ms on huge sleep/burst
  spikes instead of remaining stuck overflowing at max_ms.
- Click-free underrun handling (gentle fade to silence rather than hard cuts).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import threading

import numpy as np


@dataclass(slots=True)
class JitterStats:
    received_frames: int = 0
    played_frames: int = 0
    dropped_late_frames: int = 0
    underrun_frames: int = 0
    seq_gaps: int = 0
    buffered_ms: float = 0.0
    backend_buffered_ms: float = 0.0
    target_ms: int = 120
    max_ms: int = 360
    drift_ratio: float = 1.0


class AdaptiveJitterBuffer:
    def __init__(self, target_ms: int = 120, max_ms: int | None = None, sample_rate: int = 16000):
        self._lock = threading.Lock()
        self._target_ms = max(20, min(260, int(target_ms)))
        self._explicit_max_ms = int(max_ms) if max_ms is not None else None
        self._max_ms = self._compute_max_ms(self._target_ms, self._explicit_max_ms)
        self._sample_rate = max(8000, int(sample_rate))
        self._queue: deque[bytes] = deque()
        self._queued_bytes = 0
        self._primed = False
        self._partial_underruns = 0
        self._last_seq: int | None = None
        self._last_sample: int = 0
        self._resample_prev_sample: float | None = None
        self._drift_ratio: float = 1.0
        self._drift_integral: float = 0.0
        self._backend_buffered_ms: float = 0.0

        self.received_frames = 0
        self.played_frames = 0
        self.dropped_late_frames = 0
        self.underrun_frames = 0
        self.seq_gaps = 0

    @staticmethod
    def _compute_max_ms(target_ms: int, explicit_max_ms: int | None) -> int:
        if explicit_max_ms is not None:
            return max(target_ms * 2, explicit_max_ms)
        return max(target_ms + 180, 320)

    def _bytes_per_ms(self) -> float:
        return (self._sample_rate * 2) / 1000.0

    def set_sample_rate(self, sample_rate: int) -> None:
        with self._lock:
            sr = max(8000, int(sample_rate))
            if sr != self._sample_rate:
                self._sample_rate = sr
                self._reset_locked()

    def set_target_ms(self, target_ms: int) -> None:
        with self._lock:
            self._target_ms = max(20, min(260, int(target_ms)))
            self._explicit_max_ms = None
            self._max_ms = self._compute_max_ms(self._target_ms, None)

    def reset(self) -> None:
        with self._lock:
            self._reset_locked()

    def reset_stats(self) -> None:
        with self._lock:
            self.received_frames = 0
            self.played_frames = 0
            self.dropped_late_frames = 0
            self.underrun_frames = 0
            self.seq_gaps = 0

    def _reset_locked(self) -> None:
        self._queue.clear()
        self._queued_bytes = 0
        self._primed = False
        self._partial_underruns = 0
        self._last_seq = None
        self._last_sample = 0
        self._resample_prev_sample = None
        self._drift_ratio = 1.0
        self._drift_integral = 0.0
        self._backend_buffered_ms = 0.0

    def push(self, pcm_bytes: bytes, seq: int | None = None) -> None:
        if not pcm_bytes:
            return
        aligned = (len(pcm_bytes) // 2) * 2
        if aligned == 0:
            return
        if aligned != len(pcm_bytes):
            pcm_bytes = pcm_bytes[:aligned]

        with self._lock:
            self.received_frames += 1
            if seq is not None:
                if self._last_seq is not None:
                    # Treat seq=0 restart after reconnect/takeover as a fresh sequence
                    if seq == 0 and self._last_seq > 5:
                        self._drift_ratio = 1.0
                        self._drift_integral = 0.0
                        self._resample_prev_sample = None
                    else:
                        expected = (self._last_seq + 1) & 0xFFFFFFFF
                        if seq != expected:
                            delta = (seq - expected) & 0xFFFFFFFF
                            if delta < 1000:
                                self.seq_gaps += delta
                self._last_seq = seq

            self._queue.append(pcm_bytes)
            self._queued_bytes += len(pcm_bytes)

            # Emergency ceiling fuse: trim back near target_ms + 40 ms instead of staying
            # pinned right against max_ms overflowing continuously.
            bpm = self._bytes_per_ms()
            max_bytes = int(self._max_ms * bpm)
            if self._queued_bytes > max_bytes and len(self._queue) > 1:
                trim_goal = min(max_bytes, int((self._target_ms + 40) * bpm))
                while self._queued_bytes > trim_goal and len(self._queue) > 1:
                    old = self._queue.popleft()
                    self._queued_bytes -= len(old)
                    self.dropped_late_frames += 1
                # Re-sync resampler reference cleanly after emergency trim
                self._resample_prev_sample = None
                self._drift_ratio = 1.0

            target_bytes = int(self._target_ms * bpm)
            if not self._primed and self._queued_bytes >= target_bytes:
                self._primed = True

    def _pop_exact_locked(self, num_bytes: int) -> bytes:
        """Pop exact byte count (caller guarantees _queued_bytes >= num_bytes)."""
        head = self._queue[0]
        if len(head) == num_bytes:
            self._queue.popleft()
            self._queued_bytes -= num_bytes
            return head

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
        return bytes(out)

    def _compute_drift_ratio_locked(
        self,
        external_queued_ms: float,
        external_target_ms: float,
    ) -> float:
        bpm = self._bytes_per_ms()
        jitter_ms = (self._queued_bytes / bpm) if bpm > 0 else 0.0
        ext_excess = max(-external_target_ms, external_queued_ms - external_target_ms)
        excess_ms = (jitter_ms - self._target_ms) + ext_excess

        # Healthy deadband keeps bit-exact ratio=1.0 when clock skew is already compensated.
        # Gentle integral term learns constant phone-vs-PC crystal skew so steady-state
        # buffer stays centered near target_ms even under sustained +-2% drift.
        if abs(excess_ms) > 15.0 and (excess_ms > 0.0 or jitter_ms >= 25.0):
            clamped_err = max(-150.0, min(150.0, excess_ms))
            self._drift_integral = max(-0.025, min(0.035, self._drift_integral + clamped_err * 0.000018))

        if -30.0 <= excess_ms <= 35.0:
            p_term = 0.0
        elif excess_ms > 35.0:
            if excess_ms <= 140.0:
                p_term = 0.005 + ((excess_ms - 35.0) / 105.0) * 0.030
            else:
                p_term = min(1.060 - 1.0, 0.035 + ((excess_ms - 140.0) / 100.0) * 0.025)
        else:
            if jitter_ms >= 25.0:
                deficit = min(1.0, (-excess_ms - 30.0) / 60.0)
                p_term = -deficit * 0.015
            else:
                p_term = 0.0

        # Near-zero integral leak when completely empty/critical to prevent fighting underruns
        if jitter_ms < 25.0 and excess_ms < -30.0:
            target_ratio = 1.0
        else:
            target_ratio = max(0.975, min(1.060, 1.0 + self._drift_integral + p_term))

        if target_ratio == 1.0 and abs(self._drift_ratio - 1.0) < 0.003:
            self._drift_ratio = 1.0
        else:
            self._drift_ratio += (target_ratio - self._drift_ratio) * 0.18
        return self._drift_ratio

    def _resample_continuous(self, src_bytes: bytes, dst_samples: int) -> bytes:
        samples = np.frombuffer(src_bytes, dtype="<i2").astype(np.float32)
        if samples.size == 0 or dst_samples <= 0:
            return bytes(max(0, dst_samples) * 2)
        last_val = float(samples[-1])
        prev = self._resample_prev_sample
        self._resample_prev_sample = last_val

        if prev is None:
            x_old = np.linspace(0.0, 1.0, samples.size, endpoint=False)
            x_new = np.linspace(0.0, 1.0, dst_samples, endpoint=False)
            out_f = np.interp(x_new, x_old, samples)
        else:
            ext = np.concatenate(([prev], samples))
            ratio = float(samples.size) / float(dst_samples)
            pos = (np.arange(dst_samples, dtype=np.float32) + 0.5) * ratio - 0.5 + 1.0
            pos = np.clip(pos, 0.0, float(ext.size - 1))
            idx0 = np.floor(pos).astype(np.int32)
            idx1 = np.minimum(idx0 + 1, ext.size - 1)
            frac = pos - idx0
            out_f = ext[idx0] * (1.0 - frac) + ext[idx1] * frac

        return np.clip(out_f, -32768.0, 32767.0).astype("<i2").tobytes()

    def pop_chunk(self, num_bytes: int) -> tuple[bytes, bool]:
        """Exact bit-preserving pop (zero drift adjustment). Returns (pcm_bytes, is_real_audio)."""
        num_bytes = (num_bytes // 2) * 2
        if num_bytes <= 0:
            return b"", False

        with self._lock:
            if not self._primed or self._queued_bytes < num_bytes:
                if self._queued_bytes == 0:
                    self._primed = False
                    self._partial_underruns = 0
                else:
                    self._partial_underruns += 1
                    if self._partial_underruns >= 2:
                        self._primed = False
                        self._partial_underruns = 0
                self._resample_prev_sample = None
                self.underrun_frames += 1
                return self._fade_silence_locked(num_bytes), False

            self._partial_underruns = 0
            out = self._pop_exact_locked(num_bytes)
            if len(out) >= 2:
                self._last_sample = int.from_bytes(out[-2:], "little", signed=True)
                self._resample_prev_sample = float(self._last_sample)
            self.played_frames += 1
            return out, True

    def pop_chunk_adaptive(
        self,
        num_bytes: int,
        external_queued_ms: float = 0.0,
        external_target_ms: float = 0.0,
    ) -> tuple[bytes, bool]:
        """
        Adaptive drift-compensated pop for real-time playout loops.
        Keeps combined (jitter + backend) latency centered around target_ms without
        dropping speech words or introducing audible clicks.
        """
        num_bytes = (num_bytes // 2) * 2
        if num_bytes <= 0:
            return b"", False

        dst_samples = num_bytes // 2
        with self._lock:
            self._backend_buffered_ms = max(0.0, float(external_queued_ms))
            if not self._primed or self._queued_bytes < num_bytes:
                if self._queued_bytes == 0:
                    self._primed = False
                    self._partial_underruns = 0
                else:
                    self._partial_underruns += 1
                    if self._partial_underruns >= 2:
                        self._primed = False
                        self._partial_underruns = 0
                self._resample_prev_sample = None
                self._drift_ratio = 1.0
                self.underrun_frames += 1
                return self._fade_silence_locked(num_bytes), False

            self._partial_underruns = 0
            ratio = self._compute_drift_ratio_locked(external_queued_ms, external_target_ms)

            # Fast zero-copy path when inside healthy latency deadband
            src_samples = int(round(dst_samples * ratio))
            src_samples = max(2, min(src_samples, self._queued_bytes // 2))

            if ratio == 1.0 or src_samples == dst_samples:
                out = self._pop_exact_locked(num_bytes)
                if len(out) >= 2:
                    self._last_sample = int.from_bytes(out[-2:], "little", signed=True)
                    self._resample_prev_sample = float(self._last_sample)
            else:
                src_bytes = self._pop_exact_locked(src_samples * 2)
                out = self._resample_continuous(src_bytes, dst_samples)
                if len(out) >= 2:
                    self._last_sample = int.from_bytes(out[-2:], "little", signed=True)

            self.played_frames += 1
            return out, True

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
                backend_buffered_ms=self._backend_buffered_ms,
                target_ms=self._target_ms,
                max_ms=self._max_ms,
                drift_ratio=self._drift_ratio,
            )
