"""
Windows cross-platform virtual microphone backend using sounddevice (PortAudio/WASAPI).

Outputs audio to a user-installed virtual audio cable such as VB-CABLE ("CABLE Input").
Install VB-CABLE on Windows, select "CABLE Input" here, and choose "CABLE Output"
as your microphone in Discord / Zoom / Chrome / OBS.

Features:
- Callback-driven low-latency ring buffer (40 ms prebuffer, 50 ms target cushion,
  140 ms hard cap — eliminates double-buffering bloat when paired with the adaptive
  jitter buffer while staying smooth on both bare-metal PCs and VirtualBox VMs).
- Prefers Windows Shared Mode default sample rate & stereo L=R duplication first.
- Handles truncated MME 31-char device names seamlessly across host APIs.
- Sample-continuous linear resampler (no 50 Hz chunk-boundary clicks/buzzing).
- Click-free fade-out on underrun (no instant 100 ms mute cliff on single hiccup).
- Cooldown-guarded reopen recovery after Windows sleep/resume or USB replugs.
"""

from __future__ import annotations

import threading
import time

import numpy as np

from .base import VirtualMicBackend

_HOSTAPI_PRIORITY = {
    "windows wasapi": 0,
    "windows directsound": 1,
    "mme": 2,
    "windows wdm-ks": 3,
}
_AUTO_KEYWORDS = ("cable input", "virtual audio cable", "voicemeeter input")


def _resample_pcm16_mono(pcm_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Stateless linear PCM16 mono resampler (kept for compatibility & tests)."""
    out, _ = _resample_pcm16_mono_continuous(pcm_bytes, src_rate, dst_rate, None)
    return out


def _resample_pcm16_mono_continuous(
    pcm_bytes: bytes,
    src_rate: int,
    dst_rate: int,
    prev_sample: float | None = None,
) -> tuple[bytes, float | None]:
    """
    Chunk-boundary-continuous linear PCM16 mono resampler.
    Carries the last input sample across chunks to eliminate 50 Hz clicks/buzzing.
    """
    if not pcm_bytes:
        return b"", prev_sample
    aligned = (len(pcm_bytes) // 2) * 2
    if aligned == 0:
        return b"", prev_sample
    samples = np.frombuffer(pcm_bytes[:aligned], dtype="<i2").astype(np.float32)
    last_val = float(samples[-1])
    if src_rate == dst_rate or src_rate <= 0 or dst_rate <= 0:
        return pcm_bytes[:aligned], last_val

    dst_len = max(1, int(round(samples.size * (float(dst_rate) / float(src_rate)))))
    if prev_sample is None:
        x_old = np.linspace(0.0, 1.0, samples.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, dst_len, endpoint=False)
        resampled = np.interp(x_new, x_old, samples)
    else:
        ext = np.concatenate(([prev_sample], samples))
        ratio = float(src_rate) / float(dst_rate)
        pos = (np.arange(dst_len, dtype=np.float32) + 0.5) * ratio - 0.5 + 1.0
        pos = np.clip(pos, 0.0, float(ext.size - 1))
        idx0 = np.floor(pos).astype(np.int32)
        idx1 = np.minimum(idx0 + 1, ext.size - 1)
        frac = pos - idx0
        resampled = ext[idx0] * (1.0 - frac) + ext[idx1] * frac

    out = np.clip(resampled, -32768.0, 32767.0).astype("<i2").tobytes()
    return out, last_val


def _mono_to_channels(pcm_mono_s16: bytes, channels: int) -> bytes:
    """Duplicate mono int16 PCM cleanly across N output channels (e.g. L=R for stereo VB-CABLE)."""
    if channels <= 1 or not pcm_mono_s16:
        return pcm_mono_s16
    aligned = (len(pcm_mono_s16) // 2) * 2
    if aligned == 0:
        return b""
    mono = np.frombuffer(pcm_mono_s16[:aligned], dtype="<i2")
    return np.repeat(mono[:, None], channels, axis=1).tobytes()


class WindowsWasapiBackend(VirtualMicBackend):
    name = "windows"

    _STREAM_LATENCY_SEC = 0.08
    _PREBUFFER_MS = 40
    _TARGET_BUFFER_MS = 50
    _MAX_BUFFER_MS = 140
    _REOPEN_COOLDOWN_SEC = 2.0

    def __init__(self, output_device_name: str = ""):
        self._output_device_name = output_device_name
        self._stream = None
        self._input_sample_rate = 16000
        self._stream_sample_rate = 48000
        self._channels = 2
        self._device_index: int | None = None
        self._lock = threading.Lock()
        self._buf_lock = threading.Lock()
        self._ring = bytearray()
        self._primed = False
        self._empty_callbacks = 0
        self._last_sample_out = 0
        self._prev_resample_sample: float | None = None
        self._running = False
        self._awaiting_reopen = False
        self._write_errors = 0
        self._next_reopen_at = 0.0

    @property
    def virtual_device_name(self) -> str:
        return self._output_device_name or "VB-CABLE Input (select in Settings)"

    def queued_ms(self) -> float:
        with self._buf_lock:
            frame_bytes = self._channels * 2
            bytes_per_ms = (self._stream_sample_rate * frame_bytes) / 1000.0
            if bytes_per_ms <= 0:
                return 0.0
            return len(self._ring) / bytes_per_ms

    def target_buffer_ms(self) -> float:
        return float(self._TARGET_BUFFER_MS)

    def flush(self) -> None:
        with self._buf_lock:
            self._ring.clear()
            self._primed = False
            self._empty_callbacks = 0
            self._last_sample_out = 0
            self._prev_resample_sample = None

    @classmethod
    def _ranked_output_devices(cls, sd) -> list[tuple[int, dict, str]]:
        devices = sd.query_devices()
        try:
            hostapis = sd.query_hostapis()
        except Exception:
            hostapis = []

        ranked: list[tuple[int, int, dict, str]] = []
        for idx, d in enumerate(devices):
            if d.get("max_output_channels", 0) <= 0:
                continue
            api_name = ""
            api_idx = d.get("hostapi")
            if isinstance(api_idx, int) and 0 <= api_idx < len(hostapis):
                api_name = str(hostapis[api_idx].get("name", ""))
            prio = _HOSTAPI_PRIORITY.get(api_name.lower(), 10)
            ranked.append((prio, idx, d, api_name))

        ranked.sort(key=lambda item: (item[0], item[1]))
        return [(idx, d, api_name) for _prio, idx, d, api_name in ranked]

    @classmethod
    def list_output_devices(cls) -> list[str]:
        try:
            import sounddevice as sd
            seen: set[str] = set()
            result: list[str] = []
            for _idx, d, _api in cls._ranked_output_devices(sd):
                name = str(d.get("name", "")).strip()
                key = name.lower()
                if not name or key in seen:
                    continue
                seen.add(key)
                result.append(name)
            return result
        except Exception:
            return []

    def _resolve_device_candidates(self, sd) -> list[tuple[int, dict]]:
        """Return matching devices ranked across host APIs (WASAPI -> DirectSound -> MME)."""
        ranked = self._ranked_output_devices(sd)
        target = (self._output_device_name or "").strip().lower()
        if target:
            matches = []
            for idx, d, _api in ranked:
                name = str(d.get("name", "")).strip().lower()
                if not name:
                    continue
                # Match both directions to handle MME 31-char truncated names vs full WASAPI names
                if target in name or (len(name) >= 12 and name in target):
                    matches.append((idx, d))
            if matches:
                return matches
        for keyword in _AUTO_KEYWORDS:
            matches = [(idx, d) for idx, d, _api in ranked if keyword in str(d.get("name", "")).lower()]
            if matches:
                self._output_device_name = str(matches[0][1].get("name", ""))
                return matches
        return []

    def _resolve_device(self, sd) -> tuple[int, dict] | None:
        cands = self._resolve_device_candidates(sd)
        return cands[0] if cands else None

    def _audio_callback(self, outdata, frames: int, _time_info, _status) -> None:
        """Real-time PortAudio pull callback — drains aligned frames smoothly on hardware clock."""
        ch = self._channels
        frame_bytes = ch * 2
        need = frames * frame_bytes
        if need <= 0:
            return

        with self._buf_lock:
            avail = len(self._ring)
            if not self._primed or avail < frame_bytes:
                self._empty_callbacks += 1
                if self._empty_callbacks >= 2:
                    self._primed = False
                out = self._fade_silence_locked(need, ch)
            elif avail >= need:
                self._empty_callbacks = 0
                out = bytes(self._ring[:need])
                del self._ring[:need]
                if need >= 2:
                    self._last_sample_out = int.from_bytes(out[-2:], "little", signed=True)
            else:
                usable = (avail // frame_bytes) * frame_bytes
                tail = bytes(self._ring[:usable])
                del self._ring[:usable]
                if usable >= 2:
                    self._last_sample_out = int.from_bytes(tail[-2:], "little", signed=True)
                out = tail + self._fade_silence_locked(need - usable, ch)
                self._empty_callbacks += 1
                if self._empty_callbacks >= 2:
                    self._primed = False

        target_len = len(outdata)
        if len(out) == target_len:
            outdata[:] = out
        elif len(out) > target_len:
            outdata[:] = out[:target_len]
        else:
            outdata[:] = out + bytes(target_len - len(out))

    def _fade_silence_locked(self, need: int, channels: int) -> bytes:
        if need <= 0:
            return b""
        if self._last_sample_out == 0:
            return bytes(need)
        frame_bytes = channels * 2
        total_frames = need // frame_bytes
        fade_frames = min(total_frames, 48)
        out = bytearray(need)
        start = self._last_sample_out
        for i in range(fade_frames):
            val = int(start * (1.0 - (i + 1) / fade_frames))
            b = val.to_bytes(2, "little", signed=True)
            base = i * frame_bytes
            for c in range(channels):
                out[base + c * 2 : base + c * 2 + 2] = b
        self._last_sample_out = 0
        return bytes(out)

    def _open_stream_locked(self, sd, idx: int, dev_info: dict, input_sr: int) -> None:
        candidates: list[int] = []
        default_sr = int(round(float(dev_info.get("default_samplerate") or 0)))
        for sr in (default_sr, int(input_sr), 48000, 44100):
            if sr > 0 and sr not in candidates:
                candidates.append(sr)

        max_ch = int(dev_info.get("max_output_channels") or 1)
        ch_candidates = [2, 1] if max_ch >= 2 else [1]

        last_exc: Exception | None = None
        for sr in candidates:
            for ch in ch_candidates:
                try:
                    with self._buf_lock:
                        self._ring.clear()
                        self._primed = False
                        self._empty_callbacks = 0
                        self._last_sample_out = 0
                        self._prev_resample_sample = None
                        self._channels = ch
                    stream = sd.RawOutputStream(
                        samplerate=sr,
                        blocksize=0,
                        channels=ch,
                        dtype="int16",
                        device=idx,
                        latency=self._STREAM_LATENCY_SEC,
                        callback=self._audio_callback,
                    )
                    stream.start()
                    self._stream = stream
                    self._device_index = idx
                    self._input_sample_rate = int(input_sr)
                    self._stream_sample_rate = sr
                    self._running = True
                    self._awaiting_reopen = False
                    self._write_errors = 0
                    self._next_reopen_at = 0.0
                    return
                except Exception as exc:
                    last_exc = exc

        raise RuntimeError(f"Could not open Windows audio device '{self._output_device_name}': {last_exc}")

    def _open_with_fallback_locked(self, sd, input_sr: int) -> None:
        candidates = self._resolve_device_candidates(sd)
        if not candidates:
            raise RuntimeError(
                "No virtual audio cable found. Install VB-CABLE (vb-audio.com/Cable) "
                "and select 'CABLE Input' in Settings (use 'CABLE Output' as your mic)."
            )
        last_exc: Exception | None = None
        for idx, dev_info in candidates:
            try:
                self._open_stream_locked(sd, idx, dev_info, int(input_sr))
                return
            except Exception as exc:
                last_exc = exc
        raise RuntimeError(f"Could not open Windows audio device '{self._output_device_name}': {last_exc}")

    def start(self, sample_rate: int = 16000) -> None:
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError(
                "Windows backend requires 'sounddevice'. Run: pip install sounddevice"
            ) from exc

        with self._lock:
            self._stop_locked()
            self._next_reopen_at = 0.0
            self._open_with_fallback_locked(sd, int(sample_rate))

    def write_pcm(self, pcm_s16le_mono: bytes) -> None:
        if not pcm_s16le_mono:
            return
        with self._lock:
            if not self._running:
                return
            # Cooldown-guarded reopen recovery after Windows sleep/resume or VirtualBox reset
            if self._stream is None or (hasattr(self._stream, "active") and not self._stream.active):
                self._write_errors += 1
                now = time.monotonic()
                if (self._stream is None or self._write_errors >= 5) and now >= self._next_reopen_at:
                    self._next_reopen_at = now + self._REOPEN_COOLDOWN_SEC
                    self._try_reopen_locked()
                return

            resampled, self._prev_resample_sample = _resample_pcm16_mono_continuous(
                pcm_s16le_mono,
                self._input_sample_rate,
                self._stream_sample_rate,
                self._prev_resample_sample,
            )
            payload = _mono_to_channels(resampled, self._channels)
            if not payload:
                return

            frame_bytes = self._channels * 2
            bytes_per_ms = (self._stream_sample_rate * frame_bytes) / 1000.0
            prime_bytes = int(self._PREBUFFER_MS * bytes_per_ms)
            max_bytes = int(self._MAX_BUFFER_MS * bytes_per_ms)

            with self._buf_lock:
                self._ring.extend(payload)
                if len(self._ring) > max_bytes:
                    excess = len(self._ring) - max_bytes
                    drop = (excess // frame_bytes) * frame_bytes
                    if drop > 0:
                        del self._ring[:drop]
                if not self._primed and len(self._ring) >= prime_bytes:
                    self._primed = True
                    self._empty_callbacks = 0
            self._write_errors = 0
            self._next_reopen_at = 0.0

    def _try_reopen_locked(self) -> None:
        try:
            import sounddevice as sd
            sr = self._input_sample_rate
            self._stop_locked()
            self._open_with_fallback_locked(sd, sr)
        except Exception:
            # Stay alive in retry state so next cooldown tick can recover after device wakes up
            self._running = True
            self._awaiting_reopen = True

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        self._running = False
        self._awaiting_reopen = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        with self._buf_lock:
            self._ring.clear()
            self._primed = False
            self._empty_callbacks = 0
            self._last_sample_out = 0
            self._prev_resample_sample = None

    def is_running(self) -> bool:
        with self._lock:
            return self._running and (self._stream is not None or self._awaiting_reopen)
