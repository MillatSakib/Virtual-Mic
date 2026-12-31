"""Abstract cross-platform virtual microphone output backend."""

from __future__ import annotations

from abc import ABC, abstractmethod


class VirtualMicBackend(ABC):
    name: str = "base"

    @abstractmethod
    def start(self, sample_rate: int = 16000) -> None:
        """Create/open the virtual microphone pipeline for the given mono s16le sample rate."""

    @abstractmethod
    def write_pcm(self, pcm_s16le_mono: bytes) -> None:
        """Write raw little-endian 16-bit mono PCM audio to the virtual microphone."""

    @abstractmethod
    def stop(self) -> None:
        """Cleanly close streams and destroy any virtual nodes created by this backend."""

    @abstractmethod
    def is_running(self) -> bool:
        """Return True if the backend pipeline is active."""

    def flush(self) -> None:
        """Discard any stale buffered audio immediately (no-op for unbuffered backends)."""

    def queued_ms(self) -> float:
        """Return milliseconds of audio currently queued inside this backend."""
        return 0.0

    def target_buffer_ms(self) -> float:
        """Return nominal steady-state cushion expected inside this backend."""
        return 0.0

    @property
    def virtual_device_name(self) -> str:
        return "Virtual Mic (Phone)"

    @classmethod
    def list_output_devices(cls) -> list[str]:
        return []
