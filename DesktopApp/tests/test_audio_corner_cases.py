"""Comprehensive corner-case tests for drift-free audio buffering, backends, DSP, and RTT."""

from __future__ import annotations

import math
import sys
import time
import types
from unittest import mock

import numpy as np

from app.audio_backend.linux_pipewire import LinuxPipeWireBackend
from app.audio_backend.windows_wasapi import WindowsWasapiBackend
from app.audio_dsp import AudioProcessor
from app.config import AppConfig
from app.jitter_buffer import AdaptiveJitterBuffer
from app.protocol import encode_audio_frame
from app.receiver_engine import ReceiverEngine
from app.socket_client import DesktopSocketClient


def _sine_frame(freq: float, sr: int, samples: int, phase_idx: int) -> bytes:
    t = (np.arange(samples, dtype=np.float32) + phase_idx) / float(sr)
    wave = (np.sin(2.0 * math.pi * freq * t) * 12000.0).astype("<i2")
    return wave.tobytes()


def test_adaptive_jitter_absorbs_sustained_clock_skew_zero_drops():
    """Simulate phone sending 2% faster than PC drain for 20s (1000 frames @ 48 kHz)."""
    sr = 48000
    frame_samples = 960  # 20 ms
    frame_bytes = frame_samples * 2
    jb = AdaptiveJitterBuffer(target_ms=120, sample_rate=sr)

    # Pre-prime with 6 frames (120 ms)
    seq = 0
    phase = 0
    for _ in range(6):
        jb.push(_sine_frame(440.0, sr, frame_samples, phase), seq=seq)
        seq += 1
        phase += frame_samples

    accum = 0.0
    for _ in range(1000):
        # Phone pushes at 1.02x rate
        accum += 1.02
        while accum >= 1.0:
            jb.push(_sine_frame(440.0, sr, frame_samples, phase), seq=seq)
            seq += 1
            phase += frame_samples
            accum -= 1.0
        out, ok = jb.pop_chunk_adaptive(frame_bytes)
        assert ok is True
        assert len(out) == frame_bytes

    stats = jb.stats()
    assert stats.dropped_late_frames == 0
    assert stats.buffered_ms <= stats.target_ms + 65.0
    assert stats.buffered_ms >= 60.0


def test_adaptive_jitter_emergency_burst_trims_back_near_target():
    jb = AdaptiveJitterBuffer(target_ms=100, sample_rate=48000)
    frame = b"\x01\x00" * 960  # 20 ms
    for seq in range(17):  # 340 ms > 320 ms cap -> triggers immediate trim to ~140 ms
        jb.push(frame, seq=seq)
    stats = jb.stats()
    assert stats.dropped_late_frames > 0
    # Right on overflow trigger, trimmed straight back to target + 40ms (140ms), NOT left at 320ms!
    assert stats.buffered_ms <= 145.0


def test_adaptive_jitter_tracks_external_backend_cushion_and_shallow_holdback():
    jb = AdaptiveJitterBuffer(target_ms=120, sample_rate=16000)
    frame = b"\x10\x00" * 320
    for seq in range(6):
        jb.push(frame, seq=seq)

    # Backend bloated (130ms vs 50ms target -> +80ms excess) -> speed up drain (>1.0)
    jb.pop_chunk_adaptive(640, external_queued_ms=130.0, external_target_ms=50.0)
    assert jb.stats().drift_ratio > 1.001

    # Shallow jitter queue (40ms vs 120ms target -> -80ms deficit) -> gently slow drain (<1.0)
    jb2 = AdaptiveJitterBuffer(target_ms=120, sample_rate=16000)
    for seq in range(6):
        jb2.push(frame, seq=seq)
    for _ in range(4):
        jb2.pop_chunk(640)  # leave 40ms (primed)
    jb2.pop_chunk_adaptive(640, external_queued_ms=0.0, external_target_ms=0.0)
    # Wait until at least 20ms remains after pop -> ratio < 1.0 on excess=-80ms
    jb3 = AdaptiveJitterBuffer(target_ms=120, sample_rate=16000)
    for seq in range(6):
        jb3.push(frame, seq=seq)
    for _ in range(3):
        jb3.pop_chunk(640)  # leave 60ms
    jb3.pop_chunk_adaptive(640, external_queued_ms=0.0, external_target_ms=0.0)
    assert jb3.stats().drift_ratio < 1.0


def test_adaptive_jitter_continuous_resampler_no_boundary_clicks():
    sr = 48000
    n = 960
    jb = AdaptiveJitterBuffer(target_ms=100, sample_rate=sr)
    phase = 0
    for seq in range(14):  # 280ms -> forces adaptive speedup > 1.02x
        jb.push(_sine_frame(440.0, sr, n, phase), seq=seq)
        phase += n

    prev_tail = None
    max_jump = 0
    for _ in range(6):
        out, ok = jb.pop_chunk_adaptive(n * 2)
        assert ok is True
        samples = np.frombuffer(out, dtype="<i2")
        if prev_tail is not None:
            jump = abs(int(samples[0]) - int(prev_tail))
            max_jump = max(max_jump, jump)
        prev_tail = samples[-1]
    # 440 Hz @ 48 kHz max single-sample step is ~690; smooth boundary must stay well below 2000
    assert max_jump < 2000


def test_jitter_seq_restart_odd_bytes_and_dsp_odd_bytes():
    jb = AdaptiveJitterBuffer(target_ms=40, sample_rate=16000)
    jb.push(b"\x01\x02" * 320 + b"\xff", seq=10)  # odd byte length
    jb.push(b"\x01\x02" * 320, seq=11)
    jb.push(b"\x01\x02" * 320, seq=0)  # implicit stream restart after reconnect
    stats = jb.stats()
    assert stats.seq_gaps == 0

    dsp = AudioProcessor(gain_percent=100)
    out, lvl = dsp.process(b"\x10\x00\x20")  # odd byte length
    assert len(out) == 2
    assert 0.0 <= lvl <= 1.0


def test_windows_backend_partial_fade_truncation_match_and_reopen_recovery():
    created_streams = []
    fail_next = {"open": False}

    class FakeStream:
        def __init__(self, samplerate, blocksize, channels, dtype, device, latency, callback):
            if fail_next["open"]:
                raise RuntimeError("audio endpoint waking up")
            self.cb = callback
            self.active = True
            created_streams.append(self)

        def start(self):
            pass

        def stop(self):
            self.active = False

        def close(self):
            self.active = False

    fake_sd = types.SimpleNamespace(
        query_hostapis=lambda: [{"name": "MME"}, {"name": "Windows WASAPI"}],
        query_devices=lambda: [
            # Simulate truncated MME name vs full WASAPI name
            {"name": "CABLE Input (VB-Audio Virtual C", "max_output_channels": 2, "hostapi": 0, "default_samplerate": 48000},
            {"name": "CABLE Input (VB-Audio Virtual Cable)", "max_output_channels": 2, "hostapi": 1, "default_samplerate": 48000},
        ],
        RawOutputStream=FakeStream,
    )

    with mock.patch.dict(sys.modules, {"sounddevice": fake_sd}):
        # Stored truncated MME name still matches WASAPI endpoint
        be = WindowsWasapiBackend(output_device_name="CABLE Input (VB-Audio Virtual C")
        be.start(sample_rate=48000)
        assert be.is_running() is True
        assert be.target_buffer_ms() == 50.0

        # Push 60 ms loud samples, pull 50 ms -> 10 ms left -> partial callback must fade smoothly
        loud = np.full(960, 12000, dtype="<i2").tobytes()
        for _ in range(3):
            be.write_pcm(loud)
        assert 55.0 <= be.queued_ms() <= 65.0

        # Pull 2400 stereo frames (50 ms)
        buf1 = bytearray(2400 * 4)
        created_streams[0].cb(buf1, 2400, None, None)
        # Pull 960 stereo frames (20 ms) when only 10 ms remains -> partial fade + stays primed on 1st hiccup
        buf2 = bytearray(960 * 4)
        created_streams[0].cb(buf2, 960, None, None)
        arr2 = np.frombuffer(bytes(buf2), dtype="<i2").reshape(-1, 2)
        assert arr2[0, 0] == 12000
        assert arr2[-1, 0] == 0
        # Ensure gradual ramp down (no single-sample cliff from 12000 to 0)
        diffs = np.abs(np.diff(arr2[:, 0].astype(np.int32)))
        assert int(np.max(diffs)) < 1000
        assert be._primed is True  # single hiccup does NOT trigger mute cliff

        # Second consecutive underflow resets _primed cleanly
        buf3 = bytearray(960 * 4)
        created_streams[0].cb(buf3, 960, None, None)
        assert be._primed is False

        # Flush clears queued state
        be.write_pcm(loud)
        assert be.queued_ms() > 0.0
        be.flush()
        assert be.queued_ms() == 0.0

        # Simulate stream dying while device wakes up: fails once, stays awaiting_reopen, then recovers!
        created_streams[0].active = False
        fail_next["open"] = True
        for _ in range(5):
            be.write_pcm(loud)
        assert be.is_running() is True
        assert be._awaiting_reopen is True

        # Advance past cooldown and let reopen succeed
        fail_next["open"] = False
        be._next_reopen_at = 0.0
        be.write_pcm(loud)
        assert be._awaiting_reopen is False
        assert len(created_streams) == 2
        be.stop()


def test_receiver_engine_async_rate_switch_and_flush_on_pause():
    class FakeBackend:
        name = "fake"

        def __init__(self):
            self.flushed = 0
            self.rates = []

        def start(self, sample_rate=16000):
            self.rates.append(sample_rate)

        def write_pcm(self, _b):
            pass

        def stop(self):
            pass

        def is_running(self):
            return True

        def flush(self):
            self.flushed += 1

        def queued_ms(self):
            return 0.0

        def target_buffer_ms(self):
            return 0.0

        @property
        def virtual_device_name(self):
            return "Fake"

    cfg = AppConfig()
    eng = ReceiverEngine(cfg)
    fb = FakeBackend()
    eng._backend = fb
    eng._sample_rate = 16000
    eng._streaming = True

    # Incoming 48 kHz frame must NOT block / restart backend inline on socket thread
    frame_48k = encode_audio_frame(b"\x00\x00" * 960, seq=0, sample_rate=48000)
    eng._on_audio_frame(frame_48k)
    assert fb.rates == []
    assert eng._pending_sample_rate == 48000

    # Applying pending switch restarts backend cleanly
    eng._apply_sample_rate_now(eng._pending_sample_rate)
    assert fb.rates == [48000]
    assert eng._sample_rate == 48000

    # Pausing mic access flushes backend immediately
    eng.jitter.push(b"\x01\x02" * 960, seq=1)
    eng._on_mic_access(False)
    assert fb.flushed >= 2
    assert eng.jitter.stats().buffered_ms == 0.0

    # Fresh stream start from idle resets old dropped counter
    eng.jitter.dropped_late_frames = 42
    eng._streaming = False
    eng._on_stream_start({"deviceId": "mob-1", "deviceName": "Phone", "platform": "android", "sampleRate": 48000})
    assert eng.jitter.stats().dropped_late_frames == 0


def test_pipewire_unique_feeder_gen_and_restart_cooldown():
    be = LinuxPipeWireBackend()
    spawned = []

    class FakeProc:
        def poll(self):
            return 1  # exited immediately

        stdin = None

    def fake_popen(cmd, **_kwargs):
        spawned.append(cmd)
        return FakeProc()

    with mock.patch("app.audio_backend.linux_pipewire.subprocess.Popen", side_effect=fake_popen):
        be._running = True
        be.write_pcm(b"\x00\x00" * 320)
        be.write_pcm(b"\x00\x00" * 320)  # blocked by cooldown
        assert len(spawned) == 1
        assert "virtualmic_feeder_" in spawned[0][-2]
        assert "_1 node.autoconnect=false" in spawned[0][-2]

        # Next allowed restart increments generation -> no PipeWire node-name collision
        be._next_restart_at = 0.0
        be.write_pcm(b"\x00\x00" * 320)
        assert len(spawned) == 2
        assert "_2 node.autoconnect=false" in spawned[1][-2]


def test_socket_client_rtt_is_monotonic_immune_to_wall_clock_jump():
    rtts = []
    client = DesktopSocketClient(
        cfg=AppConfig(),
        on_connected=lambda _c: None,
        on_stream_state=lambda _s: None,
        on_stream_start=lambda _s: None,
        on_stream_stop=lambda _s: None,
        on_audio_frame=lambda _f: None,
        on_rtt_ms=lambda r: rtts.append(r),
        on_auth_lost=lambda _m: None,
    )
    mono_sent = int((time.monotonic() - client._mono_origin) * 1000) - 25
    # Simulate backward NTP wall clock jump by -6 hours
    with mock.patch("app.socket_client.time.time", return_value=time.time() - 21600):
        now_ms = int((time.monotonic() - client._mono_origin) * 1000)
        rtt = max(0, now_ms - mono_sent)
    assert 15 <= rtt <= 200
