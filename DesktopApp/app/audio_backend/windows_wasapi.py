"""
Windows cross-platform virtual microphone backend using sounddevice (PortAudio/WASAPI).

Outputs audio to a user-installed virtual audio cable such as VB-CABLE ("CABLE Input").
Install VB-CABLE on Windows, select "CABLE Input" here, and choose "CABLE Output"
as your microphone in Discord / Zoom / Chrome / OBS.

Features:
- Prefers WASAPI host API (low latency, reliable shared mode) and deduplicates
  MME / DirectSound / WDM-KS duplicates in list_output_devices().
- Auto-falls back to the device's default sample rate (e.g. 48000 Hz) with fast
  linear PCM resampling if the driver rejects 16000 Hz directly.
- Attempts a controlled single reopen recovery if VB-CABLE is reconfigured or
  Windows wakes from sleep.
"""

from __future__ import annotations

import threading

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
    if not pcm_bytes or src_rate == dst_rate or src_rate <= 0 or dst_rate <= 0:
        return pcm_bytes
    aligned = (len(pcm_bytes) // 2) * 2
    if aligned == 0:
        return b""
    samples = np.frombuffer(pcm_bytes[:aligned], dtype="<i2").astype(np.float32)
    dst_len = max(1, int(round(samples.size * (float(dst_rate) / float(src_rate)))))
    x_old = np.linspace(0.0, 1.0, samples.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, dst_len, endpoint=False)
    resampled = np.interp(x_new, x_old, samples)
    return np.clip(resampled, -32768.0, 32767.0).astype("<i2").tobytes()


class WindowsWasapiBackend(VirtualMicBackend):
    name = "windows"

    def __init__(self, output_device_name: str = ""):
        self._output_device_name = output_device_name
        self._stream = None
        self._input_sample_rate = 16000
        self._stream_sample_rate = 16000
        self._device_index: int | None = None
        self._lock = threading.Lock()
        self._running = False
        self._write_errors = 0
        self._reopen_attempted = False

    @property
    def virtual_device_name(self) -> str:
        return self._output_device_name or "VB-CABLE Input (select in Settings)"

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

    def _resolve_device(self, sd) -> tuple[int, dict] | None:
        ranked = self._ranked_output_devices(sd)
        target = (self._output_device_name or "").strip().lower()
        if target:
            for idx, d, _api in ranked:
                if target in str(d.get("name", "")).lower():
                    return idx, d
        for keyword in _AUTO_KEYWORDS:
            for idx, d, _api in ranked:
                if keyword in str(d.get("name", "")).lower():
                    self._output_device_name = str(d.get("name", ""))
                    return idx, d
        return None

    def _open_stream_locked(self, sd, idx: int, dev_info: dict, input_sr: int) -> None:
        candidates = [int(input_sr)]
        default_sr = int(round(float(dev_info.get("default_samplerate") or 0)))
        if default_sr > 0 and default_sr not in candidates:
            candidates.append(default_sr)
        for fallback in (48000, 44100):
            if fallback not in candidates:
                candidates.append(fallback)

        last_exc: Exception | None = None
        for sr in candidates:
            try:
                blocksize = max(128, int(sr * 0.020))  # 20 ms chunks
                stream = sd.RawOutputStream(
                    samplerate=sr,
                    blocksize=blocksize,
                    channels=1,
                    dtype="int16",
                    device=idx,
                    latency="low",
                )
                stream.start()
                self._stream = stream
                self._device_index = idx
                self._input_sample_rate = int(input_sr)
                self._stream_sample_rate = sr
                self._running = True
                self._write_errors = 0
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
            self._reopen_attempted = False
            resolved = self._resolve_device(sd)
            if resolved is None:
                raise RuntimeError(
                    "No virtual audio cable found. Install VB-CABLE (vb-audio.com/Cable) "
                    "and select 'CABLE Input' in Settings (use 'CABLE Output' as your mic)."
                )
            idx, dev_info = resolved
            self._open_stream_locked(sd, idx, dev_info, int(sample_rate))

    def write_pcm(self, pcm_s16le_mono: bytes) -> None:
        if not pcm_s16le_mono:
            return
        with self._lock:
            if not self._running or self._stream is None:
                return
            payload = _resample_pcm16_mono(
                pcm_s16le_mono,
                self._input_sample_rate,
                self._stream_sample_rate,
            )
            if not payload:
                return
            try:
                self._stream.write(payload)
                self._write_errors = 0
                self._reopen_attempted = False
            except Exception:
                self._write_errors += 1
                if self._write_errors >= 5 and not self._reopen_attempted:
                    self._reopen_attempted = True
                    self._try_reopen_locked()

    def _try_reopen_locked(self) -> None:
        try:
            import sounddevice as sd
            sr = self._input_sample_rate
            self._stop_locked()
            resolved = self._resolve_device(sd)
            if resolved is not None:
                self._open_stream_locked(sd, resolved[0], resolved[1], sr)
        except Exception:
            self._running = False

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def is_running(self) -> bool:
        with self._lock:
            return self._running and self._stream is not None
