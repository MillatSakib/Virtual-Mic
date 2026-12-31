package com.kovence.virtualmic.ui;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.SweepGradient;
import android.os.SystemClock;
import android.util.AttributeSet;
import android.widget.FrameLayout;

import androidx.annotation.Nullable;

/**
 * Rounded card container matching the desktop ArgonGlowCard & mobile reference .device-live-wrap:
 * - Slim 1.6dp spinning multi-color neon border matched to live voice tone & speed
 * - Soft layered GPU-accelerated outer bloom aura radiating subtly beyond the card border
 * - Zero software blur overhead, zero per-frame allocations
 * - Stops scheduling frames immediately when inactive, hidden, or detached
 */
public class NeonArgonCardView extends FrameLayout {
    private final Paint fillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint idleBorderPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint auraStrokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint neonBorderPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private final RectF innerRect = new RectF();
    private final RectF haloRect = new RectF();
    private final Matrix spinMatrix = new Matrix();
    private final TonePalette.BlendedState tone = new TonePalette.BlendedState();

    private final int[] sweepColors = new int[5];
    private final float[] sweepStops = new float[]{0f, 0.28f, 0.56f, 0.82f, 1f};

    private SweepGradient borderShader;
    private float density = 1f;
    private float cornerRadius = 14f;

    private boolean neonActive = false;
    private float targetRms = 0f;
    private float smoothedRms = 0f;
    private int toneOverride = TonePalette.TONE_AUTO;
    private float angleDeg = 0f;
    private boolean animating = false;
    private boolean windowVisible = true;
    private long lastFrameMs = 0L;
    private long lastShaderBuildMs = -1000L;
    private int lastC1, lastC2, lastC3, lastC4;

    public NeonArgonCardView(Context context) {
        super(context);
        init(context);
    }

    public NeonArgonCardView(Context context, @Nullable AttributeSet attrs) {
        super(context, attrs);
        init(context);
    }

    public NeonArgonCardView(Context context, @Nullable AttributeSet attrs, int defStyleAttr) {
        super(context, attrs, defStyleAttr);
        init(context);
    }

    private void init(Context context) {
        density = context.getResources().getDisplayMetrics().density;
        cornerRadius = 13.5f * density;
        setWillNotDraw(false);
        setClipChildren(false);
        setClipToPadding(false);

        fillPaint.setStyle(Paint.Style.FILL);
        fillPaint.setColor(Color.parseColor("#FF141D2B"));

        idleBorderPaint.setStyle(Paint.Style.STROKE);
        idleBorderPaint.setStrokeWidth(Math.max(1f, density));
        idleBorderPaint.setColor(Color.parseColor("#FF222E42"));

        auraStrokePaint.setStyle(Paint.Style.STROKE);
        neonBorderPaint.setStyle(Paint.Style.STROKE);
        neonBorderPaint.setStrokeWidth(1.65f * density);
    }

    public void setNeonState(boolean active, float rawRms, int toneOverride) {
        boolean changed = (this.neonActive != active) || (this.toneOverride != toneOverride);
        this.neonActive = active;
        this.targetRms = active ? Math.max(0f, Math.min(1f, rawRms)) : 0f;
        this.toneOverride = toneOverride;

        fillPaint.setColor(Color.parseColor(active ? "#FF141D2B" : "#FF161F2E"));

        if (active && windowVisible && !animating) {
            animating = true;
            lastFrameMs = SystemClock.uptimeMillis();
            postInvalidateOnAnimation();
        } else if (!active && changed) {
            animating = false;
            lastFrameMs = 0L;
            invalidate();
        } else if (changed) {
            invalidate();
        }
    }

    public void updateLiveRms(float rawRms) {
        this.targetRms = neonActive ? Math.max(0f, Math.min(1f, rawRms)) : 0f;
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        float half = neonBorderPaint.getStrokeWidth() * 0.5f;
        innerRect.set(half, half, w - half, h - half);
        rebuildShader(true);
    }

    private void rebuildShader(boolean force) {
        int w = getWidth();
        int h = getHeight();
        if (w <= 0 || h <= 0) return;

        long now = SystemClock.uptimeMillis();
        boolean changed = lastC1 != tone.c1 || lastC2 != tone.c2 || lastC3 != tone.c3 || lastC4 != tone.c4;
        if (!force && (!changed || now - lastShaderBuildMs < 55L)) {
            return;
        }
        lastShaderBuildMs = now;
        lastC1 = tone.c1;
        lastC2 = tone.c2;
        lastC3 = tone.c3;
        lastC4 = tone.c4;

        sweepColors[0] = tone.c1;
        sweepColors[1] = tone.c2;
        sweepColors[2] = tone.c3;
        sweepColors[3] = tone.c4;
        sweepColors[4] = tone.c1;
        borderShader = new SweepGradient(w / 2f, h / 2f, sweepColors, sweepStops);
    }

    @Override
    protected void onDraw(Canvas canvas) {
        int w = getWidth();
        int h = getHeight();
        if (w <= 0 || h <= 0) return;

        float cx = w / 2f;
        float cy = h / 2f;

        if (neonActive) {
            long now = SystemClock.uptimeMillis();
            float dt = lastFrameMs == 0L ? 0.016f : Math.min(0.05f, Math.max(0.001f, (now - lastFrameMs) / 1000f));
            lastFrameMs = now;

            float rmsK = targetRms > smoothedRms ? 15f : 5.5f;
            smoothedRms += (targetRms - smoothedRms) * (1f - (float) Math.exp(-rmsK * dt));

            TonePalette.Preset target = TonePalette.resolvePreset(smoothedRms, toneOverride);
            tone.stepToward(target, 1f - (float) Math.exp(-6.2f * dt));
            angleDeg = (angleDeg + TonePalette.computeSpinSpeed(target, smoothedRms, toneOverride) * dt) % 360f;

            rebuildShader(false);
            if (borderShader != null) {
                spinMatrix.setRotate(angleDeg, cx, cy);
                borderShader.setLocalMatrix(spinMatrix);
                auraStrokePaint.setShader(borderShader);
                neonBorderPaint.setShader(borderShader);

                // Soft rotating outer glow bloom (spills gently outside innerRect via clipChildren=false)
                float pulse = 0.5f + 0.5f * (float) Math.sin(now * 0.0028);
                float baseAlpha = tone.auraOpacity * (0.72f + 0.28f * pulse);
                for (int i = 0; i < 6; i++) {
                    float frac = i / 5f;
                    float expand = (1.5f + frac * 7.8f) * density;
                    float falloff = (1f - frac) * (1f - frac);
                    haloRect.set(
                            innerRect.left - expand * 0.55f,
                            innerRect.top - expand * 0.55f,
                            innerRect.right + expand * 0.55f,
                            innerRect.bottom + expand * 0.55f
                    );
                    auraStrokePaint.setStrokeWidth((2.5f + frac * 5.2f) * density);
                    auraStrokePaint.setAlpha((int) (baseAlpha * 68f * falloff));
                    canvas.drawRoundRect(
                            haloRect,
                            cornerRadius + expand * 0.45f,
                            cornerRadius + expand * 0.45f,
                            auraStrokePaint
                    );
                }
            }
        }

        // Solid dark inner fill
        canvas.drawRoundRect(innerRect, cornerRadius, cornerRadius, fillPaint);

        if (neonActive && borderShader != null) {
            neonBorderPaint.setAlpha(255);
            canvas.drawRoundRect(innerRect, cornerRadius, cornerRadius, neonBorderPaint);
        } else {
            canvas.drawRoundRect(innerRect, cornerRadius, cornerRadius, idleBorderPaint);
        }

        if (neonActive && windowVisible) {
            postInvalidateOnAnimation();
        } else {
            animating = false;
            lastFrameMs = 0L;
        }
    }

    @Override
    protected void onWindowVisibilityChanged(int visibility) {
        super.onWindowVisibilityChanged(visibility);
        windowVisible = (visibility == VISIBLE);
        if (!windowVisible) {
            animating = false;
            lastFrameMs = 0L;
        } else if (neonActive) {
            animating = true;
            lastFrameMs = SystemClock.uptimeMillis();
            postInvalidateOnAnimation();
        }
    }

    @Override
    protected void onDetachedFromWindow() {
        animating = false;
        lastFrameMs = 0L;
        super.onDetachedFromWindow();
    }
}
