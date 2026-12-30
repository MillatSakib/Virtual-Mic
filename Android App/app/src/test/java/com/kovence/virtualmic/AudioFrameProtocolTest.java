package com.kovence.virtualmic;

import com.kovence.virtualmic.audio.AudioFrameProtocol;

import org.junit.Test;

import static org.junit.Assert.assertEquals;

public class AudioFrameProtocolTest {
    @Test
    public void writeHeader_bigEndianFieldsMatchSharedSpec() {
        byte[] frame = new byte[AudioFrameProtocol.HEADER_SIZE + 640];
        long ts = 1735580000123L;
        int seq = 0x01020304;

        AudioFrameProtocol.writeHeader(
                frame,
                AudioFrameProtocol.CODEC_PCM_S16LE_MONO,
                16000,
                AudioFrameProtocol.FLAG_VOICE_PROCESSED,
                seq,
                ts
        );

        assertEquals(0x01, frame[0]);
        assertEquals(0x01, frame[1]);
        assertEquals(0x01, frame[2]);
        assertEquals(0x02, frame[3]);
        assertEquals(seq, AudioFrameProtocol.readSeqBE(frame));
        assertEquals(ts, AudioFrameProtocol.readTimestampBE(frame));
    }
}
