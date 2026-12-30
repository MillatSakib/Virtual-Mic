"""End-to-end Whisper dictation coordinator (toggle recording -> transcribe -> type at cursor)."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from typing import Callable

import numpy as np

from ..config import AppConfig
from .engine import WhisperEngine
from .model_manager import MODEL_BY_ID, is_model_downloaded
from .text_typer import type_text_at_cursor


class DictationController:
    def __init__(
        self,
        cfg: AppConfig,
        get_receiver_engine: Callable[[], object | None],
        on_status: Callable[[str, str, float], None],
        on_transcript: Callable[[str, str], None],
        on_log: Callable[[str], None] | None = None,
    ):
        """
        on_status(state, message, level_0_to_1)
          state in {"idle", "listening", "transcribing", "done", "error"}
        on_transcript(text, delivery_detail)
        """
        self.cfg = cfg
        self._get_receiver = get_receiver_engine
        self._on_status = on_status
        self._on_transcript = on_transcript
        self._on_log = on_log or (lambda _m: None)

        self.engine = WhisperEngine()
        self._lock = threading.Lock()
        self._state = "idle"
        self._chunks: list[bytes] = []
        self._sample_rate = 16000
        self._source_label = ""
        self._local_proc: subprocess.Popen | None = None
        self._local_thread: threading.Thread | None = None
        self._stop_local = threading.Event()
        self._max_duration_timer: threading.Timer | None = None
        self._last_level_emit_at = 0.0

    @property
    def state(self) -> str:
        return self._state

    def toggle(self) -> None:
        with self._lock:
            cur = self._state
        if cur == "listening":
            self.stop_and_transcribe()
        elif cur == "idle" or cur == "done" or cur == "error":
            self.start_listening()
        # If currently "transcribing", ignore double-tap safely

    def start_listening(self) -> None:
        model_id = self.cfg.whisper_model
        if not is_model_downloaded(model_id):
            spec = MODEL_BY_ID.get(model_id)
            label = spec.label if spec else model_id
            msg = f"Download Whisper '{label}' model first."
            self._on_status("error", msg, 0.0)
            self._on_log(msg)
            return

        with self._lock:
            if self._state in ("listening", "transcribing"):
                return
            self._chunks = []
            self._state = "listening"

        mode = (self.cfg.dictation_input_mode or "auto").lower()
        receiver = self._get_receiver()
        phone_live = bool(receiver is not None and receiver.is_streaming_live())

        if mode in ("auto", "phone") and phone_live:
            self._source_label = "Phone Virtual Mic"
            self._sample_rate = 16000
            receiver.set_audio_tap(self._on_phone_pcm)
            self._on_status("listening", f"Listening ({self._source_label})...", 0.0)
            self._on_log(f"Dictation started from {self._source_label} (model={model_id})")
        elif mode == "phone" and not phone_live:
            with self._lock:
                self._state = "idle"
            msg = "Phone mic is not streaming right now."
            self._on_status("error", msg, 0.0)
            self._on_log(msg)
            return
        else:
            ok = self._start_local_mic()
            if not ok:
                with self._lock:
                    self._state = "idle"
                return

        # Pre-warm model in background while user speaks so transcription finishes faster!
        threading.Thread(target=self._prewarm_model, args=(model_id,), daemon=True).start()

        # Hard safety cap (180s) so accidental leave-on never exhausts memory
        self._cancel_max_timer()
        self._max_duration_timer = threading.Timer(180.0, self.stop_and_transcribe)
        self._max_duration_timer.daemon = True
        self._max_duration_timer.start()

    def _prewarm_model(self, model_id: str) -> None:
        try:
            self.engine.ensure_loaded(model_id)
        except Exception:
            pass

    def _on_phone_pcm(self, pcm_bytes: bytes, sample_rate: int) -> None:
        with self._lock:
            if self._state != "listening":
                return
            self._sample_rate = sample_rate
            self._chunks.append(pcm_bytes)
        self._emit_level(pcm_bytes)

    def _start_local_mic(self) -> bool:
        if shutil.which("pw-record") is None:
            msg = "pw-record not found for local PC microphone."
            self._on_status("error", msg, 0.0)
            self._on_log(msg)
            return False

        self._stop_local.clear()
        self._sample_rate = 16000
        self._source_label = "PC Microphone"
        try:
            proc = subprocess.Popen(
                [
                    "pw-record",
                    "--raw",
                    "--format=s16",
                    "--rate=16000",
                    "--channels=1",
                    "--channel-map=MONO",
                    "-",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            self._local_proc = proc
        except Exception as exc:
            msg = f"Failed to start local mic: {exc}"
            self._on_status("error", msg, 0.0)
            self._on_log(msg)
            return False

        def reader():
            try:
                while not self._stop_local.is_set() and proc.stdout is not None:
                    data = proc.stdout.read(640)  # 20 ms @ 16 kHz mono s16le
                    if not data:
                        break
                    with self._lock:
                        if self._state != "listening":
                            break
                        self._chunks.append(data)
                    self._emit_level(data)
            except Exception:
                pass

        self._local_thread = threading.Thread(target=reader, name="vmic-dictate-rec", daemon=True)
        self._local_thread.start()
        self._on_status("listening", f"Listening ({self._source_label})...", 0.0)
        self._on_log(f"Dictation started from {self._source_label} (model={self.cfg.whisper_model})")
        return True

    def _emit_level(self, pcm_bytes: bytes) -> None:
        # Throttle HUD VU emissions to ~12 Hz instead of 50 Hz (every 20 ms frame)
        now = time.monotonic()
        if now - self._last_level_emit_at < 0.08:
            return
        self._last_level_emit_at = now
        if len(pcm_bytes) < 2:
            return
        arr = np.frombuffer(pcm_bytes[: (len(pcm_bytes) // 2) * 2], dtype="<i2").astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
        self._on_status("listening", f"Listening ({self._source_label})...", min(1.0, rms * 3.5))

    def stop_and_transcribe(self) -> None:
        self._cancel_max_timer()
        with self._lock:
            if self._state != "listening":
                return
            self._state = "transcribing"
            chunks = self._chunks
            self._chunks = []
            sample_rate = self._sample_rate

        receiver = self._get_receiver()
        if receiver is not None:
            receiver.set_audio_tap(None)

        self._stop_local_mic()

        pcm = b"".join(chunks)
        if not pcm:
            with self._lock:
                self._state = "idle"
            self._on_status("idle", "No speech captured.", 0.0)
            return

        model_id = self.cfg.whisper_model
        language = self.cfg.whisper_language
        self._on_status("transcribing", f"Transcribing with {model_id}...", 0.0)

        def worker():
            t0 = time.monotonic()
            try:
                text = self.engine.transcribe_pcm16(
                    pcm,
                    sample_rate=sample_rate,
                    model_id=model_id,
                    language=language,
                )
                elapsed = time.monotonic() - t0
                if not text:
                    with self._lock:
                        self._state = "idle"
                    self._on_status("idle", "No clear speech detected.", 0.0)
                    self._on_log(f"Whisper finished in {elapsed:.2f}s (no speech detected)")
                    return

                ok, detail = type_text_at_cursor(
                    text,
                    auto_paste=self.cfg.dictation_auto_paste,
                    shift_paste=self.cfg.dictation_shift_paste,
                    restore_clipboard=self.cfg.dictation_restore_clipboard,
                )
                with self._lock:
                    self._state = "done"
                preview = text if len(text) <= 60 else (text[:57] + "...")
                self._on_transcript(text, detail)
                self._on_status("done", f"{'Typed' if ok else 'Copied'}: {preview}", 0.0)
                self._on_log(f"Whisper ({elapsed:.2f}s, {detail}): {text}")
            except Exception as exc:
                with self._lock:
                    self._state = "error"
                self._on_status("error", f"Transcription failed: {exc}", 0.0)
                self._on_log(f"Whisper error: {exc}")

        threading.Thread(target=worker, name="vmic-whisper-run", daemon=True).start()

    def _stop_local_mic(self) -> None:
        self._stop_local.set()
        proc = self._local_proc
        self._local_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        t = self._local_thread
        self._local_thread = None
        if t is not None:
            t.join(timeout=0.5)

    def _cancel_max_timer(self) -> None:
        if self._max_duration_timer is not None:
            self._max_duration_timer.cancel()
            self._max_duration_timer = None

    def shutdown(self) -> None:
        self._cancel_max_timer()
        receiver = self._get_receiver()
        if receiver is not None:
            receiver.set_audio_tap(None)
        self._stop_local_mic()
        with self._lock:
            self._state = "idle"
