// Shared binary frame format (matches Android AudioFrameProtocol.java & Python protocol.py byte-for-byte)
//
// Byte 0     : version (0x01)
// Byte 1     : codec (0x01 = PCM s16le mono, 0x02 = Opus mono reserved)
// Byte 2     : sampleRateCode (0x01 = 16000, 0x02 = 24000, 0x03 = 48000)
// Byte 3     : flags (0x01 = muted, 0x02 = voice_processed)
// Bytes 4..7 : seq (uint32 BE)
// Bytes 8..15: timestampMs (uint64 BE)
// Bytes 16.. : raw audio payload

const PROTOCOL_VERSION = 0x01;
const HEADER_SIZE = 16;
const MAX_PAYLOAD_BYTES = 16384;

const CODEC_PCM_S16LE_MONO = 0x01;
const CODEC_OPUS_MONO = 0x02;

const SAMPLE_RATE_BY_CODE = {
  0x01: 16000,
  0x02: 24000,
  0x03: 48000,
};

const CODE_BY_SAMPLE_RATE = {
  16000: 0x01,
  24000: 0x02,
  48000: 0x03,
};

function toBuffer(raw) {
  if (Buffer.isBuffer(raw)) return raw;
  if (raw instanceof ArrayBuffer) return Buffer.from(raw);
  if (ArrayBuffer.isView(raw)) return Buffer.from(raw.buffer, raw.byteOffset, raw.byteLength);
  return null;
}

function validateAudioFrame(raw) {
  const buf = toBuffer(raw);
  if (!buf) return { ok: false, reason: 'not_binary' };
  if (buf.length < HEADER_SIZE) return { ok: false, reason: 'too_short' };
  if (buf.length > HEADER_SIZE + MAX_PAYLOAD_BYTES) return { ok: false, reason: 'too_large' };

  const version = buf.readUInt8(0);
  if (version !== PROTOCOL_VERSION) return { ok: false, reason: 'bad_version' };

  const codec = buf.readUInt8(1);
  if (codec !== CODEC_PCM_S16LE_MONO && codec !== CODEC_OPUS_MONO) {
    return { ok: false, reason: 'bad_codec' };
  }

  const rateCode = buf.readUInt8(2);
  const sampleRate = SAMPLE_RATE_BY_CODE[rateCode];
  if (!sampleRate) return { ok: false, reason: 'bad_sample_rate' };

  const flags = buf.readUInt8(3);
  const seq = buf.readUInt32BE(4);
  const timestampMs = buf.readBigUInt64BE(8);
  const payloadLength = buf.length - HEADER_SIZE;

  if (codec === CODEC_PCM_S16LE_MONO && payloadLength % 2 !== 0) {
    return { ok: false, reason: 'unaligned_pcm' };
  }

  return {
    ok: true,
    buffer: buf,
    version,
    codec,
    sampleRate,
    flags,
    seq,
    timestampMs,
    payloadLength,
  };
}

function encodeAudioFrame({
  codec = CODEC_PCM_S16LE_MONO,
  sampleRate = 16000,
  flags = 0,
  seq = 0,
  timestampMs = Date.now(),
  payload,
}) {
  const rateCode = CODE_BY_SAMPLE_RATE[sampleRate];
  if (!rateCode) throw new Error(`Unsupported sampleRate: ${sampleRate}`);
  const payloadBuf = toBuffer(payload);
  if (!payloadBuf) throw new Error('payload must be binary');

  const out = Buffer.allocUnsafe(HEADER_SIZE + payloadBuf.length);
  out.writeUInt8(PROTOCOL_VERSION, 0);
  out.writeUInt8(codec, 1);
  out.writeUInt8(rateCode, 2);
  out.writeUInt8(flags, 3);
  out.writeUInt32BE(seq >>> 0, 4);
  out.writeBigUInt64BE(BigInt(timestampMs), 8);
  payloadBuf.copy(out, HEADER_SIZE);
  return out;
}

module.exports = {
  PROTOCOL_VERSION,
  HEADER_SIZE,
  MAX_PAYLOAD_BYTES,
  CODEC_PCM_S16LE_MONO,
  CODEC_OPUS_MONO,
  SAMPLE_RATE_BY_CODE,
  CODE_BY_SAMPLE_RATE,
  validateAudioFrame,
  encodeAudioFrame,
};
