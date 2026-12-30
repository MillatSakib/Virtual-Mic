"""Lightweight PCM DSP: Gain, Mute, optional Noise Gate, Soft Limiter, and RMS meter."""

from __future__ import annotations

import numpy as np


class AudioProcessor:
    def __init__(
        self,
        gain_percent: int = 100,
        muted: bool = False,
        noise_gate_enabled: bool = False,
        noise_gate_threshold: float = 0.012,
    ):
        self.gain_percent = max(0, min(200, int(gain_percent)))
        self.muted = bool(muted)
        self.noise_gate_enabled = bool(noise_gate_enabled)
        self.noise_gate_threshold = float(noise_gate_threshold)
        self._gate_gain = 1.0

    def process(self, pcm_bytes: bytes) -> tuple[bytes, float]:
        """Returns (processed_s16le_pcm, rms_level_0_to_1)."""
        if not pcm_bytes:
            return b"", 0.0

        if self.muted or self.gain_percent == 0:
            return bytes(len(pcm_bytes)), 0.0

        # Fast path: skip float32 output re-encoding when gain=100% and noise gate is OFF
        if self.gain_percent == 100 and not self.noise_gate_enabled:
            i16 = np.frombuffer(pcm_bytes, dtype="<i2")
            rms = float(np.sqrt(np.mean(i16.astype(np.float32) ** 2))) / 32768.0 if i16.size else 0.0
            return pcm_bytes, min(1.0, rms * 2.5)

        samples = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0

        gain = self.gain_percent / 100.0
        if self.noise_gate_enabled:
            target = 1.0 if rms >= self.noise_gate_threshold else 0.05
            # Smooth attack / release to avoid choppy syllables
            alpha = 0.45 if target > self._gate_gain else 0.12
            self._gate_gain = (1.0 - alpha) * self._gate_gain + alpha * target
            gain *= self._gate_gain

        samples *= gain

        # Soft limiter above 0.90 to avoid harsh digital clipping
        abs_max = float(np.max(np.abs(samples))) if samples.size else 0.0
        if abs_max > 0.90:
            samples = np.tanh(samples * 1.15) / np.tanh(1.15)

        out_rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
        out_i16 = np.clip(samples * 32767.0, -32768.0, 32767.0).astype("<i2")
        return out_i16.tobytes(), min(1.0, out_rms * 2.5)
