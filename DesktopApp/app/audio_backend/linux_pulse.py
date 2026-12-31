"""Fallback Ubuntu/Linux backend for pure PulseAudio systems (uses pactl + pacat)."""

from __future__ import annotations

import atexit
import os
import select
import shutil
import subprocess
import threading
import time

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

    _RESTART_COOLDOWN_SEC = 1.5

    def __init__(self, display_name: str = "Virtual Mic (Phone)"):
        self._display_name = display_name
        self._sink_name = f"virtualmic_sink_{os.getpid()}"
        self._source_name = f"virtualmic_source_{os.getpid()}"
        self._sink_module_id: str | None = None
        self._source_module_id: str | None = None
        self._pacat_proc: subprocess.Popen | None = None
        self._sample_rate = 16000
        self._next_restart_at = 0.0
        self._lock = threading.Lock()
        self._running = False
        atexit.register(self.stop)

    @property
    def virtual_device_name(self) -> str:
        return self._display_name

    def _start_pacat_locked(self, sample_rate: int) -> None:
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

    def start(self, sample_rate: int = 16000) -> None:
        with self._lock:
            self._stop_locked()
            self._sample_rate = int(sample_rate)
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

            self._start_pacat_locked(self._sample_rate)
            self._running = True

    def write_pcm(self, pcm_s16le_mono: bytes) -> None:
        if not pcm_s16le_mono:
            return
        with self._lock:
            if not self._running:
                return
            now = time.monotonic()
            if self._pacat_proc is None or self._pacat_proc.poll() is not None:
                if now < self._next_restart_at:
                    return
                self._next_restart_at = now + self._RESTART_COOLDOWN_SEC
                try:
                    self._start_pacat_locked(self._sample_rate)
                except Exception:
                    return
            proc = self._pacat_proc
            if not proc or not proc.stdin:
                return
            try:
                fd = proc.stdin.fileno()
                _, writable, _ = select.select([], [fd], [], 0.010)
                if not writable:
                    return
                os.write(fd, memoryview(pcm_s16le_mono))
            except (BrokenPipeError, OSError, ValueError):
                self._terminate_pacat_locked()
                self._next_restart_at = time.monotonic() + self._RESTART_COOLDOWN_SEC

    def _terminate_pacat_locked(self) -> None:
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

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        self._running = False
        self._terminate_pacat_locked()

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
