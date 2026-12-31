"""Lightweight PCM DSP: Gain, Mute, optional Noise Gate, Soft Limiter, and perceptual dB meter."""

from __future__ import annotations

import math

import numpy as np


def rms_to_meter_level(rms: float) -> float:
    """
    Convert linear RMS (0.0–1.0) to a perceptual studio VU meter scale (0.0–1.0).
    Maps -54 dBFS -> 0.0 (silence) and -4 dBFS -> 1.0 (near peak), so quiet speech
    moves clearly and naturally like OBS / Discord meters.
    """
    if rms <= 1e-4:
        return 0.0
    dbfs = 20.0 * math.log10(rms)
    if dbfs <= -54.0:
        return 0.0
    if dbfs >= -4.0:
        return 1.0
    return (dbfs + 54.0) / 50.0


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
        """Returns (processed_s16le_pcm, perceptual_meter_level_0_to_1)."""
        if not pcm_bytes:
            return b"", 0.0

        # Ensure strict int16 sample alignment even if an upstream caller passes odd bytes
        aligned = (len(pcm_bytes) // 2) * 2
        if aligned == 0:
            return b"", 0.0
        if aligned != len(pcm_bytes):
            pcm_bytes = pcm_bytes[:aligned]

        if self.muted or self.gain_percent == 0:
            return bytes(aligned), 0.0

        # Fast path: skip float32 output re-encoding when gain=100% and noise gate is OFF
        if self.gain_percent == 100 and not self.noise_gate_enabled:
            i16 = np.frombuffer(pcm_bytes, dtype="<i2")
            if i16.size == 0:
                return pcm_bytes, 0.0
            f = i16.astype(np.float32)
            rms = float(np.sqrt(np.mean(f * f))) / 32768.0
            return pcm_bytes, rms_to_meter_level(rms)

        samples = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0

        gain = self.gain_percent / 100.0
        if self.noise_gate_enabled:
            target = 1.0 if rms >= self.noise_gate_threshold else 0.05
            alpha = 0.45 if target > self._gate_gain else 0.12
            self._gate_gain = (1.0 - alpha) * self._gate_gain + alpha * target
            gain *= self._gate_gain

        samples *= gain

        abs_max = float(np.max(np.abs(samples))) if samples.size else 0.0
        if abs_max > 0.90:
            samples = np.tanh(samples * 1.15) / np.tanh(1.15)

        out_rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
        out_i16 = np.clip(samples * 32767.0, -32768.0, 32767.0).astype("<i2")
        return out_i16.tobytes(), rms_to_meter_level(out_rms)
