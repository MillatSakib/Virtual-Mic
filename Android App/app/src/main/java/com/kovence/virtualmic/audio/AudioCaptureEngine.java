package com.kovence.virtualmic.audio;

import android.annotation.SuppressLint;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.media.audiofx.AcousticEchoCanceler;
import android.media.audiofx.AutomaticGainControl;
import android.media.audiofx.NoiseSuppressor;
import android.os.Process;
import android.util.Log;

import java.util.Arrays;

/**
 * Low-latency AudioRecord capture loop running at URGENT_AUDIO thread priority.
 * Emits immutable frame snapshots so Socket.IO's async writer can never race against
 * the next AudioRecord.read() during network stalls.
 */
public final class AudioCaptureEngine {
    private static final String TAG = "AudioCaptureEngine";
    private static final int FRAME_MS = 20;

    public interface Listener {
        void onAudioFrame(byte[] frame, float rmsLevel);
        void onError(String message);
    }

    private final int sampleRate;
    private final boolean voiceProcessed;
    private final Listener listener;

    private volatile boolean running = false;
    private volatile boolean muted = false;
    private Thread thread;
    private AudioRecord audioRecord;
    private NoiseSuppressor noiseSuppressor;
    private AcousticEchoCanceler echoCanceler;
    private AutomaticGainControl gainControl;

    public AudioCaptureEngine(int sampleRate, boolean voiceProcessed, Listener listener) {
        this.sampleRate = (sampleRate == 48000 || sampleRate == 24000) ? sampleRate : 16000;
        this.voiceProcessed = voiceProcessed;
        this.listener = listener;
    }

    public void setMuted(boolean muted) {
        this.muted = muted;
    }

    public boolean isRunning() {
        return running;
    }

    public synchronized void start() {
        if (running) return;
        running = true;
        thread = new Thread(this::captureLoop, "vmic-audio-capture");
        thread.setPriority(Thread.MAX_PRIORITY);
        thread.start();
    }

    public synchronized void stop() {
        running = false;
        if (audioRecord != null) {
            try {
                audioRecord.stop();
            } catch (Exception ignored) {
            }
        }
        if (thread != null) {
            try {
                thread.join(1000);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
            thread = null;
        }
        releaseRecorder();
    }

    @SuppressLint("MissingPermission")
    private void captureLoop() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO);

        final int frameSamples = (sampleRate * FRAME_MS) / 1000;
        final int frameBytes = frameSamples * 2; // s16le mono
        final int minBuf = AudioRecord.getMinBufferSize(
                sampleRate,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT
        );
        if (minBuf <= 0) {
            listener.onError("AudioRecord unsupported for " + sampleRate + " Hz");
            running = false;
            return;
        }

        final int bufferSize = Math.max(minBuf, frameBytes * 4);
        final int source = voiceProcessed
                ? MediaRecorder.AudioSource.VOICE_COMMUNICATION
                : MediaRecorder.AudioSource.MIC;

        try {
            audioRecord = new AudioRecord(
                    source,
                    sampleRate,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufferSize
            );
            if (audioRecord.getState() != AudioRecord.STATE_INITIALIZED) {
                releaseRecorder();
                // Fallback to standard MIC source if VOICE_COMMUNICATION fails on some devices
                audioRecord = new AudioRecord(
                        MediaRecorder.AudioSource.MIC,
                        sampleRate,
                        AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT,
                        bufferSize
                );
            }
            if (audioRecord.getState() != AudioRecord.STATE_INITIALIZED) {
                listener.onError("Failed to initialize microphone AudioRecord.");
                running = false;
                releaseRecorder();
                return;
            }

            if (voiceProcessed) {
                attachEffects(audioRecord.getAudioSessionId());
            }

            audioRecord.startRecording();
        } catch (Exception e) {
            Log.e(TAG, "AudioRecord start failed", e);
            listener.onError("Microphone error: " + e.getMessage());
            running = false;
            releaseRecorder();
            return;
        }

        final byte[] frame = new byte[AudioFrameProtocol.HEADER_SIZE + frameBytes];
        final byte[] silencePayload = new byte[frameBytes];
        int seq = 0;
        float smoothedRms = 0f;

        while (running) {
            int readTotal = 0;
            while (running && readTotal < frameBytes) {
                int r = audioRecord.read(
                        frame,
                        AudioFrameProtocol.HEADER_SIZE + readTotal,
                        frameBytes - readTotal
                );
                if (r > 0) {
                    readTotal += r;
                } else if (r == 0) {
                    continue;
                } else if (r == AudioRecord.ERROR_INVALID_OPERATION
                        || r == AudioRecord.ERROR_BAD_VALUE
                        || r == AudioRecord.ERROR_DEAD_OBJECT) {
                    Log.w(TAG, "AudioRecord read error: " + r);
                    listener.onError("Microphone interrupted (code " + r + ")");
                    running = false;
                    break;
                } else {
                    break;
                }
            }

            if (!running || readTotal < frameBytes) {
                continue;
            }

            byte flags = 0;
            if (voiceProcessed) flags |= AudioFrameProtocol.FLAG_VOICE_PROCESSED;
            float rms = 0f;
            if (muted) {
                flags |= AudioFrameProtocol.FLAG_MUTED;
                System.arraycopy(silencePayload, 0, frame, AudioFrameProtocol.HEADER_SIZE, frameBytes);
            } else {
                rms = computeRms(frame, AudioFrameProtocol.HEADER_SIZE, frameBytes);
            }

            smoothedRms = smoothedRms * 0.5f + rms * 0.5f;
            AudioFrameProtocol.writeHeader(
                    frame,
                    AudioFrameProtocol.CODEC_PCM_S16LE_MONO,
                    sampleRate,
                    flags,
                    seq++,
                    System.currentTimeMillis()
            );

            // Pass an immutable snapshot so Socket.IO's async writer can never race with
            // the next AudioRecord.read() during network stalls (>160 ms).
            listener.onAudioFrame(Arrays.copyOf(frame, frame.length), smoothedRms);
        }

        Arrays.fill(silencePayload, (byte) 0);
        releaseRecorder();
    }

    private void attachEffects(int sessionId) {
        try {
            if (NoiseSuppressor.isAvailable()) {
                noiseSuppressor = NoiseSuppressor.create(sessionId);
                if (noiseSuppressor != null) noiseSuppressor.setEnabled(true);
            }
            if (AcousticEchoCanceler.isAvailable()) {
                echoCanceler = AcousticEchoCanceler.create(sessionId);
                if (echoCanceler != null) echoCanceler.setEnabled(true);
            }
            if (AutomaticGainControl.isAvailable()) {
                gainControl = AutomaticGainControl.create(sessionId);
                if (gainControl != null) gainControl.setEnabled(true);
            }
        } catch (Exception e) {
            Log.w(TAG, "Optional audio effect setup skipped: " + e.getMessage());
        }
    }

    private void releaseRecorder() {
        if (noiseSuppressor != null) {
            try { noiseSuppressor.release(); } catch (Exception ignored) {}
            noiseSuppressor = null;
        }
        if (echoCanceler != null) {
            try { echoCanceler.release(); } catch (Exception ignored) {}
            echoCanceler = null;
        }
        if (gainControl != null) {
            try { gainControl.release(); } catch (Exception ignored) {}
            gainControl = null;
        }
        if (audioRecord != null) {
            try {
                if (audioRecord.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) {
                    audioRecord.stop();
                }
            } catch (Exception ignored) {}
            try {
                audioRecord.release();
            } catch (Exception ignored) {}
            audioRecord = null;
        }
    }

    private static float computeRms(byte[] buf, int offset, int length) {
        int samples = length / 2;
        if (samples == 0) return 0f;
        double sumSq = 0.0;
        for (int i = 0; i < samples; i++) {
            int lo = buf[offset + i * 2] & 0xFF;
            int hi = buf[offset + i * 2 + 1];
            short s = (short) ((hi << 8) | lo);
            double norm = s / 32768.0;
            sumSq += norm * norm;
        }
        double rms = Math.sqrt(sumSq / samples);
        return (float) Math.min(1.0, rms * 2.8);
    }
}
