from app.jitter_buffer import AdaptiveJitterBuffer


def test_priming_and_playout():
    jb = AdaptiveJitterBuffer(target_ms=60, sample_rate=16000)
    frame = b"\x10\x00" * 320  # 640 bytes = 20 ms

    # Before priming (only 1 frame = 20 ms < 60 ms)
    jb.push(frame, seq=0)
    chunk, is_real = jb.pop_chunk(640)
    assert is_real is False
    assert len(chunk) == 640

    # Push 2 more frames -> total 60 ms -> primed!
    jb.push(frame, seq=1)
    jb.push(frame, seq=2)
    chunk, is_real = jb.pop_chunk(640)
    assert is_real is True
    assert chunk == frame


def test_bounds_latency_by_dropping_oldest():
    jb = AdaptiveJitterBuffer(target_ms=40, max_ms=100, sample_rate=16000)
    for seq in range(20):  # 400 ms pushed > 100 ms max
        jb.push(bytes([seq]) * 640, seq=seq)
    stats = jb.stats()
    assert stats.dropped_late_frames > 0
    assert stats.buffered_ms <= 105.0


def test_underrun_fades_smoothly_to_silence():
    jb = AdaptiveJitterBuffer(target_ms=20, sample_rate=16000)
    loud_sample = (12000).to_bytes(2, "little", signed=True)
    jb.push(loud_sample * 320, seq=0)
    _, ok = jb.pop_chunk(640)
    assert ok is True

    # Next read triggers underrun fade instead of abrupt jump to 0
    fade, ok = jb.pop_chunk(640)
    assert ok is False
    first_fade = int.from_bytes(fade[0:2], "little", signed=True)
    last_fade = int.from_bytes(fade[-2:], "little", signed=True)
    assert 0 < first_fade < 12000
    assert last_fade == 0
