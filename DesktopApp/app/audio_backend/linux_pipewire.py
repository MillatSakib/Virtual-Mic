"""
Primary Ubuntu virtual microphone backend using native PipeWire (zero sudo, zero kernel module).

Creates a single clean virtual microphone node via support.null-audio-sink with
media.class=Audio/Source/Virtual (so it appears under Microphones in Chrome, Meet, Zoom,
Discord, OBS, and Ubuntu Sound Settings WITHOUT creating a fake speaker output sink!).

Streams raw s16le mono PCM via an isolated pw-cat feeder (--target=0, node.autoconnect=false)
explicitly linked into <source>:input_MONO via pw-link — ensuring phone audio never leaks
to the user's speakers even momentarily. Uses unique feeder names on rate switches,
non-blocking POSIX pipe writes, link retry, and restart cooldowns so PipeWire hiccups
never stall the playout loop or spawn fork-bombs.
"""

from __future__ import annotations

import atexit
import json
import os
import select
import shutil
import subprocess
import threading
import time

from .base import VirtualMicBackend


def is_pipewire_available() -> bool:
    for tool in ("pw-cli", "pw-cat", "pw-link", "pw-dump"):
        if shutil.which(tool) is None:
            return False
    try:
        res = subprocess.run(
            ["pw-cli", "info", "0"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


class LinuxPipeWireBackend(VirtualMicBackend):
    name = "pipewire"

    _RESTART_COOLDOWN_SEC = 1.5
    _LINK_RETRY_SEC = 1.0

    def __init__(self, display_name: str = "Virtual Mic (Phone)"):
        self._display_name = display_name
        self._pid = os.getpid()
        self._suffix = f"{self._pid}_{int(time.time() * 1000) % 100000}"
        self._source_node_name = f"virtualmic_source_{self._suffix}"
        self._feeder_gen = 0
        self._feeder_node_name = f"virtualmic_feeder_{self._suffix}_0"
        self._source_node_id: int | None = None
        self._player_proc: subprocess.Popen | None = None
        self._sample_rate = 16000
        self._linked = False
        self._next_restart_at = 0.0
        self._next_link_try_at = 0.0
        self._lock = threading.Lock()
        self._running = False
        atexit.register(self.stop)

    @property
    def source_node_name(self) -> str:
        return self._source_node_name

    @property
    def virtual_device_name(self) -> str:
        return self._display_name

    def start(self, sample_rate: int = 16000) -> None:
        with self._lock:
            new_rate = int(sample_rate)
            # Fast path: keep existing PipeWire virtual mic node alive when switching sample rate
            if self._source_node_id is not None and self._node_exists(self._source_node_id):
                if new_rate == self._sample_rate and self._player_proc is not None and self._player_proc.poll() is None:
                    self._running = True
                    return
                self._terminate_proc(self._player_proc)
                self._player_proc = None
                self._linked = False
                self._sample_rate = new_rate
                self._start_player_locked(self._sample_rate)
                self._running = True
                return

            self._stop_locked()
            self._cleanup_stale_nodes_locked()
            self._sample_rate = new_rate

            props = (
                "{ "
                "factory.name=support.null-audio-sink "
                f"node.name={self._source_node_name} "
                f'node.description="{self._display_name}" '
                "media.class=Audio/Source/Virtual "
                "object.linger=1 "
                "audio.position=[MONO] "
                "monitor.channel-volumes=true "
                "media.role=Communication "
                "}"
            )
            res = subprocess.run(
                ["pw-cli", "create-node", "adapter", props],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=3.0,
                check=False,
            )
            if res.returncode != 0:
                err = res.stderr.decode("utf-8", errors="ignore").strip()
                raise RuntimeError(f"Failed to create PipeWire virtual mic node: {err}")

            node_id = self._wait_for_node_id(self._source_node_name, timeout_sec=3.0)
            if node_id is None:
                raise RuntimeError(f"PipeWire node '{self._source_node_name}' did not appear.")
            self._source_node_id = node_id

            self._start_player_locked(self._sample_rate)
            self._running = True

    @staticmethod
    def _is_owner_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        if not os.path.exists(f"/proc/{pid}"):
            return False
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().decode("utf-8", errors="ignore").lower()
            return ("virtualmic" in cmd) or ("main.py" in cmd) or ("python" in cmd and "mic" in cmd)
        except OSError:
            return False

    def _cleanup_stale_nodes_locked(self) -> int:
        """Destroy orphaned virtualmic_source_* nodes left behind by crashes/SIGKILL."""
        removed = 0
        try:
            raw = subprocess.check_output(["pw-dump"], stderr=subprocess.DEVNULL, timeout=2.0)
            objs = json.loads(raw)
        except Exception:
            return 0

        for obj in objs:
            if obj.get("type") != "PipeWire:Interface:Node":
                continue
            props = obj.get("info", {}).get("props", {})
            node_name = str(props.get("node.name") or "")
            if not node_name.startswith("virtualmic_source_"):
                continue
            node_id = obj.get("id")
            if node_id is None or node_id == self._source_node_id:
                continue

            parts = node_name.split("_")
            owner_pid = -1
            if len(parts) >= 3 and parts[2].isdigit():
                owner_pid = int(parts[2])

            if owner_pid != self._pid and self._is_owner_alive(owner_pid):
                continue

            try:
                subprocess.run(
                    ["pw-cli", "destroy", str(node_id)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2.0,
                    check=False,
                )
                removed += 1
            except Exception:
                pass
        return removed

    def _node_exists(self, node_id: int) -> bool:
        try:
            res = subprocess.run(
                ["pw-cli", "info", str(node_id)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.5,
                check=False,
            )
            return res.returncode == 0
        except Exception:
            return False

    def _wait_for_node_id(self, node_name: str, timeout_sec: float = 2.5) -> int | None:
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            try:
                raw = subprocess.check_output(["pw-dump"], stderr=subprocess.DEVNULL, timeout=1.5)
                for obj in json.loads(raw):
                    if obj.get("type") != "PipeWire:Interface:Node":
                        continue
                    props = obj.get("info", {}).get("props", {})
                    if props.get("node.name") == node_name:
                        return int(obj["id"])
            except Exception:
                pass
            time.sleep(0.06)
        return None

    def _try_link_feeder_locked(self) -> bool:
        feeder_port = f"{self._feeder_node_name}:output_MONO"
        target_port = f"{self._source_node_name}:input_MONO"
        try:
            out_ports = subprocess.check_output(
                ["pw-link", "-o"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.0,
            )
            if feeder_port in out_ports:
                link_res = subprocess.run(
                    ["pw-link", feeder_port, target_port],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=1.5,
                    check=False,
                )
                if link_res.returncode == 0:
                    self._linked = True
                    return True
        except Exception:
            pass
        return False

    def _start_player_locked(self, sample_rate: int) -> None:
        # Increment generation so recycled pw-cat never collides with exiting feeder node name
        self._feeder_gen += 1
        self._feeder_node_name = f"virtualmic_feeder_{self._suffix}_{self._feeder_gen}"
        self._linked = False

        self._player_proc = subprocess.Popen(
            [
                "pw-cat",
                "--playback",
                "--raw",
                "--format=s16",
                f"--rate={sample_rate}",
                "--channels=1",
                "--channel-map=MONO",
                "--latency=120ms",
                "--media-role=Communication",
                "--target=0",
                "-P",
                f"{{ node.name={self._feeder_node_name} node.autoconnect=false }}",
                "-",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            start_new_session=True,
        )

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if self._player_proc.poll() is not None:
                break
            if self._try_link_feeder_locked():
                return
            time.sleep(0.05)
        self._next_link_try_at = time.monotonic() + self._LINK_RETRY_SEC

    def write_pcm(self, pcm_s16le_mono: bytes) -> None:
        if not pcm_s16le_mono:
            return
        with self._lock:
            if not self._running:
                return
            now = time.monotonic()
            if self._player_proc is None or self._player_proc.poll() is not None:
                if now < self._next_restart_at:
                    return
                self._next_restart_at = now + self._RESTART_COOLDOWN_SEC
                try:
                    self._start_player_locked(self._sample_rate)
                except Exception:
                    return
            if not self._linked and now >= self._next_link_try_at:
                self._next_link_try_at = now + self._LINK_RETRY_SEC
                self._try_link_feeder_locked()

            proc = self._player_proc
            if not proc or not proc.stdin:
                return
            try:
                fd = proc.stdin.fileno()
                # Non-blocking guard: skip write instead of freezing the playout loop if
                # PipeWire momentarily suspends or its 64KB pipe fills up.
                _, writable, _ = select.select([], [fd], [], 0.010)
                if not writable:
                    return
                view = memoryview(pcm_s16le_mono)
                written = os.write(fd, view)
                if 0 < written < len(view):
                    _, w2, _ = select.select([], [fd], [], 0.005)
                    if w2:
                        os.write(fd, view[written:])
            except (BrokenPipeError, OSError, ValueError):
                self._terminate_proc(self._player_proc)
                self._player_proc = None
                self._linked = False
                self._next_restart_at = time.monotonic() + self._RESTART_COOLDOWN_SEC

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        self._running = False
        self._linked = False
        self._terminate_proc(self._player_proc)
        self._player_proc = None

        if self._source_node_id is not None:
            try:
                subprocess.run(
                    ["pw-cli", "destroy", str(self._source_node_id)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2.0,
                    check=False,
                )
            except Exception:
                pass
            self._source_node_id = None

    @staticmethod
    def _terminate_proc(proc: subprocess.Popen | None) -> None:
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def is_running(self) -> bool:
        with self._lock:
            return (
                self._running
                and self._source_node_id is not None
                and self._player_proc is not None
                and self._player_proc.poll() is None
            )
