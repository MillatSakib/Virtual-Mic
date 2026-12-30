"""
Shared binary frame format (matches Server/src/socket/protocol.js & Android AudioFrameProtocol.java byte-for-byte).

Byte 0     : version (0x01)
Byte 1     : codec (0x01 = PCM s16le mono, 0x02 = Opus mono reserved)
Byte 2     : sampleRateCode (0x01 = 16000, 0x02 = 24000, 0x03 = 48000)
Byte 3     : flags (0x01 = muted, 0x02 = voice_processed)
Bytes 4..7 : seq (uint32 BE)
Bytes 8..15: timestampMs (uint64 BE)
Bytes 16.. : raw audio payload
"""

from __future__ import annotations

from dataclasses import dataclass
import struct
import time

PROTOCOL_VERSION = 0x01
HEADER_SIZE = 16
HEADER_STRUCT = struct.Struct(">BBBBIQ")

CODEC_PCM_S16LE_MONO = 0x01
CODEC_OPUS_MONO = 0x02

FLAG_MUTED = 0x01
FLAG_VOICE_PROCESSED = 0x02

SAMPLE_RATE_BY_CODE = {
    0x01: 16000,
    0x02: 24000,
    0x03: 48000,
}

CODE_BY_SAMPLE_RATE = {v: k for k, v in SAMPLE_RATE_BY_CODE.items()}


@dataclass(slots=True)
class AudioFrame:
    version: int
    codec: int
    sample_rate: int
    flags: int
    seq: int
    timestamp_ms: int
    payload: bytes

    @property
    def is_muted(self) -> bool:
        return bool(self.flags & FLAG_MUTED)

    @property
    def is_voice_processed(self) -> bool:
        return bool(self.flags & FLAG_VOICE_PROCESSED)


def parse_audio_frame(raw: bytes | bytearray | memoryview) -> AudioFrame | None:
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        return None
    if len(raw) < HEADER_SIZE:
        return None

    version, codec, rate_code, flags, seq, timestamp_ms = HEADER_STRUCT.unpack_from(raw, 0)
    if version != PROTOCOL_VERSION:
        return None
    sample_rate = SAMPLE_RATE_BY_CODE.get(rate_code)
    if sample_rate is None:
        return None
    if codec not in (CODEC_PCM_S16LE_MONO, CODEC_OPUS_MONO):
        return None

    payload = bytes(raw[HEADER_SIZE:])
    if codec == CODEC_PCM_S16LE_MONO and (len(payload) % 2 != 0):
        return None

    return AudioFrame(
        version=version,
        codec=codec,
        sample_rate=sample_rate,
        flags=flags,
        seq=seq,
        timestamp_ms=timestamp_ms,
        payload=payload,
    )


def encode_audio_frame(
    payload: bytes,
    seq: int = 0,
    sample_rate: int = 16000,
    codec: int = CODEC_PCM_S16LE_MONO,
    flags: int = 0,
    timestamp_ms: int | None = None,
) -> bytes:
    rate_code = CODE_BY_SAMPLE_RATE.get(sample_rate)
    if rate_code is None:
        raise ValueError(f"Unsupported sample_rate: {sample_rate}")
    if timestamp_ms is None:
        timestamp_ms = int(time.time() * 1000)
    header = HEADER_STRUCT.pack(
        PROTOCOL_VERSION,
        codec,
        rate_code,
        flags & 0xFF,
        seq & 0xFFFFFFFF,
        timestamp_ms & 0xFFFFFFFFFFFFFFFF,
    )
    return header + payload
