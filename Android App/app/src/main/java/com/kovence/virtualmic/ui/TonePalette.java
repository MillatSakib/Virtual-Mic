package com.kovence.virtualmic.ui;

import android.graphics.Color;

/**
 * Shared dynamic voice-reactive neon Argon color palettes and smooth interpolator.
 * Colors and angular rotation velocities match the studio design reference:
 * - Quiet / Silent: calm emerald/cyan, slow spin (~6.2s/rev)
 * - Soft / Warm: teal/green/sky, gentle spin (~4.1s/rev)
 * - Normal Speech: cyan/sky/indigo/violet, brisk spin (~2.7s/rev)
 * - High / Expressive: plasma pink/violet/orange/cyan, rapid spin (~1.55s/rev)
 */
public final class TonePalette {
    public static final int TONE_AUTO = -1;
    public static final int TONE_QUIET = 0;
    public static final int TONE_SOFT = 1;
    public static final int TONE_NORMAL = 2;
    public static final int TONE_HIGH = 3;

    public static final class Preset {
        public final int c1;
        public final int c2;
        public final int c3;
        public final int c4;
        public final int glow1;
        public final int glow2;
        public final int core1;
        public final int core2;
        public final int accent;
        public final float spinDegPerSec;
        public final float auraOpacity;
        public final float auraScale;

        Preset(
                String c1, String c2, String c3, String c4,
                int glow1, int glow2,
                String core1, String core2,
                String accent,
                float spinPeriodSec,
                float auraOpacity,
                float auraScale
        ) {
            this.c1 = Color.parseColor(c1);
            this.c2 = Color.parseColor(c2);
            this.c3 = Color.parseColor(c3);
            this.c4 = Color.parseColor(c4);
            this.glow1 = glow1;
            this.glow2 = glow2;
            this.core1 = Color.parseColor(core1);
            this.core2 = Color.parseColor(core2);
            this.accent = Color.parseColor(accent);
            this.spinDegPerSec = 360f / spinPeriodSec;
            this.auraOpacity = auraOpacity;
            this.auraScale = auraScale;
        }
    }

    public static final Preset[] PRESETS = new Preset[]{
            // Quiet / Silent — slow & calm emerald/cyan
            new Preset(
                    "#10B981", "#0EA5E9", "#22D3EE", "#10B981",
                    Color.argb(87, 16, 185, 129),
                    Color.argb(61, 34, 211, 238),
                    "#133B3B", "#0D262C",
                    "#10B981",
                    6.2f, 0.38f, 0.94f
            ),
            // Soft / Warm — teal/green/sky
            new Preset(
                    "#00F5D4", "#22C55E", "#38BDF8", "#00E5FF",
                    Color.argb(128, 0, 245, 212),
                    Color.argb(97, 34, 197, 94),
                    "#165249", "#0F3838",
                    "#00F5D4",
                    4.1f, 0.56f, 1.00f
            ),
            // Normal Speech — cyan/sky/indigo/violet
            new Preset(
                    "#00F5D4", "#38BDF8", "#818CF8", "#A855F7",
                    Color.argb(158, 56, 189, 248),
                    Color.argb(117, 168, 85, 247),
                    "#164D63", "#1A2F57",
                    "#38BDF8",
                    2.7f, 0.74f, 1.06f
            ),
            // High / Expressive — pink/violet/orange/cyan, fast!
            new Preset(
                    "#FF3CAC", "#A855F7", "#FF7A18", "#00F5D4",
                    Color.argb(184, 255, 60, 172),
                    Color.argb(133, 255, 122, 24),
                    "#5C1F50", "#2C1E4A",
                    "#FF3CAC",
                    1.55f, 0.90f, 1.14f
            )
    };

    /**
     * Mutable blended state reused inside Canvas render loops (zero GC allocations).
     */
    public static final class BlendedState {
        public int c1 = PRESETS[0].c1;
        public int c2 = PRESETS[0].c2;
        public int c3 = PRESETS[0].c3;
        public int c4 = PRESETS[0].c4;
        public int glow1 = PRESETS[0].glow1;
        public int glow2 = PRESETS[0].glow2;
        public int core1 = PRESETS[0].core1;
        public int core2 = PRESETS[0].core2;
        public int accent = PRESETS[0].accent;
        public float spinDegPerSec = PRESETS[0].spinDegPerSec;
        public float auraOpacity = PRESETS[0].auraOpacity;
        public float auraScale = PRESETS[0].auraScale;

        public void stepToward(Preset target, float factor) {
            c1 = lerpColor(c1, target.c1, factor);
            c2 = lerpColor(c2, target.c2, factor);
            c3 = lerpColor(c3, target.c3, factor);
            c4 = lerpColor(c4, target.c4, factor);
            glow1 = lerpColor(glow1, target.glow1, factor);
            glow2 = lerpColor(glow2, target.glow2, factor);
            core1 = lerpColor(core1, target.core1, factor);
            core2 = lerpColor(core2, target.core2, factor);
            accent = lerpColor(accent, target.accent, factor);
            spinDegPerSec += (target.spinDegPerSec - spinDegPerSec) * factor;
            auraOpacity += (target.auraOpacity - auraOpacity) * factor;
            auraScale += (target.auraScale - auraScale) * factor;
        }
    }

    /**
     * Maps real normalized AudioCaptureEngine RMS (already scaled by 2.8x) to a tone preset.
     */
    public static int classifyRms(float rms) {
        if (rms < 0.06f) return TONE_QUIET;
        if (rms < 0.20f) return TONE_SOFT;
        if (rms < 0.42f) return TONE_NORMAL;
        return TONE_HIGH;
    }

    public static Preset resolvePreset(float rms, int toneOverride) {
        if (toneOverride >= TONE_QUIET && toneOverride <= TONE_HIGH) {
            return PRESETS[toneOverride];
        }
        return PRESETS[classifyRms(rms)];
    }

    /**
     * Continuous extra velocity boost based on live RMS so even inside a single
     * tone tier, louder speech noticeably accelerates the neon spin.
     */
    public static float computeSpinSpeed(Preset base, float rms, int toneOverride) {
        if (toneOverride >= TONE_QUIET && toneOverride <= TONE_HIGH) {
            // Manual preview uses preset base speed plus subtle live voice excitement
            return base.spinDegPerSec * (1f + Math.min(0.45f, rms * 0.5f));
        }
        // Auto mode: smooth continuous curve from calm (~52 deg/s) up to blazing (~295 deg/s)
        float clamped = Math.max(0f, Math.min(1f, rms));
        float eased = (float) Math.pow(clamped, 0.78);
        return 52f + eased * 245f;
    }

    public static int lerpColor(int a, int b, float t) {
        float inv = 1f - t;
        int aa = (int) (Color.alpha(a) * inv + Color.alpha(b) * t);
        int rr = (int) (Color.red(a) * inv + Color.red(b) * t);
        int gg = (int) (Color.green(a) * inv + Color.green(b) * t);
        int bb = (int) (Color.blue(a) * inv + Color.blue(b) * t);
        return Color.argb(aa, rr, gg, bb);
    }

    public static int withAlpha(int color, int alpha) {
        int clamped = Math.max(0, Math.min(255, alpha));
        return Color.argb(clamped, Color.red(color), Color.green(color), Color.blue(color));
    }

    private TonePalette() {
    }
}
