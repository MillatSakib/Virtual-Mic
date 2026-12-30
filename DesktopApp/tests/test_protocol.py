from app.protocol import (
    CODEC_PCM_S16LE_MONO,
    FLAG_VOICE_PROCESSED,
    HEADER_SIZE,
    encode_audio_frame,
    parse_audio_frame,
)


def test_roundtrip_16k():
    payload = bytes(range(256)) + bytes(384)  # 640 bytes (20 ms @ 16 kHz mono)
    raw = encode_audio_frame(
        payload=payload,
        seq=42,
        sample_rate=16000,
        codec=CODEC_PCM_S16LE_MONO,
        flags=FLAG_VOICE_PROCESSED,
        timestamp_ms=1735580000123,
    )
    assert len(raw) == HEADER_SIZE + 640
    parsed = parse_audio_frame(raw)
    assert parsed is not None
    assert parsed.seq == 42
    assert parsed.sample_rate == 16000
    assert parsed.timestamp_ms == 1735580000123
    assert parsed.is_voice_processed is True
    assert parsed.is_muted is False
    assert parsed.payload == payload


def test_rejects_invalid_frames():
    assert parse_audio_frame(b"short") is None
    bad_version = bytearray(encode_audio_frame(b"\x00\x00", seq=1))
    bad_version[0] = 0x99
    assert parse_audio_frame(bytes(bad_version)) is None
    unaligned = encode_audio_frame(b"\x01\x02\x03", seq=1)
    assert parse_audio_frame(unaligned) is None
