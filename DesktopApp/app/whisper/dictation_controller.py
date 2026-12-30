"""
Real-time chunked Whisper dictation coordinator.

- Pressing the global shortcut (e.g. Ctrl+Alt+Space) IMMEDIATELY starts audio capture
  AND automatically loads the selected Whisper model into RAM in parallel (zero lost words!).
- In Real-Time Streaming Mode (default ON):
  - Detects natural speech pauses (~650 ms) or max chunk window (~4.5 s, split at the
    quietest energy dip) and pushes each completed phrase into a FIFO worker queue.
  - Each chunk is transcribed immediately and typed at the cursor live with clean spacing
    while continuing to listen seamlessly until the user presses the shortcut again.
- In Batch Mode (when real-time toggle is OFF):
  - Records until the second shortcut press, then transcribes all audio in one shot.
"""

from __future__ import annotations

import platform
import queue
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

_SPEECH_RMS_THRESHOLD = 0.012
_MIN_SPEECH_SEC = 0.30
_MIN_CHUNK_SEC = 0.70


class SpeechChunker:
    """Energy-aware streaming phrase chunker (cuts at pauses or quietest dip near max window)."""

    def __init__(self, pause_sec: float = 0.65, max_chunk_sec: float = 4.5, speech_rms: float = _SPEECH_RMS_THRESHOLD):
        self.pause_sec = max(0.30, float(pause_sec))
        self.max_chunk_sec = max(1.8, float(max_chunk_sec))
        self.speech_rms = speech_rms
        self.reset()

    def reset(self) -> None:
        self._frames: list[tuple[bytes, float, float]] = []  # (pcm, duration_sec, rms)
        self._total_sec = 0.0
        self._speech_sec = 0.0
        self._silence_sec = 0.0
        self._has_speech = False

    def push(self, pcm_bytes: bytes, sample_rate: int, rms: float) -> bytes | None:
        if not pcm_bytes or sample_rate <= 0:
            return None
        dur_sec = (len(pcm_bytes) / 2.0) / float(sample_rate)
        self._frames.append((pcm_bytes, dur_sec, rms))
        self._total_sec += dur_sec

        if rms >= self.speech_rms:
            self._has_speech = True
            self._speech_sec += dur_sec
            self._silence_sec = 0.0
        else:
            self._silence_sec += dur_sec

        # Discard long idle silence so RAM stays flat and Whisper isn't fed dead air
        if not self._has_speech:
            if self._total_sec > 0.6:
                keep_frames: list[tuple[bytes, float, float]] = []
                acc = 0.0
                for item in reversed(self._frames):
                    keep_frames.append(item)
                    acc += item[1]
                    if acc >= 0.35:
                        break
                keep_frames.reverse()
                self._frames = keep_frames
                self._total_sec = acc
            return None

        # Natural pause after speaking -> emit full phrase right away!
        if self._speech_sec >= _MIN_SPEECH_SEC and self._total_sec >= _MIN_CHUNK_SEC and self._silence_sec >= self.pause_sec:
            return self.flush()

        # Max chunk length reached -> split at the quietest moment in the trailing 0.9s
        if self._total_sec >= self.max_chunk_sec:
            split_idx = len(self._frames)
            tail_dur = 0.0
            min_rms = float("inf")
            for i in range(len(self._frames) - 1, -1, -1):
                tail_dur += self._frames[i][1]
                if self._frames[i][2] < min_rms:
                    min_rms = self._frames[i][2]
                    split_idx = i + 1
                if tail_dur >= 0.9:
                    break
            if split_idx <= 0 or split_idx > len(self._frames):
                split_idx = len(self._frames)

            emit_part = self._frames[:split_idx]
            rem_part = self._frames[split_idx:]
            self._frames = rem_part
            self._total_sec = sum(f[1] for f in rem_part)
            self._speech_sec = sum(f[1] for f in rem_part if f[2] >= self.speech_rms)
            self._has_speech = self._speech_sec > 0
            self._silence_sec = 0.0
            return b"".join(f[0] for f in emit_part)

        return None

    def flush(self) -> bytes | None:
        if not self._frames or not self._has_speech or self._speech_sec < 0.16:
            self.reset()
            return None
        pcm = b"".join(f[0] for f in self._frames)
        self.reset()
        return pcm


class DictationController:
    def __init__(
        self,
        cfg: AppConfig,
        get_receiver_engine: Callable[[], object | None],
        on_status: Callable[[str, str, float], None],
        on_transcript: Callable[[str, str], None],
        on_log: Callable[[str], None] | None = None,
    ):
        self.cfg = cfg
        self._get_receiver = get_receiver_engine
        self._on_status = on_status
        self._on_transcript = on_transcript
        self._on_log = on_log or (lambda _m: None)

        self.engine = WhisperEngine()
        self._lock = threading.Lock()
        self._state = "idle"  # "idle" | "listening" | "transcribing" | "done" | "error"
        self._batch_chunks: list[bytes] = []
        self._chunker = SpeechChunker(
            pause_sec=cfg.dictation_pause_ms / 1000.0,
            max_chunk_sec=cfg.dictation_max_chunk_sec,
        )
        self._sample_rate = 16000
        self._source_label = ""
        self._local_proc: subprocess.Popen | None = None
        self._local_sd_stream = None
        self._local_thread: threading.Thread | None = None
        self._stop_local = threading.Event()
        self._max_duration_timer: threading.Timer | None = None
        self._last_level_emit_at = 0.0
        self._listen_started_at = 0.0
        self._on_ram_changed: Callable[[str | None], None] | None = None
        self._model_ready = False
        self._chunk_queue: queue.Queue[tuple[bytes, int, str, str, bool] | None] = queue.Queue()
        self._worker_thread: threading.Thread | None = None
        self._pending_jobs = 0
        self._emitted_any_in_session = False

    @property
    def state(self) -> str:
        return self._state

    def set_ram_callback(self, cb: Callable[[str | None], None] | None) -> None:
        self._on_ram_changed = cb

    def preload_model(self, model_id: str) -> None:
        def worker():
            try:
                self._on_status("transcribing", f"Loading {model_id} into RAM...", 0.0)
                self.engine.ensure_loaded(model_id)
                print(f"[dictation] Preloaded model into RAM: {model_id}", flush=True)
                if self._on_ram_changed:
                    self._on_ram_changed(self.engine.loaded_model_id)
                self._on_status("done", f"Loaded in RAM: {model_id}", 0.0)
            except Exception as exc:
                print(f"[dictation] Preload failed: {exc}", flush=True)
                self._on_status("error", f"Load failed: {exc}", 0.0)
        threading.Thread(target=worker, name="vmic-whisper-load", daemon=True).start()

    def unload_model(self) -> None:
        self.engine.unload()
        self._model_ready = False
        if self._on_ram_changed:
            self._on_ram_changed(None)
        self._on_status("idle", "Model unloaded from RAM.", 0.0)

    def notify_phone_stream_stopped(self) -> None:
        with self._lock:
            is_phone_listening = self._state == "listening" and self._source_label == "Phone Virtual Mic"
        if is_phone_listening:
            print("[dictation] Phone stream stopped — flushing remaining audio", flush=True)
            self.stop_and_transcribe()

    def toggle(self) -> None:
        with self._lock:
            cur = self._state
        if cur == "listening":
            self.stop_and_transcribe()
        elif cur in ("idle", "done", "error"):
            self.start_listening()

    def _ensure_worker_started(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._worker_thread = threading.Thread(
            target=self._chunk_worker_loop,
            name="vmic-whisper-worker",
            daemon=True,
        )
        self._worker_thread.start()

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
            self._batch_chunks = []
            self._chunker = SpeechChunker(
                pause_sec=self.cfg.dictation_pause_ms / 1000.0,
                max_chunk_sec=self.cfg.dictation_max_chunk_sec,
            )
            self._listen_started_at = time.monotonic()
            self._emitted_any_in_session = False
            self._model_ready = self.engine.loaded_model_id == model_id
            self._state = "listening"

        self._ensure_worker_started()

        mode = (self.cfg.dictation_input_mode or "auto").lower()
        receiver = self._get_receiver()
        phone_live = bool(receiver is not None and receiver.is_streaming_live())

        if mode in ("auto", "phone") and phone_live:
            self._source_label = "Phone Virtual Mic"
            self._sample_rate = 16000
            receiver.set_audio_tap(self._on_pcm_frame)
            self._announce_listening(model_id)
        elif mode == "phone" and not phone_live:
            with self._lock:
                self._state = "idle"
            msg = "Phone mic is not streaming right now."
            self._on_status("error", msg, 0.0)
            self._on_log(msg)
            return
        else:
            ok = self._start_local_mic(model_id)
            if not ok:
                with self._lock:
                    self._state = "idle"
                return

        # Auto-load model into RAM immediately while capturing speech so zero words are lost!
        if not self._model_ready:
            threading.Thread(target=self._autoload_model, args=(model_id,), daemon=True).start()
        elif self._on_ram_changed:
            self._on_ram_changed(model_id)

        self._cancel_max_timer()
        # Allow longer continuous live sessions (10 min safety cap)
        self._max_duration_timer = threading.Timer(600.0, self.stop_and_transcribe)
        self._max_duration_timer.daemon = True
        self._max_duration_timer.start()

    def _announce_listening(self, model_id: str) -> None:
        rt_tag = "Live" if self.cfg.dictation_realtime_mode else "Batch"
        if self._model_ready:
            label = f"Listening ({self._source_label} • {rt_tag})..."
        else:
            label = f"Loading {model_id} + Listening..."
        msg = f"Dictation started [{rt_tag}] from {self._source_label} (model={model_id}, lang={self.cfg.whisper_language})"
        print(f"[dictation] {msg}", flush=True)
        self._on_status("listening", label, 0.0)
        self._on_log(msg)

    def _autoload_model(self, model_id: str) -> None:
        t0 = time.monotonic()
        try:
            self.engine.ensure_loaded(model_id)
            self._model_ready = True
            elapsed = time.monotonic() - t0
            print(f"[dictation] Auto-loaded {model_id} into RAM in {elapsed:.2f}s", flush=True)
            if self._on_ram_changed:
                self._on_ram_changed(self.engine.loaded_model_id)
        except Exception as exc:
            print(f"[dictation] Auto-load error: {exc}", flush=True)
            self._on_status("error", f"Model load failed: {exc}", 0.0)

    def _on_pcm_frame(self, pcm_bytes: bytes, sample_rate: int) -> None:
        if len(pcm_bytes) < 2:
            return
        aligned_len = (len(pcm_bytes) // 2) * 2
        arr = np.frombuffer(pcm_bytes[:aligned_len], dtype="<i2").astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0

        ready_chunk: bytes | None = None
        with self._lock:
            if self._state != "listening":
                return
            self._sample_rate = sample_rate
            if self.cfg.dictation_realtime_mode:
                ready_chunk = self._chunker.push(pcm_bytes[:aligned_len], sample_rate, rms)
            else:
                self._batch_chunks.append(pcm_bytes[:aligned_len])

        if ready_chunk:
            self._enqueue_chunk(ready_chunk, sample_rate, is_final=False)

        self._emit_level(rms)

    def _start_local_mic(self, model_id: str) -> bool:
        if platform.system().lower() == "windows":
            return self._start_local_mic_windows(model_id)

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
                    self._on_pcm_frame(data, 16000)
            except Exception:
                pass

        self._local_thread = threading.Thread(target=reader, name="vmic-dictate-rec", daemon=True)
        self._local_thread.start()
        self._announce_listening(model_id)
        return True

    def _start_local_mic_windows(self, model_id: str) -> bool:
        try:
            import sounddevice as sd
        except ImportError:
            msg = "Install 'sounddevice' to record from Windows PC microphone."
            self._on_status("error", msg, 0.0)
            self._on_log(msg)
            return False

        self._stop_local.clear()
        self._sample_rate = 16000
        self._source_label = "PC Microphone"
        try:
            def _callback(indata, _frames, _time_info, _status):
                if self._stop_local.is_set():
                    return
                self._on_pcm_frame(bytes(indata), 16000)

            stream = sd.RawInputStream(
                samplerate=16000,
                blocksize=320,  # 20 ms @ 16 kHz mono int16
                channels=1,
                dtype="int16",
                callback=_callback,
            )
            stream.start()
            self._local_sd_stream = stream
        except Exception as exc:
            msg = f"Failed to start Windows mic: {exc}"
            self._on_status("error", msg, 0.0)
            self._on_log(msg)
            return False

        self._announce_listening(model_id)
        return True

    def _emit_level(self, rms: float) -> None:
        now = time.monotonic()
        if now - self._last_level_emit_at < 0.08:
            return
        self._last_level_emit_at = now
        dur = max(0.0, now - self._listen_started_at)
        if not self._model_ready:
            msg = f"Loading {self.cfg.whisper_model}... • {dur:.1f}s"
        elif self._pending_jobs > 0:
            msg = f"Live ({self._pending_jobs} chunk) • {dur:.1f}s"
        else:
            mode = "Live" if self.cfg.dictation_realtime_mode else "Batch"
            msg = f"Listening ({self._source_label} • {mode}) • {dur:.1f}s"
        self._on_status("listening", msg, min(1.0, rms * 3.5))

    def _enqueue_chunk(self, pcm: bytes, sample_rate: int, is_final: bool) -> None:
        with self._lock:
            self._pending_jobs += 1
        self._chunk_queue.put((pcm, sample_rate, self.cfg.whisper_model, self.cfg.whisper_language, is_final))

    def stop_and_transcribe(self) -> None:
        self._cancel_max_timer()
        tail_pcm: bytes | None = None
        sr = self._sample_rate
        has_pending = False

        with self._lock:
            if self._state != "listening":
                return
            self._state = "transcribing"
            if self.cfg.dictation_realtime_mode:
                tail_pcm = self._chunker.flush()
            else:
                if self._batch_chunks:
                    tail_pcm = b"".join(self._batch_chunks)
                self._batch_chunks = []
            has_pending = self._pending_jobs > 0

        receiver = self._get_receiver()
        if receiver is not None:
            receiver.set_audio_tap(None)
        self._stop_local_mic()

        if tail_pcm:
            self._enqueue_chunk(tail_pcm, sr, is_final=True)
            self._on_status("transcribing", f"Finishing transcription ({self.cfg.whisper_model})...", 0.0)
        elif has_pending:
            # Wait for in-flight live chunks to finish and mark final
            self._chunk_queue.put((b"", sr, self.cfg.whisper_model, self.cfg.whisper_language, True))
            self._on_status("transcribing", "Finishing live chunks...", 0.0)
        else:
            with self._lock:
                self._state = "idle"
            if not self._emitted_any_in_session:
                self._on_status("idle", "No speech captured.", 0.0)
            else:
                self._on_status("done", "Dictation stopped.", 0.0)

    def _chunk_worker_loop(self) -> None:
        while True:
            item = self._chunk_queue.get()
            if item is None:
                return
            pcm, sample_rate, model_id, language, is_final = item
            try:
                if pcm:
                    t0 = time.monotonic()
                    is_rt = bool(self.cfg.dictation_realtime_mode)
                    text = self.engine.transcribe_pcm16(
                        pcm,
                        sample_rate=sample_rate,
                        model_id=model_id,
                        language=language,
                        skip_vad=is_rt,
                    )
                    self._model_ready = True
                    if self._on_ram_changed:
                        self._on_ram_changed(self.engine.loaded_model_id)
                    elapsed = time.monotonic() - t0
                    if text:
                        emit_text = (text + " ") if is_rt else text
                        ok, detail = type_text_at_cursor(
                            emit_text,
                            auto_paste=self.cfg.dictation_auto_paste,
                            shift_paste=self.cfg.dictation_shift_paste,
                            restore_clipboard=self.cfg.dictation_restore_clipboard,
                        )
                        self._emitted_any_in_session = True
                        preview = text if len(text) <= 52 else (text[:49] + "...")
                        print(f"[dictation] ({elapsed:.2f}s, {detail}) {text}", flush=True)
                        self._on_transcript(text, f"{elapsed:.1f}s • {detail}")
                        if self._state == "listening":
                            self._on_status("listening", f"Live: {preview}", 0.0)
                        else:
                            self._on_status("done", f"{'Typed' if ok else 'Copied'}: {preview}", 0.0)
                    else:
                        print(f"[dictation] Chunk empty ({elapsed:.2f}s, bytes={len(pcm)})", flush=True)
            except Exception as exc:
                print(f"[dictation] ERROR: {exc}", flush=True)
                self._on_status("error", f"Transcription failed: {exc}", 0.0)
                self._on_log(f"Whisper error: {exc}")
            finally:
                with self._lock:
                    if pcm:
                        self._pending_jobs = max(0, self._pending_jobs - 1)
                    remaining = self._pending_jobs
                    if is_final and remaining == 0 and self._state == "transcribing":
                        self._state = "done" if self._emitted_any_in_session else "idle"
                        if not self._emitted_any_in_session:
                            self._on_status("idle", "No speech detected.", 0.0)
                        else:
                            self._on_status("done", "Dictation complete.", 0.0)

    def _stop_local_mic(self) -> None:
        self._stop_local.set()
        sd_stream = self._local_sd_stream
        self._local_sd_stream = None
        if sd_stream is not None:
            try:
                sd_stream.stop()
                sd_stream.close()
            except Exception:
                pass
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
        self._chunk_queue.put(None)
        with self._lock:
            self._state = "idle"
