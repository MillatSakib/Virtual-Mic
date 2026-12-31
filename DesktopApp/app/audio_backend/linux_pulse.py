"""Fallback Ubuntu/Linux backend for pure PulseAudio systems (uses pactl + pacat)."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading

from .base import VirtualMicBackend


def is_pulse_available() -> bool:
    if shutil.which("pactl") is None or shutil.which("pacat") is None:
        return False
    try:
        res = subprocess.run(
            ["pactl", "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


class LinuxPulseBackend(VirtualMicBackend):
    name = "pulse"

    def __init__(self, display_name: str = "Virtual Mic (Phone)"):
        self._display_name = display_name
        self._sink_name = f"virtualmic_sink_{os.getpid()}"
        self._source_name = f"virtualmic_source_{os.getpid()}"
        self._sink_module_id: str | None = None
        self._source_module_id: str | None = None
        self._pacat_proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._running = False

    @property
    def virtual_device_name(self) -> str:
        return self._display_name

    def start(self, sample_rate: int = 16000) -> None:
        with self._lock:
            self._stop_locked()
            sink_out = subprocess.check_output(
                [
                    "pactl",
                    "load-module",
                    "module-null-sink",
                    f"sink_name={self._sink_name}",
                    "sink_properties=device.description=VirtualMic_Bus",
                ],
                text=True,
                timeout=3.0,
            ).strip()
            self._sink_module_id = sink_out

            src_desc = self._display_name.replace(" ", "_")
            src_out = subprocess.check_output(
                [
                    "pactl",
                    "load-module",
                    "module-virtual-source",
                    f"source_name={self._source_name}",
                    f"master={self._sink_name}.monitor",
                    f"source_properties=device.description={src_desc}",
                ],
                text=True,
                timeout=3.0,
            ).strip()
            self._source_module_id = src_out

            self._pacat_proc = subprocess.Popen(
                [
                    "pacat",
                    "--playback",
                    "--raw",
                    "--format=s16le",
                    f"--rate={int(sample_rate)}",
                    "--channels=1",
                    "--latency-msec=120",
                    f"--device={self._sink_name}",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            self._running = True

    def write_pcm(self, pcm_s16le_mono: bytes) -> None:
        if not pcm_s16le_mono:
            return
        with self._lock:
            if not self._running or not self._pacat_proc or not self._pacat_proc.stdin:
                return
            try:
                self._pacat_proc.stdin.write(pcm_s16le_mono)
            except (BrokenPipeError, OSError):
                pass

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        self._running = False
        if self._pacat_proc:
            try:
                if self._pacat_proc.stdin:
                    self._pacat_proc.stdin.close()
                self._pacat_proc.terminate()
                self._pacat_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._pacat_proc.kill()
                except Exception:
                    pass
            self._pacat_proc = None

        for mod_id in (self._source_module_id, self._sink_module_id):
            if mod_id:
                try:
                    subprocess.run(
                        ["pactl", "unload-module", mod_id],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=2.0,
                        check=False,
                    )
                except Exception:
                    pass
        self._source_module_id = None
        self._sink_module_id = None

    def is_running(self) -> bool:
        with self._lock:
            return self._running and self._pacat_proc is not None and self._pacat_proc.poll() is None
