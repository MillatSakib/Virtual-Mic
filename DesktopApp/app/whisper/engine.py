"""Lazy-loading faster-whisper transcription engine tuned for low-latency CPU/GPU dictation."""

from __future__ import annotations

import os
import threading

import numpy as np

from .model_manager import MODEL_BY_ID, get_downloaded_snapshot_path


def resample_to_16k(samples_f32: np.ndarray, src_rate: int) -> np.ndarray:
    if src_rate == 16000 or samples_f32.size == 0:
        return samples_f32
    ratio = 16000.0 / float(src_rate)
    out_len = max(1, int(round(samples_f32.size * ratio)))
    x_old = np.linspace(0.0, 1.0, samples_f32.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, out_len, endpoint=False)
    return np.interp(x_new, x_old, samples_f32).astype(np.float32)


class WhisperEngine:
    def __init__(self):
        self._lock = threading.Lock()
        self._loaded_model_id: str | None = None
        self._model = None

    @property
    def loaded_model_id(self) -> str | None:
        return self._loaded_model_id

    def unload(self) -> None:
        with self._lock:
            self._model = None
            self._loaded_model_id = None

    def ensure_loaded(self, model_id: str) -> None:
        with self._lock:
            if self._model is not None and self._loaded_model_id == model_id:
                return
            spec = MODEL_BY_ID.get(model_id)
            if not spec:
                raise ValueError(f"Unknown Whisper model: {model_id}")
            snap = get_downloaded_snapshot_path(model_id)
            if snap is None:
                raise FileNotFoundError(
                    f"Whisper model '{spec.label}' is not downloaded yet. Download it first."
                )
            from faster_whisper import WhisperModel

            threads = max(2, min(8, os.cpu_count() or 4))
            self._model = WhisperModel(
                str(snap),
                device="cpu",
                compute_type="int8",
                cpu_threads=threads,
            )
            self._loaded_model_id = model_id

    def transcribe_pcm16(
        self,
        pcm_s16le_mono: bytes,
        sample_rate: int = 16000,
        model_id: str = "base",
        language: str = "auto",
        skip_vad: bool = False,
    ) -> str:
        if not pcm_s16le_mono:
            return ""
        self.ensure_loaded(model_id)

        audio = np.frombuffer(pcm_s16le_mono, dtype="<i2").astype(np.float32) / 32768.0
        if audio.size < 1600:  # < 100 ms
            return ""
        audio = resample_to_16k(audio, sample_rate)

        # Skip pure silence fast
        rms = float(np.sqrt(np.mean(audio * audio)))
        if rms < 0.002:
            return ""

        lang_arg = None if (not language or language == "auto") else language
        with self._lock:
            segments, _info = self._model.transcribe(
                audio,
                language=lang_arg,
                beam_size=1,
                best_of=1,
                vad_filter=not skip_vad,
                vad_parameters={
                    "threshold": 0.35,
                    "min_speech_duration_ms": 150,
                    "min_silence_duration_ms": 500,
                    "speech_pad_ms": 250,
                },
                condition_on_previous_text=False,
            )
            parts = [seg.text.strip() for seg in segments if seg.text and seg.text.strip()]
            text = " ".join(parts).strip()

            # Fallback retry without VAD if real speech energy exists (helps soft Bengali/phone mics)
            if not skip_vad and not text and rms >= 0.008:
                segments, _info = self._model.transcribe(
                    audio,
                    language=lang_arg,
                    beam_size=1,
                    best_of=1,
                    vad_filter=False,
                    condition_on_previous_text=False,
                )
                parts = [seg.text.strip() for seg in segments if seg.text and seg.text.strip()]
                text = " ".join(parts).strip()
        return text
