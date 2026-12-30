"""Factory that selects the best VirtualMicBackend for the current OS and audio server."""

from __future__ import annotations

import platform

from .base import VirtualMicBackend
from .linux_pipewire import LinuxPipeWireBackend, is_pipewire_available
from .linux_pulse import LinuxPulseBackend, is_pulse_available
from .windows_wasapi import WindowsWasapiBackend


def create_backend(preferred: str = "auto", windows_output_device: str = "") -> VirtualMicBackend:
    choice = (preferred or "auto").strip().lower()
    system = platform.system().lower()

    if choice == "windows":
        return WindowsWasapiBackend(output_device_name=windows_output_device)
    if "windows" in system:
        return WindowsWasapiBackend(output_device_name=windows_output_device)

    if choice == "pipewire":
        return LinuxPipeWireBackend()
    if choice == "pulse":
        return LinuxPulseBackend()

    if is_pipewire_available():
        return LinuxPipeWireBackend()
    if is_pulse_available():
        return LinuxPulseBackend()

    raise RuntimeError(
        "No supported virtual mic backend found. On Ubuntu, ensure PipeWire (pw-cli, pw-cat) "
        "or PulseAudio (pactl, pacat) is running. On Windows, install VB-CABLE and sounddevice."
    )
