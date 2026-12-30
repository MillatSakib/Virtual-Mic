package com.kovence.virtualmic.audio;

/**
 * Shared binary frame format (matches Server/src/socket/protocol.js and Python protocol.py byte-for-byte).
 *
 * Byte 0      : version (0x01)
 * Byte 1      : codec (0x01 = PCM s16le mono, 0x02 = Opus mono reserved)
 * Byte 2      : sampleRateCode (0x01 = 16000, 0x02 = 24000, 0x03 = 48000)
 * Byte 3      : flags (0x01 = muted, 0x02 = voice_processed)
 * Bytes 4..7  : seq (uint32 BE)
 * Bytes 8..15 : timestampMs (uint64 BE)
 * Bytes 16..  : raw audio payload
 */
public final class AudioFrameProtocol {
    public static final byte PROTOCOL_VERSION = 0x01;
    public static final int HEADER_SIZE = 16;

    public static final byte CODEC_PCM_S16LE_MONO = 0x01;
    public static final byte CODEC_OPUS_MONO = 0x02;

    public static final byte RATE_CODE_16K = 0x01;
    public static final byte RATE_CODE_24K = 0x02;
    public static final byte RATE_CODE_48K = 0x03;

    public static final byte FLAG_MUTED = 0x01;
    public static final byte FLAG_VOICE_PROCESSED = 0x02;

    private AudioFrameProtocol() {
    }

    public static byte sampleRateToCode(int sampleRate) {
        switch (sampleRate) {
            case 16000:
                return RATE_CODE_16K;
            case 24000:
                return RATE_CODE_24K;
            case 48000:
                return RATE_CODE_48K;
            default:
                throw new IllegalArgumentException("Unsupported sampleRate: " + sampleRate);
        }
    }

    public static void writeHeader(
            byte[] out,
            byte codec,
            int sampleRate,
            byte flags,
            int seq,
            long timestampMs
    ) {
        out[0] = PROTOCOL_VERSION;
        out[1] = codec;
        out[2] = sampleRateToCode(sampleRate);
        out[3] = flags;

        // uint32 BE seq
        out[4] = (byte) ((seq >>> 24) & 0xFF);
        out[5] = (byte) ((seq >>> 16) & 0xFF);
        out[6] = (byte) ((seq >>> 8) & 0xFF);
        out[7] = (byte) (seq & 0xFF);

        // uint64 BE timestampMs
        out[8] = (byte) ((timestampMs >>> 56) & 0xFF);
        out[9] = (byte) ((timestampMs >>> 48) & 0xFF);
        out[10] = (byte) ((timestampMs >>> 40) & 0xFF);
        out[11] = (byte) ((timestampMs >>> 32) & 0xFF);
        out[12] = (byte) ((timestampMs >>> 24) & 0xFF);
        out[13] = (byte) ((timestampMs >>> 16) & 0xFF);
        out[14] = (byte) ((timestampMs >>> 8) & 0xFF);
        out[15] = (byte) (timestampMs & 0xFF);
    }

    public static int readSeqBE(byte[] frame) {
        return ((frame[4] & 0xFF) << 24)
                | ((frame[5] & 0xFF) << 16)
                | ((frame[6] & 0xFF) << 8)
                | (frame[7] & 0xFF);
    }

    public static long readTimestampBE(byte[] frame) {
        return ((long) (frame[8] & 0xFF) << 56)
                | ((long) (frame[9] & 0xFF) << 48)
                | ((long) (frame[10] & 0xFF) << 40)
                | ((long) (frame[11] & 0xFF) << 32)
                | ((long) (frame[12] & 0xFF) << 24)
                | ((long) (frame[13] & 0xFF) << 16)
                | ((long) (frame[14] & 0xFF) << 8)
                | (long) (frame[15] & 0xFF);
    }
}
