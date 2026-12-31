"""Socket.IO reliable binary streaming client with instant network-switch detection,
dead-socket watchdog, auto-reconnect, token refresh, and RTT ping."""

from __future__ import annotations

import socket
import threading
import time
from typing import Callable
from urllib.parse import urlparse

import socketio

from .auth_client import AuthClient, AuthError, normalize_server_url
from .config import AppConfig, current_platform_name, save_config


class DesktopSocketClient:
    _PING_INTERVAL_SEC = 2.0
    _STALE_TIMEOUT_SEC = 6.5

    def __init__(
        self,
        cfg: AppConfig,
        on_connected: Callable[[bool], None],
        on_stream_state: Callable[[dict], None],
        on_stream_start: Callable[[dict], None],
        on_stream_stop: Callable[[dict], None],
        on_audio_frame: Callable[[bytes], None],
        on_rtt_ms: Callable[[int], None],
        on_auth_lost: Callable[[str], None],
        on_log: Callable[[str], None] | None = None,
        on_mic_access: Callable[[bool], None] | None = None,
    ):
        self.cfg = cfg
        self.auth_client = AuthClient()
        self.on_connected = on_connected
        self.on_stream_state = on_stream_state
        self.on_stream_start = on_stream_start
        self.on_stream_stop = on_stream_stop
        self.on_audio_frame = on_audio_frame
        self.on_rtt_ms = on_rtt_ms
        self.on_auth_lost = on_auth_lost
        self.on_log = on_log or (lambda _msg: None)
        self.on_mic_access = on_mic_access

        self._sio: socketio.Client | None = None
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._refresh_in_flight = False
        self._last_rx_monotonic = 0.0
        self._mono_origin = time.monotonic()
        self._net_sig: tuple[str, str] = ("", "")
        self._last_host_ip = ""

    def start(self) -> None:
        self._stop_event.clear()
        self._wake_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="vmic-socket", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        self._detach_and_close_async(self._take_current_sio())

    def _take_current_sio(self) -> socketio.Client | None:
        with self._lock:
            sio = self._sio
            self._sio = None
            return sio

    @staticmethod
    def _detach_and_close_async(sio: socketio.Client | None) -> None:
        if sio is None:
            return

        def closer():
            try:
                sio.disconnect()
            except Exception:
                pass

        threading.Thread(target=closer, daemon=True).start()

    def _probe_network_signature(self, host: str) -> tuple[str, str]:
        """Zero-traffic kernel routing lookup (cross-platform Linux/Windows)."""
        target_ip = ""
        if host:
            try:
                target_ip = socket.gethostbyname(host)
                self._last_host_ip = target_ip
            except OSError:
                target_ip = self._last_host_ip
        probe_dst = target_ip or "1.1.1.1"
        local_ip = ""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((probe_dst, 443))
                local_ip = s.getsockname()[0]
        except OSError:
            local_ip = ""
        return (local_ip, target_ip)

    def _build_client(self) -> socketio.Client:
        sio = socketio.Client(
            reconnection=False,  # Single clean loop handles fast network-switch & watchdog reconnects
            logger=False,
            engineio_logger=False,
        )

        def is_active() -> bool:
            with self._lock:
                return self._sio is sio and not self._stop_event.is_set()

        @sio.event
        def connect():
            if not is_active():
                return
            self._last_rx_monotonic = time.monotonic()
            self.on_log("Connected to relay server")
            self.on_connected(True)

        @sio.event
        def disconnect():
            if not is_active():
                return
            self.on_log("Disconnected from relay server")
            self.on_connected(False)
            self._wake_event.set()

        @sio.event
        def connect_error(data):
            if not is_active():
                return
            msg = str(data)
            self.on_log(f"Connection error: {msg}")
            self.on_connected(False)
            if "DEVICE_BLOCKED" in msg:
                self._stop_event.set()
                self._wake_event.set()
                self.on_auth_lost("This device has been blocked from your account.")
                return
            if "AUTH_EXPIRED" in msg or "UNAUTHORIZED" in msg:
                self._try_refresh_and_reconnect()

        @sio.on("device:blocked")
        def on_blocked(data):
            if not is_active():
                return
            msg = data.get("message") if isinstance(data, dict) else "This device has been blocked."
            self._stop_event.set()
            self._wake_event.set()
            self.on_connected(False)
            self.on_auth_lost(msg or "This device has been blocked from your account.")

        @sio.on("mic:access")
        def on_mic_access_event(data):
            if not is_active():
                return
            self._last_rx_monotonic = time.monotonic()
            if isinstance(data, dict) and self.on_mic_access is not None:
                self.on_mic_access(bool(data.get("allowed", True)))

        @sio.on("stream:state")
        def on_state(data):
            if not is_active():
                return
            self._last_rx_monotonic = time.monotonic()
            if isinstance(data, dict):
                self.on_stream_state(data)

        @sio.on("stream:start")
        def on_start(data):
            if not is_active():
                return
            self._last_rx_monotonic = time.monotonic()
            if isinstance(data, dict):
                self.on_stream_start(data)

        @sio.on("stream:stop")
        def on_stop(data):
            if not is_active():
                return
            self._last_rx_monotonic = time.monotonic()
            if isinstance(data, dict):
                self.on_stream_stop(data)

        @sio.on("audio:frame")
        def on_frame(data):
            if not is_active():
                return
            self._last_rx_monotonic = time.monotonic()
            if isinstance(data, (bytes, bytearray)):
                self.on_audio_frame(bytes(data))

        @sio.on("pong:rtt")
        def on_pong(data):
            if not is_active():
                return
            self._last_rx_monotonic = time.monotonic()
            if isinstance(data, dict):
                sent = data.get("clientTimeMs")
                if isinstance(sent, (int, float)):
                    now_ms = int((time.monotonic() - self._mono_origin) * 1000)
                    rtt = max(0, now_ms - int(sent))
                    self.on_rtt_ms(rtt)

        with self._lock:
            self._sio = sio
        return sio

    def _wait_wake_monotonic(self, seconds: float) -> bool:
        """Monotonic interruptible sleep immune to CLOCK_REALTIME/NTP backward jumps."""
        deadline = time.monotonic() + max(0.0, seconds)
        while not self._wake_event.is_set() and not self._stop_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.05, remaining))
        return self._wake_event.is_set() or self._stop_event.is_set()

    def _run_loop(self) -> None:
        base_url = normalize_server_url(self.cfg.server_url)
        host = urlparse(base_url).hostname or ""
        auth_payload = {
            "token": self.cfg.access_token,
            "role": "desktop",
            "deviceId": self.cfg.device_id,
            "deviceName": self.cfg.device_name,
            "platform": current_platform_name(),
        }

        backoff = 0.4
        while not self._stop_event.is_set():
            self._wake_event.clear()
            net_sig = self._probe_network_signature(host)
            if not net_sig[0]:
                # No active outbound interface yet — wait briefly and re-check immediately
                self.on_connected(False)
                self._wait_wake_monotonic(0.6)
                continue

            self._net_sig = net_sig
            sio = self._build_client()
            try:
                auth_payload["token"] = self.cfg.access_token
                sio.connect(
                    base_url,
                    transports=["websocket"],
                    auth=auth_payload,
                    wait_timeout=5,
                )
                backoff = 0.4
                self._last_rx_monotonic = time.monotonic()
                next_ping_at = 0.0

                # Connected monitor: fast RTT ping + half-open watchdog + live network-change probe
                while not self._stop_event.is_set() and sio.connected:
                    now = time.monotonic()
                    if now - self._last_rx_monotonic > self._STALE_TIMEOUT_SEC:
                        self.on_log("Connection stalled (>6.5s no response) — reconnecting...")
                        self.on_connected(False)
                        self._detach_and_close_async(self._take_current_sio())
                        backoff = 0.25
                        break

                    cur_sig = self._probe_network_signature(host)
                    if cur_sig != self._net_sig:
                        self.on_log(
                            f"Network change detected ({self._net_sig[0] or 'none'} -> {cur_sig[0] or 'none'}) — reconnecting..."
                        )
                        self.on_connected(False)
                        self._detach_and_close_async(self._take_current_sio())
                        backoff = 0.2
                        break

                    if now >= next_ping_at:
                        try:
                            mono_ms = int((time.monotonic() - self._mono_origin) * 1000)
                            sio.emit("ping:rtt", {"clientTimeMs": mono_ms})
                        except Exception:
                            self.on_connected(False)
                            self._detach_and_close_async(self._take_current_sio())
                            break
                        next_ping_at = now + self._PING_INTERVAL_SEC

                    if self._wait_wake_monotonic(0.75):
                        break
            except Exception as exc:
                msg = str(exc)
                self._detach_and_close_async(self._take_current_sio())
                self.on_connected(False)
                self.on_log(f"Reconnect attempt failed: {msg}")
                if "DEVICE_BLOCKED" in msg:
                    self.on_auth_lost("This device has been blocked from your account.")
                    break
                if "AUTH_EXPIRED" in msg or "UNAUTHORIZED" in msg:
                    if not self._refresh_token_sync():
                        self.on_auth_lost("Session expired. Please sign in again.")
                        break
                self._wait_wake_monotonic(backoff)
                backoff = min(4.0, backoff * 1.5)
                continue

            if not self._stop_event.is_set():
                self._detach_and_close_async(self._take_current_sio())
                self._wait_wake_monotonic(backoff)

    def _refresh_token_sync(self) -> bool:
        try:
            session = self.auth_client.refresh(self.cfg)
            self.cfg.access_token = session.access_token
            self.cfg.refresh_token = session.refresh_token
            save_config(self.cfg)
            self.on_log("Access token refreshed automatically")
            return True
        except AuthError as exc:
            self.on_log(f"Token refresh failed: {exc}")
            return False

    def _try_refresh_and_reconnect(self) -> None:
        if self._refresh_in_flight:
            return
        self._refresh_in_flight = True

        def worker():
            try:
                if self._refresh_token_sync():
                    self._detach_and_close_async(self._take_current_sio())
                    self._wake_event.set()
                else:
                    self.on_auth_lost("Session expired. Please sign in again.")
            finally:
                self._refresh_in_flight = False

        threading.Thread(target=worker, daemon=True).start()
