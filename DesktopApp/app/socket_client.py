"""Socket.IO reliable binary streaming client with auto-reconnect, token refresh, and RTT ping."""

from __future__ import annotations

import threading
import time
from typing import Callable

import socketio

from .auth_client import AuthClient, AuthError, normalize_server_url
from .config import AppConfig, current_platform_name, save_config


class DesktopSocketClient:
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

        self._sio: socketio.Client | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._refresh_in_flight = False

    def start(self) -> None:
        self._stop_event.clear()
        self._build_client()
        self._thread = threading.Thread(target=self._run_loop, name="vmic-socket", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            sio = self._sio
            self._sio = None
        if sio is not None:
            try:
                sio.disconnect()
            except Exception:
                pass

    def _build_client(self) -> None:
        sio = socketio.Client(
            reconnection=True,
            reconnection_attempts=0,  # Infinite reconnection
            reconnection_delay=1.0,
            reconnection_delay_max=8.0,
            randomization_factor=0.3,
            logger=False,
            engineio_logger=False,
        )

        @sio.event
        def connect():
            self.on_log("Connected to relay server")
            self.on_connected(True)

        @sio.event
        def disconnect():
            self.on_log("Disconnected from relay server")
            self.on_connected(False)

        @sio.event
        def connect_error(data):
            msg = str(data)
            self.on_log(f"Connection error: {msg}")
            self.on_connected(False)
            if "DEVICE_BLOCKED" in msg:
                self._stop_event.set()
                self.on_auth_lost("This device has been blocked from your account.")
                return
            if "AUTH_EXPIRED" in msg or "UNAUTHORIZED" in msg:
                self._try_refresh_and_reconnect()

        @sio.on("device:blocked")
        def on_blocked(data):
            msg = data.get("message") if isinstance(data, dict) else "This device has been blocked."
            self._stop_event.set()
            self.on_connected(False)
            self.on_auth_lost(msg or "This device has been blocked from your account.")

        @sio.on("stream:state")
        def on_state(data):
            if isinstance(data, dict):
                self.on_stream_state(data)

        @sio.on("stream:start")
        def on_start(data):
            if isinstance(data, dict):
                self.on_stream_start(data)

        @sio.on("stream:stop")
        def on_stop(data):
            if isinstance(data, dict):
                self.on_stream_stop(data)

        @sio.on("audio:frame")
        def on_frame(data):
            if isinstance(data, (bytes, bytearray)):
                self.on_audio_frame(bytes(data))

        @sio.on("pong:rtt")
        def on_pong(data):
            if isinstance(data, dict):
                sent = data.get("clientTimeMs")
                if isinstance(sent, (int, float)):
                    rtt = max(0, int(time.time() * 1000 - sent))
                    self.on_rtt_ms(rtt)

        with self._lock:
            self._sio = sio

    def _run_loop(self) -> None:
        base_url = normalize_server_url(self.cfg.server_url)
        auth_payload = {
            "token": self.cfg.access_token,
            "role": "desktop",
            "deviceId": self.cfg.device_id,
            "deviceName": self.cfg.device_name,
            "platform": current_platform_name(),
        }

        backoff = 1.0
        while not self._stop_event.is_set():
            with self._lock:
                sio = self._sio
            if sio is None:
                break
            try:
                if not sio.connected:
                    auth_payload["token"] = self.cfg.access_token
                    sio.connect(
                        base_url,
                        transports=["websocket"],
                        auth=auth_payload,
                        wait_timeout=10,
                    )
                    backoff = 1.0
                # Connected: periodic RTT ping
                while not self._stop_event.is_set() and sio.connected:
                    try:
                        sio.emit("ping:rtt", {"clientTimeMs": int(time.time() * 1000)})
                    except Exception:
                        break
                    self._stop_event.wait(3.0)
            except Exception as exc:
                msg = str(exc)
                self.on_connected(False)
                self.on_log(f"Reconnect attempt failed: {msg}")
                if "DEVICE_BLOCKED" in msg:
                    self.on_auth_lost("This device has been blocked from your account.")
                    break
                if "AUTH_EXPIRED" in msg or "UNAUTHORIZED" in msg:
                    if not self._refresh_token_sync():
                        self.on_auth_lost("Session expired. Please sign in again.")
                        break
                self._stop_event.wait(backoff)
                backoff = min(8.0, backoff * 1.5)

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
                    with self._lock:
                        sio = self._sio
                    if sio is not None and not self._stop_event.is_set():
                        try:
                            sio.disconnect()
                        except Exception:
                            pass
                else:
                    self.on_auth_lost("Session expired. Please sign in again.")
            finally:
                self._refresh_in_flight = False

        threading.Thread(target=worker, daemon=True).start()
