package com.kovence.virtualmic.ui;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.SweepGradient;
import android.graphics.drawable.Drawable;
import android.os.SystemClock;
import android.util.AttributeSet;
import android.view.View;

import androidx.annotation.Nullable;
import androidx.core.content.ContextCompat;

import com.kovence.virtualmic.R;

/**
 * Native Canvas studio microphone orb matching the dynamic tone-reactive neon Argon reference:
 * - Zero allocations per frame (pre-allocated Paints, Matrices, float[48] spectrum buffer)
 * - 48-bar radial neon waveform reacting smoothly to live AudioCaptureEngine RMS
 * - Spinning 2dp multi-color neon Argon border ring + counter-rotating specular glint
 * - Soft GPU-accelerated outer bloom aura (layered SweepGradient strokes, no software blur!)
 * - Dynamic speed & color interpolation: calm/slow in silence, vibrant/fast on loud speech
 * - Stops scheduling frames completely when inactive, hidden, or detached (zero battery waste)
 */
public class AudioPulseView extends View {
    private static final int BAR_COUNT = 48;

    private final Paint orbitPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint auraBasePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint auraRingPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint barGlowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint barPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint neonRingPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint glintRingPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint idleRingPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint corePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint coreHighlightPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint coreVignettePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint iconGlowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private final Matrix spinMatrix = new Matrix();
    private final Matrix glintMatrix = new Matrix();
    private final TonePalette.BlendedState tone = new TonePalette.BlendedState();

    private final float[] barLevels = new float[BAR_COUNT];
    private final float[] barCos = new float[BAR_COUNT];
    private final float[] barSin = new float[BAR_COUNT];
    private final int[] sweepColors = new int[6];
    private final float[] sweepStops = new float[]{0f, 0.055f, 0.26f, 0.54f, 0.80f, 1f};
    private final int[] auraSweepColors = new int[5];
    private final float[] auraSweepStops = new float[]{0f, 0.29f, 0.61f, 0.86f, 1f};
    private final int[] glintColors = new int[5];
    private final float[] glintStops = new float[]{0f, 0.68f, 0.84f, 0.96f, 1f};

    private Drawable micOnDrawable;
    private Drawable micOffDrawable;
    private float density = 1f;

    private volatile boolean streaming = false;
    private volatile boolean connected = false;
    private volatile float targetRms = 0f;
    private volatile int toneOverride = TonePalette.TONE_AUTO;

    private float smoothedRms = 0f;
    private float activeBlend = 0f; // 0 = inactive, 1 = streaming
    private float pressScale = 1f;
    private float targetPressScale = 1f;
    private float angleDeg = 0f;
    private float wavePhase = 0f;

    private float cx = 0f;
    private float cy = 0f;
    private float viewSize = 0f;
    private float buttonRadius = 0f;
    private float orbitRadius = 0f;
    private float barBaseRadius = 0f;
    private float maxBarLen = 0f;

    private boolean animating = false;
    private boolean windowVisible = true;
    private long lastFrameMs = 0L;
    private long lastShaderBuildMs = -1000L;
    private int lastC1, lastC2, lastC3, lastC4, lastCore1, lastCore2, lastGlow1;

    private SweepGradient ringShader;
    private SweepGradient auraShader;
    private SweepGradient glintShader;
    private RadialGradient activeCoreShader;
    private LinearGradient idleCoreShader;
    private RadialGradient topSpecShader;
    private RadialGradient vignetteShader;
    private RadialGradient iconGlowShader;

    private final RectF iconBounds = new RectF();

    public AudioPulseView(Context context) {
        super(context);
        init(context);
    }

    public AudioPulseView(Context context, @Nullable AttributeSet attrs) {
        super(context, attrs);
        init(context);
    }

    public AudioPulseView(Context context, @Nullable AttributeSet attrs, int defStyleAttr) {
        super(context, attrs, defStyleAttr);
        init(context);
    }

    private void init(Context context) {
        density = context.getResources().getDisplayMetrics().density;

        for (int i = 0; i < BAR_COUNT; i++) {
            double rad = (i * 2.0 * Math.PI) / BAR_COUNT - Math.PI / 2.0;
            barCos[i] = (float) Math.cos(rad);
            barSin[i] = (float) Math.sin(rad);
        }

        orbitPaint.setStyle(Paint.Style.STROKE);
        orbitPaint.setStrokeWidth(Math.max(1f, density));
        orbitPaint.setColor(Color.argb(31, 148, 163, 184));

        auraBasePaint.setStyle(Paint.Style.FILL);
        auraRingPaint.setStyle(Paint.Style.STROKE);

        barGlowPaint.setStyle(Paint.Style.STROKE);
        barGlowPaint.setStrokeCap(Paint.Cap.ROUND);
        barPaint.setStyle(Paint.Style.STROKE);
        barPaint.setStrokeCap(Paint.Cap.ROUND);

        neonRingPaint.setStyle(Paint.Style.STROKE);
        glintRingPaint.setStyle(Paint.Style.STROKE);

        idleRingPaint.setStyle(Paint.Style.STROKE);
        idleRingPaint.setStrokeWidth(1.5f * density);
        idleRingPaint.setColor(Color.parseColor("#FF233046"));

        corePaint.setStyle(Paint.Style.FILL);
        coreHighlightPaint.setStyle(Paint.Style.FILL);
        coreVignettePaint.setStyle(Paint.Style.FILL);
        iconGlowPaint.setStyle(Paint.Style.FILL);

        micOnDrawable = ContextCompat.getDrawable(context, R.drawable.ic_mic_studio);
        if (micOnDrawable != null) {
            micOnDrawable = micOnDrawable.mutate();
        }
        micOffDrawable = ContextCompat.getDrawable(context, R.drawable.ic_mic_off_studio);
        if (micOffDrawable != null) {
            micOffDrawable = micOffDrawable.mutate();
        }
    }

    public void setAudioState(boolean streaming, boolean connected, float rawRms) {
        boolean changed = (this.streaming != streaming) || (this.connected != connected);
        this.streaming = streaming;
        this.connected = connected;
        this.targetRms = streaming ? Math.max(0f, Math.min(1f, rawRms)) : 0f;
        ensureAnimating(changed);
    }

    public void setRms(float rawRms) {
        this.targetRms = streaming ? Math.max(0f, Math.min(1f, rawRms)) : 0f;
        if (streaming) {
            ensureAnimating(false);
        }
    }

    public void setToneOverride(int toneOverride) {
        if (this.toneOverride == toneOverride) return;
        this.toneOverride = toneOverride;
        ensureAnimating(true);
    }

    public void setPressedState(boolean pressed) {
        float next = pressed ? 0.945f : 1f;
        if (Math.abs(targetPressScale - next) < 0.001f) return;
        targetPressScale = next;
        ensureAnimating(true);
    }

    private void ensureAnimating(boolean force) {
        if (!windowVisible) return;
        if (!animating && (force || streaming || activeBlend > 0.008f || smoothedRms > 0.004f || Math.abs(pressScale - targetPressScale) > 0.002f)) {
            animating = true;
            lastFrameMs = SystemClock.uptimeMillis();
            postInvalidateOnAnimation();
        } else if (force) {
            invalidate();
        }
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        viewSize = Math.min(w, h);
        cx = w / 2f;
        cy = h / 2f;

        // Proportions match the 248dp stage / 196dp orbit / 158dp button reference
        float scale = viewSize / (248f * density);
        float px = density * scale;
        buttonRadius = 77f * px;
        orbitRadius = 96f * px;
        barBaseRadius = 86f * px;
        maxBarLen = 30f * px;

        neonRingPaint.setStrokeWidth(2.3f * px);
        glintRingPaint.setStrokeWidth(2.3f * px);
        barPaint.setStrokeWidth(2.4f * px);
        barGlowPaint.setStrokeWidth(6.2f * px);

        idleCoreShader = new LinearGradient(
                cx - buttonRadius * 0.7f, cy - buttonRadius * 0.9f,
                cx + buttonRadius * 0.7f, cy + buttonRadius * 0.9f,
                Color.parseColor("#FF1B2435"),
                Color.parseColor("#FF121926"),
                Shader.TileMode.CLAMP
        );
        topSpecShader = new RadialGradient(
                cx - buttonRadius * 0.36f,
                cy - buttonRadius * 0.52f,
                buttonRadius * 0.98f,
                new int[]{
                        Color.argb(42, 255, 255, 255),
                        Color.argb(0, 255, 255, 255)
                },
                new float[]{0f, 1f},
                Shader.TileMode.CLAMP
        );
        vignetteShader = new RadialGradient(
                cx,
                cy - buttonRadius * 0.14f,
                buttonRadius * 1.12f,
                new int[]{
                        Color.argb(0, 0, 0, 0),
                        Color.argb(0, 0, 0, 0),
                        Color.argb(102, 0, 0, 0)
                },
                new float[]{0f, 0.58f, 1f},
                Shader.TileMode.CLAMP
        );

        rebuildDynamicShaders(true);
    }

    private void rebuildDynamicShaders(boolean force) {
        if (viewSize <= 0f) return;
        long now = SystemClock.uptimeMillis();
        boolean colorsChanged = lastC1 != tone.c1 || lastC2 != tone.c2 || lastC3 != tone.c3
                || lastC4 != tone.c4 || lastCore1 != tone.core1 || lastCore2 != tone.core2
                || lastGlow1 != tone.glow1;
        if (!force && (!colorsChanged || now - lastShaderBuildMs < 48L)) {
            return;
        }
        lastShaderBuildMs = now;
        lastC1 = tone.c1;
        lastC2 = tone.c2;
        lastC3 = tone.c3;
        lastC4 = tone.c4;
        lastCore1 = tone.core1;
        lastCore2 = tone.core2;
        lastGlow1 = tone.glow1;

        sweepColors[0] = tone.c1;
        sweepColors[1] = Color.WHITE;
        sweepColors[2] = tone.c2;
        sweepColors[3] = tone.c3;
        sweepColors[4] = tone.c4;
        sweepColors[5] = tone.c1;
        ringShader = new SweepGradient(cx, cy, sweepColors, sweepStops);

        auraSweepColors[0] = tone.c1;
        auraSweepColors[1] = tone.c2;
        auraSweepColors[2] = tone.c3;
        auraSweepColors[3] = tone.c4;
        auraSweepColors[4] = tone.c1;
        auraShader = new SweepGradient(cx, cy, auraSweepColors, auraSweepStops);

        glintColors[0] = Color.TRANSPARENT;
        glintColors[1] = Color.TRANSPARENT;
        glintColors[2] = TonePalette.withAlpha(tone.c3, 165);
        glintColors[3] = Color.argb(242, 255, 255, 255);
        glintColors[4] = Color.TRANSPARENT;
        glintShader = new SweepGradient(cx, cy, glintColors, glintStops);

        activeCoreShader = new RadialGradient(
                cx,
                cy + buttonRadius * 0.22f,
                buttonRadius * 1.18f,
                tone.core1,
                tone.core2,
                Shader.TileMode.CLAMP
        );

        iconGlowShader = new RadialGradient(
                cx, cy, buttonRadius * 0.56f,
                new int[]{
                        TonePalette.withAlpha(tone.glow1, 130),
                        TonePalette.withAlpha(tone.glow2, 48),
                        Color.TRANSPARENT
                },
                new float[]{0f, 0.55f, 1f},
                Shader.TileMode.CLAMP
        );
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        if (viewSize <= 0f) return;

        long now = SystemClock.uptimeMillis();
        float dt = lastFrameMs == 0L ? 0.016f : Math.min(0.05f, Math.max(0.001f, (now - lastFrameMs) / 1000f));
        lastFrameMs = now;

        // Smooth RMS (fast attack, fluid release)
        float rmsK = targetRms > smoothedRms ? 16f : 5.5f;
        smoothedRms += (targetRms - smoothedRms) * (1f - (float) Math.exp(-rmsK * dt));

        float blendTarget = streaming ? 1f : 0f;
        activeBlend += (blendTarget - activeBlend) * (1f - (float) Math.exp(-7.5f * dt));

        pressScale += (targetPressScale - pressScale) * (1f - (float) Math.exp(-18f * dt));

        // Update tone interpolation & dynamic spin velocity
        TonePalette.Preset targetPreset = TonePalette.resolvePreset(smoothedRms, toneOverride);
        if (streaming) {
            float toneFactor = 1f - (float) Math.exp(-6.2f * dt);
            tone.stepToward(targetPreset, toneFactor);
            float spinSpeed = TonePalette.computeSpinSpeed(targetPreset, smoothedRms, toneOverride);
            angleDeg = (angleDeg + spinSpeed * dt) % 360f;
            float waveSpeed = 2.0f + smoothedRms * 10.5f + (toneOverride == TonePalette.TONE_HIGH ? 5.5f : toneOverride == TonePalette.TONE_NORMAL ? 2.5f : 0f);
            wavePhase = (wavePhase + waveSpeed * dt) % (float) (Math.PI * 200.0);
        }

        rebuildDynamicShaders(false);

        spinMatrix.setRotate(angleDeg, cx, cy);
        glintMatrix.setRotate(-angleDeg * 1.18f + 180f, cx, cy);

        // 1. Subtle orbit guide ring (always visible, crisp low-contrast)
        canvas.drawCircle(cx, cy, orbitRadius, orbitPaint);

        // 2. Soft rotating outer ambient glow aura (only when streaming)
        if (activeBlend > 0.01f && auraShader != null) {
            float breath = 0.5f + 0.5f * (float) Math.sin(wavePhase * 0.45f);
            float energy = Math.min(1f, smoothedRms * 1.35f + (toneOverride == TonePalette.TONE_HIGH ? 0.55f : toneOverride == TonePalette.TONE_NORMAL ? 0.30f : toneOverride == TonePalette.TONE_SOFT ? 0.14f : 0f));
            float auraAlphaFactor = activeBlend * (tone.auraOpacity * (0.78f + 0.22f * breath));
            auraShader.setLocalMatrix(spinMatrix);
            auraRingPaint.setShader(auraShader);

            // 6 concentric feathered stroke halos — pure GPU, matches CSS blur(22px)
            float auraOuterMax = (viewSize * 0.49f) - buttonRadius;
            float baseStroke = Math.max(4f, 6.5f * density);
            for (int i = 0; i < 6; i++) {
                float frac = i / 5f;
                float r = buttonRadius + auraOuterMax * (0.14f + frac * 0.68f * (0.85f + 0.22f * energy));
                float falloff = (1f - frac) * (1f - frac);
                auraRingPaint.setStrokeWidth(baseStroke * (1.1f + frac * 1.45f));
                auraRingPaint.setAlpha((int) (auraAlphaFactor * (58f * falloff + 10f * energy * falloff)));
                canvas.drawCircle(cx, cy, r, auraRingPaint);
            }
        }

        // 3. 48-bar radial tone-reactive neon waveform spectrum
        if (activeBlend > 0.01f) {
            drawRadialBars(canvas, dt);
        }

        // 4. Tactile circular button + neon rotating Argon border ring
        canvas.save();
        canvas.scale(pressScale, pressScale, cx, cy);

        // Button core fill (cross-fades cleanly between dark slate idle & rich tone gradient)
        corePaint.setShader(idleCoreShader);
        corePaint.setAlpha(255);
        canvas.drawCircle(cx, cy, buttonRadius, corePaint);

        if (activeBlend > 0.01f && activeCoreShader != null) {
            corePaint.setShader(activeCoreShader);
            corePaint.setAlpha((int) (255 * activeBlend));
            canvas.drawCircle(cx, cy, buttonRadius, corePaint);
        }

        // Subtle top specular reflection + bottom depth vignette
        if (topSpecShader != null) {
            coreHighlightPaint.setShader(topSpecShader);
            coreHighlightPaint.setAlpha((int) (95 + 160 * activeBlend));
            canvas.drawCircle(cx, cy, buttonRadius, coreHighlightPaint);
        }
        if (vignetteShader != null) {
            coreVignettePaint.setShader(vignetteShader);
            canvas.drawCircle(cx, cy, buttonRadius, coreVignettePaint);
        }

        // Crisp 1.5dp idle hairline border
        idleRingPaint.setAlpha((int) (255 * (1f - activeBlend * 0.9f)));
        canvas.drawCircle(cx, cy, buttonRadius + idleRingPaint.getStrokeWidth() * 0.5f, idleRingPaint);

        // Crisp 2.3dp rotating neon Argon border ring + reverse specular glint
        if (activeBlend > 0.01f && ringShader != null && glintShader != null) {
            ringShader.setLocalMatrix(spinMatrix);
            neonRingPaint.setShader(ringShader);
            neonRingPaint.setAlpha((int) (255 * activeBlend));
            canvas.drawCircle(cx, cy, buttonRadius + neonRingPaint.getStrokeWidth() * 0.45f, neonRingPaint);

            glintShader.setLocalMatrix(glintMatrix);
            glintRingPaint.setShader(glintShader);
            glintRingPaint.setAlpha((int) (185 * activeBlend));
            canvas.drawCircle(cx, cy, buttonRadius + glintRingPaint.getStrokeWidth() * 0.45f, glintRingPaint);
        }

        // 5. Glowing center microphone icon
        if (activeBlend > 0.05f && iconGlowShader != null) {
            iconGlowPaint.setShader(iconGlowShader);
            iconGlowPaint.setAlpha((int) (activeBlend * (160 + 95 * smoothedRms)));
            canvas.drawCircle(cx, cy, buttonRadius * 0.56f, iconGlowPaint);
        }

        float iconHalf = buttonRadius * 0.34f;
        int left = Math.round(cx - iconHalf);
        int top = Math.round(cy - iconHalf);
        int right = Math.round(cx + iconHalf);
        int bottom = Math.round(cy + iconHalf);

        if (streaming && micOnDrawable != null) {
            micOnDrawable.setBounds(left, top, right, bottom);
            micOnDrawable.setTint(Color.parseColor("#FFF8FAFC"));
            micOnDrawable.setAlpha((int) Math.max(90, activeBlend * 255));
            micOnDrawable.draw(canvas);
        } else if (micOffDrawable != null) {
            micOffDrawable.setBounds(left, top, right, bottom);
            micOffDrawable.setTint(Color.parseColor("#FF7B8CA6"));
            micOffDrawable.setAlpha(255);
            micOffDrawable.draw(canvas);
        }

        canvas.restore();

        // Keep scheduling ONLY while live or settling out — zero battery waste when idle!
        boolean settling = activeBlend > 0.008f || smoothedRms > 0.004f
                || Math.abs(pressScale - targetPressScale) > 0.002f;
        if (windowVisible && (streaming || settling)) {
            postInvalidateOnAnimation();
        } else {
            animating = false;
            lastFrameMs = 0L;
        }
    }

    private void drawRadialBars(Canvas canvas, float dt) {
        // Real RMS sets the baseline energy; tone tier colors & harmonics shape the ring
        float baseIdle = 0.08f;
        float liveAmp = Math.min(1f, smoothedRms * 1.65f);
        if (toneOverride == TonePalette.TONE_HIGH) {
            liveAmp = Math.max(liveAmp, 0.58f);
        } else if (toneOverride == TonePalette.TONE_NORMAL) {
            liveAmp = Math.max(liveAmp, 0.36f);
        } else if (toneOverride == TonePalette.TONE_SOFT) {
            liveAmp = Math.max(liveAmp, 0.19f);
        }

        float decayK = 1f - (float) Math.exp(-14f * dt);
        float riseK = 1f - (float) Math.exp(-28f * dt);

        float phaseShift = (angleDeg / 360f);
        for (int i = 0; i < BAR_COUNT; i++) {
            float theta = (float) i / BAR_COUNT;
            float angle = theta * (float) (Math.PI * 2.0);

            // Multi-harmonic organic speech shimmer modulated by real RMS
            float w1 = 0.5f + 0.5f * (float) Math.sin(angle * 3f + wavePhase);
            float w2 = 0.5f + 0.5f * (float) Math.sin(angle * 5f - wavePhase * 1.45f);
            float w3 = 0.5f + 0.5f * (float) Math.cos(angle * 9f + wavePhase * 0.85f);
            float ripple = 0.32f + 0.34f * w1 + 0.22f * w2 + 0.12f * w3;

            float targetLen = baseIdle + liveAmp * ripple * 0.92f;
            float prev = barLevels[i];
            float k = targetLen > prev ? riseK : decayK;
            float cur = prev + (targetLen - prev) * k;
            barLevels[i] = cur;

            float len = Math.max(3f * density, cur * maxBarLen) * activeBlend;
            float cos = barCos[i];
            float sin = barSin[i];

            float x1 = cx + cos * barBaseRadius;
            float y1 = cy + sin * barBaseRadius;
            float x2 = cx + cos * (barBaseRadius + len);
            float y2 = cy + sin * (barBaseRadius + len);

            int barColor = samplePaletteColor((theta - phaseShift + 2f) % 1f);
            int glowAlpha = (int) (activeBlend * (46f + 74f * cur));
            int mainAlpha = (int) (activeBlend * (135f + 120f * Math.min(1f, cur * 1.15f)));

            barGlowPaint.setColor(TonePalette.withAlpha(barColor, glowAlpha));
            canvas.drawLine(x1, y1, x2, y2, barGlowPaint);

            barPaint.setColor(TonePalette.withAlpha(barColor, mainAlpha));
            canvas.drawLine(x1, y1, x2, y2, barPaint);
        }
    }

    private int samplePaletteColor(float t) {
        float u = Math.max(0f, Math.min(1f, t)) * 4f;
        if (u < 1f) return TonePalette.lerpColor(tone.c1, tone.c2, u);
        if (u < 2f) return TonePalette.lerpColor(tone.c2, tone.c3, u - 1f);
        if (u < 3f) return TonePalette.lerpColor(tone.c3, tone.c4, u - 2f);
        return TonePalette.lerpColor(tone.c4, tone.c1, u - 3f);
    }

    @Override
    protected void onWindowVisibilityChanged(int visibility) {
        super.onWindowVisibilityChanged(visibility);
        windowVisible = (visibility == VISIBLE);
        if (!windowVisible) {
            animating = false;
            lastFrameMs = 0L;
        } else if (streaming) {
            ensureAnimating(true);
        }
    }

    @Override
    protected void onDetachedFromWindow() {
        animating = false;
        lastFrameMs = 0L;
        super.onDetachedFromWindow();
    }
}
