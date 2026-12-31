"""MDD verification suite for Windows parity (runs safely on Linux via mocks/simulation)."""

from __future__ import annotations

import importlib
import sys
import types
from unittest import mock

import numpy as np

from app.audio_backend import create_backend
from app.audio_backend.windows_wasapi import WindowsWasapiBackend, _resample_pcm16_mono
from app.whisper.hotkey import DictationIpcServer, qt_hotkey_to_win32, send_ipc_command


def test_text_typer_imports_without_fcntl():
    with mock.patch.dict(sys.modules, {"fcntl": None}):
        mod = importlib.import_module("app.whisper.text_typer")
        mod = importlib.reload(mod)
        assert mod.fcntl is None
        assert mod._send_paste_uinput() is False
    # Restore normal module state after test
    importlib.reload(mod)


def test_win32_hotkey_parser():
    # Ctrl+Alt+Space -> MOD_CONTROL(2) | MOD_ALT(1) | MOD_NOREPEAT(0x4000), VK_SPACE(0x20)
    assert qt_hotkey_to_win32("Ctrl+Alt+Space") == (0x4003, 0x20)
    assert qt_hotkey_to_win32("Win+Shift+M") == (0x400C, ord("M"))
    assert qt_hotkey_to_win32("Alt+F9") == (0x4001, 0x78)
    assert qt_hotkey_to_win32("Ctrl+Shift+D") == (0x4006, ord("D"))
    assert qt_hotkey_to_win32("Ctrl+Alt") is None
    assert qt_hotkey_to_win32("") is None


def test_windows_loopback_tcp_ipc_and_token_auth(tmp_path):
    state_file = tmp_path / "ipc.json"
    calls: list[str] = []
    srv = DictationIpcServer(
        on_toggle=lambda: calls.append("TOGGLE"),
        on_stop=lambda: calls.append("STOP"),
        on_show=lambda: calls.append("SHOW"),
        state_file=state_file,
    )
    srv.start()
    try:
        assert state_file.exists()
        assert send_ipc_command("SHOW", state_file=state_file) is True
        assert send_ipc_command("TOGGLE", state_file=state_file) is True
        assert send_ipc_command("STOP", state_file=state_file) is True
        assert calls == ["SHOW", "TOGGLE", "STOP"]

        # Tampered token must be rejected
        bad_file = tmp_path / "bad_ipc.json"
        import json
        info = json.loads(state_file.read_text(encoding="utf-8"))
        info["token"] = "wrong-token"
        bad_file.write_text(json.dumps(info), encoding="utf-8")
        assert send_ipc_command("SHOW", state_file=bad_file) is False
        assert len(calls) == 3
    finally:
        srv.stop()
        assert not state_file.exists()


def test_windows_backend_dedup_wasapi_and_resample():
    opened: list[tuple[int, int, float]] = []
    captured_cb = []

    class FakeStream:
        def __init__(self, samplerate, blocksize, channels, dtype, device, latency, callback):
            if samplerate == 16000:
                raise RuntimeError("Invalid sample rate (simulate VB-CABLE locked at 48 kHz)")
            opened.append((samplerate, channels, latency))
            captured_cb.append(callback)
            self.active = True

        def start(self):
            pass

        def stop(self):
            self.active = False

        def close(self):
            pass

    fake_sd = types.SimpleNamespace(
        query_hostapis=lambda: [
            {"name": "MME"},
            {"name": "Windows WASAPI"},
        ],
        query_devices=lambda: [
            {"name": "CABLE Input (VB-Audio)", "max_output_channels": 2, "hostapi": 0, "default_samplerate": 48000},
            {"name": "Speakers (Realtek)", "max_output_channels": 2, "hostapi": 1, "default_samplerate": 48000},
            {"name": "CABLE Input (VB-Audio)", "max_output_channels": 2, "hostapi": 1, "default_samplerate": 48000},
            {"name": "Mic In", "max_output_channels": 0, "max_input_channels": 1, "hostapi": 1, "default_samplerate": 48000},
        ],
        RawOutputStream=FakeStream,
    )

    with mock.patch.dict(sys.modules, {"sounddevice": fake_sd}):
        names = WindowsWasapiBackend.list_output_devices()
        assert names == ["Speakers (Realtek)", "CABLE Input (VB-Audio)"]

        backend = WindowsWasapiBackend()
        backend.start(sample_rate=16000)
        assert backend.is_running() is True
        # Prefers default_samplerate (48000 Hz), stereo (2 ch) L=R, and 80ms low-latency VM-safe stream
        assert opened == [(48000, 2, 0.08)]
        assert backend.virtual_device_name == "CABLE Input (VB-Audio)"

        # Push 3 x 20ms @ 16 kHz (60ms > 40ms prebuffer) and pull via real-time callback
        pcm_16k = np.full(320, 1000, dtype="<i2").tobytes()
        for _ in range(3):
            backend.write_pcm(pcm_16k)

        outbuf = bytearray(960 * 2 * 2)  # 20ms @ 48kHz stereo int16
        captured_cb[0](outbuf, 960, None, None)
        arr = np.frombuffer(bytes(outbuf), dtype="<i2").reshape(-1, 2)
        assert np.all(arr[:, 0] == arr[:, 1])
        assert int(np.max(np.abs(arr))) >= 990

        backend.stop()
        assert backend.is_running() is False

    # Verify continuous resampler preserves length & eliminates chunk-boundary jump
    from app.audio_backend.windows_wasapi import _resample_pcm16_mono_continuous
    chunk1, prev = _resample_pcm16_mono_continuous(np.linspace(0, 1000, 320, dtype="<i2").tobytes(), 16000, 48000, None)
    chunk2, _ = _resample_pcm16_mono_continuous(np.full(320, 1000, dtype="<i2").tobytes(), 16000, 48000, prev)
    assert len(chunk1) == 1920 and len(chunk2) == 1920
    first_of_chunk2 = int(np.frombuffer(chunk2, dtype="<i2")[0])
    assert abs(first_of_chunk2 - 1000) <= 5
    out = _resample_pcm16_mono(np.full(320, 1000, dtype="<i2").tobytes(), 16000, 48000)
    assert len(out) == 1920


def test_create_backend_selects_windows_even_with_linux_config():
    with mock.patch("platform.system", return_value="Windows"):
        backend = create_backend(preferred="pipewire", windows_output_device="CABLE Input")
        assert isinstance(backend, WindowsWasapiBackend)
        assert backend.virtual_device_name == "CABLE Input"
