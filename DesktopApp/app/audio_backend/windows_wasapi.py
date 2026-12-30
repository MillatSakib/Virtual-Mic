"""
Windows cross-platform virtual microphone backend using sounddevice (PortAudio/WASAPI).

Outputs audio to a user-installed virtual audio cable such as VB-CABLE ("CABLE Input").
Install VB-CABLE on Windows, select "CABLE Input" here, and choose "CABLE Output"
as your microphone in Discord / Zoom / Chrome / OBS.
"""

from __future__ import annotations

import threading

from .base import VirtualMicBackend


class WindowsWasapiBackend(VirtualMicBackend):
    name = "windows"

    def __init__(self, output_device_name: str = ""):
        self._output_device_name = output_device_name
        self._stream = None
        self._lock = threading.Lock()
        self._running = False

    @property
    def virtual_device_name(self) -> str:
        return self._output_device_name or "VB-CABLE Input (select in Settings)"

    @classmethod
    def list_output_devices(cls) -> list[str]:
        try:
            import sounddevice as sd
            devices = sd.query_devices()
            return [
                d["name"]
                for d in devices
                if d.get("max_output_channels", 0) > 0
            ]
        except Exception:
            return []

    def _resolve_device_index(self) -> int | None:
        import sounddevice as sd
        devices = sd.query_devices()
        target = (self._output_device_name or "").strip().lower()
        if target:
            for idx, d in enumerate(devices):
                if d.get("max_output_channels", 0) > 0 and target in d["name"].lower():
                    return idx
        # Auto-detect VB-CABLE / Virtual Audio Cable
        for keyword in ("cable input", "virtual audio cable", "voicemeeter input"):
            for idx, d in enumerate(devices):
                if d.get("max_output_channels", 0) > 0 and keyword in d["name"].lower():
                    self._output_device_name = d["name"]
                    return idx
        return None

    def start(self, sample_rate: int = 16000) -> None:
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError(
                "Windows backend requires 'sounddevice'. Run: pip install sounddevice"
            ) from exc

        with self._lock:
            self._stop_locked()
            idx = self._resolve_device_index()
            if idx is None:
                raise RuntimeError(
                    "No virtual audio cable found. Install VB-CABLE (vb-audio.com/Cable) "
                    "and select 'CABLE Input' in Settings."
                )
            self._stream = sd.RawOutputStream(
                samplerate=int(sample_rate),
                channels=1,
                dtype="int16",
                device=idx,
                latency="low",
            )
            self._stream.start()
            self._running = True

    def write_pcm(self, pcm_s16le_mono: bytes) -> None:
        if not pcm_s16le_mono:
            return
        with self._lock:
            if self._running and self._stream is not None:
                try:
                    self._stream.write(pcm_s16le_mono)
                except Exception:
                    pass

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
