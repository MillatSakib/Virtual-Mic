package com.kovence.virtualmic.ui;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.os.SystemClock;
import android.util.AttributeSet;
import android.view.View;

import androidx.annotation.Nullable;

/**
 * Silky 60-120fps Canvas audio visualizer using exponential attack/release smoothing
 * and zero per-frame allocations.
 */
public class AudioPulseView extends View {
    private final Paint glowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint ringPaint1 = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint ringPaint2 = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint ringPaint3 = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint baseRingPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private volatile float targetLevel = 0f;
    private float smoothedLevel = 0f;
    private float slowLevel = 0f;
    private float activeBlend = 0f; // 0 = idle, 1 = streaming
    private boolean streaming = false;
    private boolean connected = false;
    private float cx = 0f;
    private float cy = 0f;
    private float baseRadius = 0f;
    private float maxRadius = 0f;
    private boolean animating = false;
    private long lastFrameMs = 0L;

    private RadialGradient emeraldGlow;
    private RadialGradient amberGlow;

    public AudioPulseView(Context context) {
        super(context);
        init();
    }

    public AudioPulseView(Context context, @Nullable AttributeSet attrs) {
        super(context, attrs);
        init();
    }

    public AudioPulseView(Context context, @Nullable AttributeSet attrs, int defStyleAttr) {
        super(context, attrs, defStyleAttr);
        init();
    }

    private void init() {
        ringPaint1.setStyle(Paint.Style.STROKE);
        ringPaint2.setStyle(Paint.Style.STROKE);
        ringPaint3.setStyle(Paint.Style.STROKE);
        baseRingPaint.setStyle(Paint.Style.STROKE);
        baseRingPaint.setColor(Color.parseColor("#24334F"));
        baseRingPaint.setStrokeWidth(2.5f);
    }

    public void setAudioState(boolean streaming, boolean connected, float rawLevel) {
        boolean changed = (this.streaming != streaming) || (this.connected != connected);
        this.streaming = streaming;
        this.connected = connected;
        this.targetLevel = streaming ? Math.max(0f, Math.min(1f, rawLevel)) : 0f;

        if ((streaming || activeBlend > 0.01f || smoothedLevel > 0.005f || changed) && !animating) {
            animating = true;
            lastFrameMs = SystemClock.uptimeMillis();
            postInvalidateOnAnimation();
        }
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        cx = w / 2f;
        cy = h / 2f;
        maxRadius = Math.min(w, h) * 0.48f;
        baseRadius = Math.min(w, h) * 0.275f;

        emeraldGlow = new RadialGradient(
                cx, cy, maxRadius,
                new int[]{
                        Color.argb(95, 16, 185, 129),
                        Color.argb(40, 56, 189, 248),
                        Color.argb(0, 16, 185, 129)
                },
                new float[]{0.35f, 0.72f, 1f},
                Shader.TileMode.CLAMP
        );
        amberGlow = new RadialGradient(
                cx, cy, maxRadius,
                new int[]{
                        Color.argb(85, 245, 158, 11),
                        Color.argb(28, 245, 158, 11),
                        Color.argb(0, 245, 158, 11)
                },
                new float[]{0.35f, 0.72f, 1f},
                Shader.TileMode.CLAMP
        );
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        if (maxRadius <= 0f) return;

        long now = SystemClock.uptimeMillis();
        float dt = Math.min(0.05f, Math.max(0.001f, (now - lastFrameMs) / 1000f));
        lastFrameMs = now;

        // Frame-rate independent exponential smoothing (crisp attack, silky liquid decay)
        float kFast = targetLevel > smoothedLevel ? 14f : 5.2f;
        smoothedLevel += (targetLevel - smoothedLevel) * (1f - (float) Math.exp(-kFast * dt));

        float kSlow = targetLevel > slowLevel ? 6.5f : 2.6f;
        slowLevel += (smoothedLevel - slowLevel) * (1f - (float) Math.exp(-kSlow * dt));

        float targetBlend = streaming ? 1f : 0f;
        activeBlend += (targetBlend - activeBlend) * (1f - (float) Math.exp(-7f * dt));

        // Subtle calm idle ring when mic is off
        canvas.drawCircle(cx, cy, baseRadius * 1.12f, baseRingPaint);

        if (activeBlend > 0.01f) {
            float breath = 0.5f + 0.5f * (float) Math.sin(now * 0.0032);
            float spread = maxRadius - baseRadius;

            int rCol = connected ? 16 : 245;
            int gCol = connected ? 185 : 158;
            int bCol = connected ? 129 : 11;

            // Soft radial halo behind mic button
            glowPaint.setShader(connected ? emeraldGlow : amberGlow);
            glowPaint.setAlpha((int) (activeBlend * (110 + 145 * smoothedLevel)));
            float glowRadius = baseRadius + spread * (0.28f + 0.22f * breath + 0.48f * slowLevel);
            canvas.save();
            float scale = glowRadius / maxRadius;
            canvas.scale(scale, scale, cx, cy);
            canvas.drawCircle(cx, cy, maxRadius, glowPaint);
            canvas.restore();

            // Inner energetic wave ring
            float r1 = baseRadius + spread * (0.14f + 0.10f * breath + 0.44f * smoothedLevel);
            ringPaint1.setStrokeWidth(4.5f + 3.5f * smoothedLevel);
            ringPaint1.setColor(Color.argb((int) (activeBlend * (110 + 120 * smoothedLevel)), rCol, gCol, bCol));
            canvas.drawCircle(cx, cy, r1, ringPaint1);

            // Middle trailing silk wave ring
            float r2 = baseRadius + spread * (0.28f + 0.14f * breath + 0.56f * slowLevel);
            ringPaint2.setStrokeWidth(3.0f);
            ringPaint2.setColor(Color.argb((int) (activeBlend * (62 + 85 * slowLevel)), connected ? 56 : 251, connected ? 189 : 191, connected ? 248 : 36));
            canvas.drawCircle(cx, cy, r2, ringPaint2);

            // Outer gossamer echo wave ring
            float r3 = baseRadius + spread * (0.46f + 0.18f * breath + 0.36f * slowLevel);
            ringPaint3.setStrokeWidth(2.0f);
            ringPaint3.setColor(Color.argb((int) (activeBlend * (24 + 52 * slowLevel)), rCol, gCol, bCol));
            canvas.drawCircle(cx, cy, r3, ringPaint3);
        }

        if (streaming || activeBlend > 0.01f || smoothedLevel > 0.005f || slowLevel > 0.005f) {
            postInvalidateOnAnimation();
        } else {
            animating = false;
        }
    }

    @Override
    protected void onDetachedFromWindow() {
        animating = false;
        super.onDetachedFromWindow();
    }
}
