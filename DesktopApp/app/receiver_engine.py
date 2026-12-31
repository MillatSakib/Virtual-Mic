"""Core headless audio receiver engine: connects socket, drift-controlled jitter buffer, DSP, and virtual mic backend."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
import platform
import threading
import time
from typing import Callable

from .audio_backend import create_backend
from .audio_backend.base import VirtualMicBackend
from .audio_dsp import AudioProcessor
from .config import AppConfig
from .jitter_buffer import AdaptiveJitterBuffer, JitterStats
from .protocol import CODEC_PCM_S16LE_MONO, parse_audio_frame
from .socket_client import DesktopSocketClient


def _win_timer_begin_period_1() -> bool:
    """Request 1 ms OS timer resolution on Windows so 20 ms playout ticks don't sleep 31 ms."""
    if platform.system().lower() != "windows":
        return False
    try:
        return ctypes.windll.winmm.timeBeginPeriod(1) == 0
    except Exception:
        return False


def _win_timer_end_period_1() -> None:
    try:
        ctypes.windll.winmm.timeEndPeriod(1)
    except Exception:
        pass


@dataclass
class ReceiverSnapshot:
    connected: bool = False
    streaming: bool = False
    mic_allowed: bool = True
    publisher_name: str = ""
    publisher_platform: str = ""
    publisher_device_id: str = ""
    sample_rate: int = 16000
    rtt_ms: int = 0
    vu_level: float = 0.0
    backend_name: str = ""
    virtual_device_name: str = ""
    desktop_count: int = 0
    mobile_count: int = 0
    desktops: list[dict] = field(default_factory=list)
    mobiles: list[dict] = field(default_factory=list)
    all_devices: list[dict] = field(default_factory=list)
    jitter: JitterStats | None = None
    last_error: str = ""


class ReceiverEngine:
    def __init__(
        self,
        cfg: AppConfig,
        on_snapshot: Callable[[ReceiverSnapshot], None] | None = None,
        on_auth_lost: Callable[[str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        on_stream_ended: Callable[[], None] | None = None,
    ):
        self.cfg = cfg
        self.on_snapshot = on_snapshot
        self.on_auth_lost = on_auth_lost or (lambda _m: None)
        self.on_log = on_log or (lambda _m: None)
        self.on_stream_ended = on_stream_ended

        self.jitter = AdaptiveJitterBuffer(target_ms=cfg.jitter_target_ms, sample_rate=16000)
        self.dsp = AudioProcessor(
            gain_percent=cfg.gain_percent,
            noise_gate_enabled=cfg.noise_gate_enabled,
            noise_gate_threshold=cfg.noise_gate_threshold,
        )

        self._backend: VirtualMicBackend | None = None
        self._socket: DesktopSocketClient | None = None
        self._sample_rate = 16000
        self._pending_sample_rate: int | None = None
        self._connected = False
        self._streaming = False
        self._mic_allowed = True
        self._publisher_name = ""
        self._publisher_platform = ""
        self._publisher_device_id = ""
        self._desktop_count = 0
        self._mobile_count = 0
        self._desktops: list[dict] = []
        self._mobiles: list[dict] = []
        self._all_devices: list[dict] = []
        self._rtt_ms = 0
        self._vu_level = 0.0
        self._vu_window_peak = 0.0
        self._last_error = ""
        self._running = False
        self._stop_event = threading.Event()
        self._playout_thread: threading.Thread | None = None
        self._stats_thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._audio_tap_lock = threading.Lock()
        self._audio_tap: Callable[[bytes, int], None] | None = None
        self._ui_visible = False

    def set_ui_visible(self, visible: bool) -> None:
        """Slows periodic stats polling when minimized to tray to eliminate GIL/UI contention."""
        self._ui_visible = bool(visible)

    def set_audio_tap(self, callback: Callable[[bytes, int], None] | None) -> None:
        """Attach/detach a live PCM listener (used by Whisper dictation)."""
        with self._audio_tap_lock:
            self._audio_tap = callback

    def is_streaming_live(self) -> bool:
        return bool(self._connected and self._streaming)

    def start(self) -> None:
        if self._running:
            return
        self._stop_event.clear()
        self._running = True
        self._last_error = ""

        try:
            self._backend = create_backend(
                preferred=self.cfg.backend,
                windows_output_device=self.cfg.windows_output_device,
            )
            self._backend.start(sample_rate=self._sample_rate)
            self.on_log(f"Virtual mic ready: {self._backend.virtual_device_name} ({self._backend.name})")
        except Exception as exc:
            self._last_error = str(exc)
            self.on_log(f"Audio backend error: {exc}")

        self._playout_thread = threading.Thread(target=self._playout_loop, name="vmic-playout", daemon=True)
        self._playout_thread.start()

        self._socket = DesktopSocketClient(
            cfg=self.cfg,
            on_connected=self._on_connected,
            on_stream_state=self._on_stream_state,
            on_stream_start=self._on_stream_start,
            on_stream_stop=self._on_stream_stop,
            on_audio_frame=self._on_audio_frame,
            on_rtt_ms=self._on_rtt_ms,
            on_auth_lost=self.on_auth_lost,
            on_log=self.on_log,
            on_mic_access=self._on_mic_access,
        )
        self._socket.start()

        self._stats_thread = threading.Thread(target=self._stats_loop, name="vmic-stats", daemon=True)
        self._stats_thread.start()
        self._emit_snapshot()

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._stop_event.set()
        if self._socket is not None:
            self._socket.stop()
            self._socket = None
        if self._playout_thread is not None:
            self._playout_thread.join(timeout=1.5)
            self._playout_thread = None
        if self._backend is not None:
            self._backend.stop()
            self._backend = None
        self._pending_sample_rate = None
        self.jitter.reset()
        self._connected = False
        self._streaming = False
        self._vu_level = 0.0
        self._emit_snapshot()

    def set_sample_rate(self, sample_rate: int, async_switch: bool = False) -> None:
        if sample_rate not in (16000, 24000, 48000):
            return
        if async_switch:
            # Never block the Socket.IO receive thread while PipeWire/WASAPI restarts!
            with self._state_lock:
                if sample_rate != self._sample_rate or self._pending_sample_rate is not None:
                    self._pending_sample_rate = sample_rate
            return
        self._apply_sample_rate_now(sample_rate)

    def _apply_sample_rate_now(self, sample_rate: int) -> None:
        with self._state_lock:
            self._pending_sample_rate = None
            if sample_rate == self._sample_rate:
                return
            backend = self._backend
            self.jitter.set_sample_rate(sample_rate)
            if backend is not None:
                try:
                    backend.flush()
                    backend.start(sample_rate=sample_rate)
                    self._sample_rate = sample_rate
                    self.on_log(f"Switched virtual mic sample rate to {sample_rate} Hz")
                except Exception as exc:
                    self._last_error = str(exc)
                    self.on_log(f"Sample rate switch error: {exc}")
            else:
                self._sample_rate = sample_rate

    def _flush_audio_pipeline(self, reset_stats: bool = False) -> None:
        self.jitter.reset()
        if reset_stats:
            self.jitter.reset_stats()
        with self._state_lock:
            backend = self._backend
        if backend is not None:
            try:
                backend.flush()
            except Exception:
                pass

    def set_gain(self, percent: int) -> None:
        self.cfg.gain_percent = max(0, min(200, int(percent)))
        self.dsp.gain_percent = self.cfg.gain_percent

    def set_muted(self, muted: bool) -> None:
        self.dsp.muted = bool(muted)

    def set_noise_gate(self, enabled: bool) -> None:
        self.cfg.noise_gate_enabled = bool(enabled)
        self.dsp.noise_gate_enabled = self.cfg.noise_gate_enabled

    def set_jitter_target_ms(self, target_ms: int) -> None:
        self.cfg.jitter_target_ms = max(40, min(260, int(target_ms)))
        self.jitter.set_target_ms(self.cfg.jitter_target_ms)

    def _on_connected(self, connected: bool) -> None:
        self._connected = connected
        if not connected:
            self._streaming = False
            self._publisher_name = ""
            self._publisher_platform = ""
            self._publisher_device_id = ""
            self._desktops = []
            self._mobiles = []
            self._desktop_count = 0
            self._mobile_count = 0
            self._flush_audio_pipeline()
        self._emit_snapshot()

    def _on_mic_access(self, allowed: bool) -> None:
        self._mic_allowed = bool(allowed)
        if not self._mic_allowed:
            self._flush_audio_pipeline()
            self._vu_level = 0.0
            self._vu_window_peak = 0.0
            self.on_log("Mic listening paused by mobile app")
        else:
            self.on_log("Mic listening enabled by mobile app")
        self._emit_snapshot()

    def _on_stream_state(self, state: dict) -> None:
        desktops = state.get("desktops")
        mobiles = state.get("mobiles")
        all_devs = state.get("allDevices")
        self._desktops = list(desktops) if isinstance(desktops, list) else []
        self._mobiles = list(mobiles) if isinstance(mobiles, list) else []
        if isinstance(all_devs, list):
            self._all_devices = list(all_devs)
            for d in all_devs:
                if str(d.get("deviceId", "")) == self.cfg.device_id:
                    self._mic_allowed = bool(d.get("micAllowed", True))
                    if not self._mic_allowed:
                        self._flush_audio_pipeline()
                        self._vu_level = 0.0
                        self._vu_window_peak = 0.0
                    break
        self._desktop_count = int(state.get("desktopCount", len(self._desktops)))
        self._mobile_count = int(state.get("mobileCount", len(self._mobiles)))
        pub = state.get("publisher")
        if state.get("streaming") and isinstance(pub, dict):
            was_streaming = self._streaming
            prev_pub = self._publisher_device_id
            new_pub = str(pub.get("deviceId", ""))
            self._streaming = True
            self._publisher_name = str(pub.get("deviceName", "Mobile"))
            self._publisher_platform = str(pub.get("platform", "android"))
            self._publisher_device_id = new_pub
            if not was_streaming or (prev_pub and new_pub and prev_pub != new_pub):
                self._flush_audio_pipeline(reset_stats=not was_streaming)
            sr = int(pub.get("sampleRate", 16000))
            self.set_sample_rate(sr, async_switch=True)
        else:
            self._streaming = False
            self._publisher_name = ""
            self._publisher_platform = ""
            self._publisher_device_id = ""
            self._flush_audio_pipeline()
        self._emit_snapshot()

    def _on_stream_start(self, data: dict) -> None:
        was_streaming = self._streaming
        prev_pub = self._publisher_device_id
        new_pub = str(data.get("deviceId", ""))
        self._streaming = True
        self._publisher_name = str(data.get("deviceName", "Mobile"))
        self._publisher_platform = str(data.get("platform", "android"))
        self._publisher_device_id = new_pub
        sr = int(data.get("sampleRate", 16000))
        self._flush_audio_pipeline(reset_stats=(not was_streaming or (bool(prev_pub) and prev_pub != new_pub)))
        self.set_sample_rate(sr, async_switch=True)
        self.on_log(f"Stream started from {self._publisher_name} ({sr} Hz mono)")
        self._emit_snapshot()

    def _on_stream_stop(self, data: dict) -> None:
        self._streaming = False
        self._publisher_name = ""
        self._publisher_platform = ""
        self._publisher_device_id = ""
        self._flush_audio_pipeline()
        self.on_log(f"Stream stopped ({data.get('reason', 'unknown')})")
        if self.on_stream_ended is not None:
            try:
                self.on_stream_ended()
            except Exception:
                pass
        self._emit_snapshot()

    def _on_audio_frame(self, raw: bytes) -> None:
        frame = parse_audio_frame(raw)
        if frame is None:
            return
        if frame.codec != CODEC_PCM_S16LE_MONO:
            return
        if not self._mic_allowed:
            return

        with self._state_lock:
            pending_sr = self._pending_sample_rate
            cur_sr = self._sample_rate

        if frame.sample_rate != cur_sr:
            if pending_sr != frame.sample_rate:
                self.set_sample_rate(frame.sample_rate, async_switch=True)
            # Avoid pushing mismatched-rate frames into the old-rate jitter buffer
            return
        if pending_sr is not None and pending_sr != cur_sr:
            return

        if frame.is_muted:
            self.jitter.push(bytes(len(frame.payload)), seq=frame.seq)
        else:
            self.jitter.push(frame.payload, seq=frame.seq)
        if not self._streaming:
            self._streaming = True

    def _on_rtt_ms(self, rtt: int) -> None:
        self._rtt_ms = rtt

    def _playout_loop(self) -> None:
        """
        Steady 20 ms paced playout loop writing into the virtual microphone backend.
        Uses 1 ms Windows timer resolution + monotonic clock + adaptive continuous
        drift compensation so combined latency never climbs to max_ms or drops words.
        """
        timer_elevated = _win_timer_begin_period_1()
        frame_duration_s = 0.020
        next_tick = time.monotonic()

        try:
            while not self._stop_event.is_set():
                with self._state_lock:
                    pending_sr = self._pending_sample_rate
                if pending_sr is not None:
                    self._apply_sample_rate_now(pending_sr)
                    next_tick = time.monotonic()

                with self._state_lock:
                    sr = self._sample_rate
                    backend = self._backend
                frame_bytes = int(sr * frame_duration_s) * 2  # mono s16le

                if self._streaming and self._mic_allowed:
                    ext_q = backend.queued_ms() if backend is not None else 0.0
                    ext_t = backend.target_buffer_ms() if backend is not None else 0.0
                    raw_pcm, is_real = self.jitter.pop_chunk_adaptive(
                        frame_bytes,
                        external_queued_ms=ext_q,
                        external_target_ms=ext_t,
                    )
                    processed, vu = self.dsp.process(raw_pcm)
                    if is_real:
                        if vu > self._vu_window_peak:
                            self._vu_window_peak = vu
                        self._vu_level = max(vu, self._vu_level * 0.86)
                    else:
                        self._vu_level *= 0.86
                    with self._audio_tap_lock:
                        tap = self._audio_tap
                    if tap is not None and is_real:
                        try:
                            tap(raw_pcm, sr)
                        except Exception:
                            pass
                else:
                    processed = bytes(frame_bytes)
                    self._vu_level = 0.0
                    self._vu_window_peak = 0.0

                # Skip write if sample rate switched mid-frame (avoids 3x pitch glitch)
                if backend is not None and backend.is_running() and self._sample_rate == sr:
                    backend.write_pcm(processed)

                next_tick += frame_duration_s
                sleep_for = next_tick - time.monotonic()
                if sleep_for > 0:
                    # Monotonic relative sleep — immune to CPython sem_timedwait CLOCK_REALTIME NTP jumps
                    time.sleep(min(sleep_for, frame_duration_s))
                elif sleep_for < -0.500:
                    # Real OS sleep/suspend (>500ms) -> resync clock cleanly
                    next_tick = time.monotonic()
                elif sleep_for < -0.080:
                    # Keep gentle catch-up bounded to 80 ms so we never burst-flood the audio driver;
                    # any larger backlog drains invisibly via pop_chunk_adaptive().
                    next_tick = time.monotonic() - 0.080
        finally:
            if timer_elevated:
                _win_timer_end_period_1()

    def _wait_stop_monotonic(self, seconds: float) -> bool:
        """Monotonic interruptible sleep immune to CLOCK_REALTIME/NTP backward jumps."""
        deadline = time.monotonic() + max(0.0, seconds)
        while not self._stop_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.05, remaining))
        return True

    def _stats_loop(self) -> None:
        while not self._stop_event.is_set():
            if not self._ui_visible:
                interval = 1.5
            elif self._streaming:
                interval = 0.055
            else:
                interval = 0.30
            if self._wait_stop_monotonic(interval):
                break
            self._emit_snapshot()

    def _emit_snapshot(self) -> None:
        if not self.on_snapshot:
            return
        level = max(self._vu_level, self._vu_window_peak) if (self._streaming and self._mic_allowed) else 0.0
        self._vu_window_peak = 0.0
        snap = ReceiverSnapshot(
            connected=self._connected,
            streaming=self._streaming,
            mic_allowed=self._mic_allowed,
            publisher_name=self._publisher_name,
            publisher_platform=self._publisher_platform,
            publisher_device_id=self._publisher_device_id,
            sample_rate=self._sample_rate,
            rtt_ms=self._rtt_ms,
            vu_level=level,
            backend_name=self._backend.name if self._backend else "none",
            virtual_device_name=self._backend.virtual_device_name if self._backend else "Not started",
            desktop_count=self._desktop_count,
            mobile_count=self._mobile_count,
            desktops=list(self._desktops),
            mobiles=list(self._mobiles),
            all_devices=list(self._all_devices),
            jitter=self.jitter.stats(),
            last_error=self._last_error,
        )
        self.on_snapshot(snap)
