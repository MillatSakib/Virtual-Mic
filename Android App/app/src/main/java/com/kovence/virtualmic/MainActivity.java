package com.kovence.virtualmic;

import android.Manifest;
import android.animation.AnimatorSet;
import android.animation.ObjectAnimator;
import android.animation.ValueAnimator;
import android.annotation.SuppressLint;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.Messenger;
import android.os.PowerManager;
import android.os.RemoteException;
import android.os.SystemClock;
import android.provider.Settings;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import com.google.android.material.button.MaterialButton;
import com.google.android.material.snackbar.Snackbar;
import com.google.android.material.switchmaterial.SwitchMaterial;

import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.annotation.NonNull;
import androidx.appcompat.app.AlertDialog;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.content.ContextCompat;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;

import com.kovence.virtualmic.auth.AuthApiClient;
import com.kovence.virtualmic.auth.SecureTokenStore;
import com.kovence.virtualmic.service.MicStreamService;
import com.kovence.virtualmic.service.NotificationHelper;
import com.kovence.virtualmic.service.ServiceIpc;
import com.kovence.virtualmic.ui.AudioPulseView;
import com.kovence.virtualmic.ui.AuthActivity;
import com.kovence.virtualmic.ui.BatteryGuideDialog;
import com.kovence.virtualmic.ui.NeonArgonCardView;
import com.kovence.virtualmic.ui.TonePalette;

import org.json.JSONArray;
import org.json.JSONObject;

import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends AppCompatActivity {
    private SecureTokenStore store;
    private SecureTokenStore.State accountState;

    private TextView textAccount;
    private LinearLayout pillStatusContainer;
    private View statusDotRing;
    private View statusDotCore;
    private TextView textStatusPill;
    private View btnMicToggle;
    private AudioPulseView audioPulseView;
    private TextView textMicHint;
    private TextView[] tonePills;
    private TextView pillToneAuto;
    private TextView textMetricTime;
    private TextView textMetricRtt;
    private TextView textSampleRateChip;
    private TextView textPcHeader;
    private TextView textStreamSource;
    private LinearLayout containerDevices;
    private TextView textSurvivalStatus;
    private SwitchMaterial switchVoiceProcessing;
    private SwitchMaterial switchHighRate;
    private MaterialButton btnBatteryFix;

    // Live UI state (single source of truth)
    private boolean isStreaming = false;
    private boolean serviceConnected = false;
    private boolean lastConnToastState = false;
    private boolean remoteAnyStreaming = false;
    private String remotePublisherName = "";
    private String remotePublisherPlatform = "";
    private String remotePublisherDeviceId = "";
    private int lastDesktopCount = 0;
    private int lastRttMs = -1;
    private float latestRms = 0f;
    private long localStopCooldownUntilMs = 0L;

    // Voice-reactive neon tone state
    private int selectedToneOverride = TonePalette.TONE_AUTO;
    private int activeToneBucket = TonePalette.TONE_QUIET;
    private long lastToneUiUpdateMs = 0L;
    private final List<NeonArgonCardView> activeNeonCards = new ArrayList<>();
    private AnimatorSet dotPulseAnimator;

    private boolean serviceBound = false;
    private boolean activityVisible = false;
    private String lastDevicesSignature = "";
    private Messenger serviceMessenger;
    private Messenger clientMessenger;
    private final Handler presenceHandler = new Handler(Looper.getMainLooper());
    private final AuthApiClient presenceApi = new AuthApiClient();

    private final Runnable presencePollRunnable = new Runnable() {
        @Override
        public void run() {
            if (!activityVisible) return;
            if (!isStreaming) {
                fetchPresenceAsync();
            }
            presenceHandler.postDelayed(this, 3000);
        }
    };

    private final ActivityResultLauncher<String[]> permissionLauncher =
            registerForActivityResult(new ActivityResultContracts.RequestMultiplePermissions(), result -> {
                refreshSurvivalChecklist();
                boolean micGranted = Boolean.TRUE.equals(result.get(Manifest.permission.RECORD_AUDIO))
                        || hasMicPermission();
                if (micGranted) {
                    startMicService();
                } else {
                    Toast.makeText(this, "Microphone permission is required.", Toast.LENGTH_LONG).show();
                }
            });

    private static final class ClientHandler extends Handler {
        private final WeakReference<MainActivity> ref;

        ClientHandler(MainActivity activity) {
            super(Looper.getMainLooper());
            this.ref = new WeakReference<>(activity);
        }

        @Override
        public void handleMessage(@NonNull Message msg) {
            MainActivity act = ref.get();
            if (act == null) return;
            if (msg.what == ServiceIpc.MSG_RMS_UPDATE) {
                act.applyRmsUpdate(Float.intBitsToFloat(msg.arg1), msg.arg2);
            } else if (msg.what == ServiceIpc.MSG_STATE_UPDATE) {
                act.applyServiceState(msg.getData());
            } else {
                super.handleMessage(msg);
            }
        }
    }

    private final ServiceConnection connection = new ServiceConnection() {
        @Override
        public void onServiceConnected(ComponentName name, IBinder service) {
            serviceMessenger = new Messenger(service);
            serviceBound = true;
            sendToService(ServiceIpc.MSG_REGISTER_CLIENT);
        }

        @Override
        public void onServiceDisconnected(ComponentName name) {
            serviceMessenger = null;
            serviceBound = false;
            isStreaming = false;
            serviceConnected = false;
            latestRms = 0f;
            renderStatusPill();
            renderTonePills();
            audioPulseView.setAudioState(false, false, 0f);
            syncNeonCards();
        }
    };

    @SuppressLint("ClickableViewAccessibility")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        store = new SecureTokenStore(this);
        accountState = store.load();
        if (!accountState.isLoggedIn()) {
            startActivity(new Intent(this, AuthActivity.class));
            finish();
            return;
        }

        WindowCompat.enableEdgeToEdge(getWindow());
        setContentView(R.layout.activity_main);
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.main), (v, insets) -> {
            Insets bars = insets.getInsets(WindowInsetsCompat.Type.systemBars());
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return insets;
        });

        clientMessenger = new Messenger(new ClientHandler(this));
        NotificationHelper.ensureChannels(this);

        FrameLayout logoFrame = findViewById(R.id.logo_frame);
        if (logoFrame != null) {
            logoFrame.setClipToOutline(true);
        }

        textAccount = findViewById(R.id.text_account);
        pillStatusContainer = findViewById(R.id.pill_status_container);
        statusDotRing = findViewById(R.id.status_dot_ring);
        statusDotCore = findViewById(R.id.status_dot_core);
        textStatusPill = findViewById(R.id.text_status_pill);
        btnMicToggle = findViewById(R.id.btn_mic_toggle);
        audioPulseView = findViewById(R.id.audio_pulse_view);
        textMicHint = findViewById(R.id.text_mic_hint);
        tonePills = new TextView[]{
                findViewById(R.id.pill_tone_quiet),
                findViewById(R.id.pill_tone_soft),
                findViewById(R.id.pill_tone_normal),
                findViewById(R.id.pill_tone_high)
        };
        pillToneAuto = findViewById(R.id.pill_tone_auto);
        textMetricTime = findViewById(R.id.text_metric_time);
        textMetricRtt = findViewById(R.id.text_metric_rtt);
        textSampleRateChip = findViewById(R.id.text_sample_rate_chip);
        textPcHeader = findViewById(R.id.text_pc_header);
        textStreamSource = findViewById(R.id.text_stream_source);
        containerDevices = findViewById(R.id.container_devices);
        textSurvivalStatus = findViewById(R.id.text_survival_status);
        switchVoiceProcessing = findViewById(R.id.switch_voice_processing);
        switchHighRate = findViewById(R.id.switch_high_rate);
        btnBatteryFix = findViewById(R.id.btn_battery_fix);

        String who = accountState.displayName.isEmpty() ? accountState.email : accountState.displayName;
        textAccount.setText(who + " • " + accountState.deviceName);
        switchVoiceProcessing.setChecked(accountState.voiceProcessed);
        switchHighRate.setChecked(accountState.sampleRate == 48000);
        updateSampleRateChip(accountState.sampleRate);

        switchVoiceProcessing.setOnCheckedChangeListener((b, checked) -> {
            accountState.voiceProcessed = checked;
            store.save(accountState);
        });
        switchHighRate.setOnCheckedChangeListener((b, checked) -> {
            accountState.sampleRate = checked ? 48000 : 16000;
            store.save(accountState);
            updateSampleRateChip(accountState.sampleRate);
        });

        // Smooth press scale on the Canvas studio orb
        btnMicToggle.setOnTouchListener((v, event) -> {
            int action = event.getActionMasked();
            if (action == MotionEvent.ACTION_DOWN) {
                audioPulseView.setPressedState(true);
            } else if (action == MotionEvent.ACTION_UP
                    || action == MotionEvent.ACTION_CANCEL
                    || action == MotionEvent.ACTION_OUTSIDE) {
                audioPulseView.setPressedState(false);
            }
            return false;
        });
        btnMicToggle.setOnClickListener(v -> toggleMic());

        // Tone indicator / optional color preview pills (real live RMS drives Auto mode)
        for (int i = 0; i < tonePills.length; i++) {
            final int tier = i;
            tonePills[i].setOnClickListener(v -> {
                if (!isStreaming) return;
                selectedToneOverride = (selectedToneOverride == tier) ? TonePalette.TONE_AUTO : tier;
                audioPulseView.setToneOverride(selectedToneOverride);
                syncNeonCards();
                renderTonePills();
            });
        }
        pillToneAuto.setOnClickListener(v -> {
            if (!isStreaming) return;
            selectedToneOverride = TonePalette.TONE_AUTO;
            audioPulseView.setToneOverride(TonePalette.TONE_AUTO);
            syncNeonCards();
            renderTonePills();
        });

        btnBatteryFix.setOnClickListener(v -> requestIgnoreBatteryOptimization());
        findViewById(R.id.btn_oem_guide).setOnClickListener(v -> BatteryGuideDialog.showOemGuide(this));
        findViewById(R.id.btn_logout).setOnClickListener(v -> logout());

        renderStatusPill();
        renderTonePills();
    }

    @Override
    protected void onStart() {
        super.onStart();
        if (!accountState.isLoggedIn()) return;
        activityVisible = true;
        Intent bindIntent = new Intent(this, MicStreamService.class);
        bindService(bindIntent, connection, Context.BIND_AUTO_CREATE);
        presenceHandler.removeCallbacks(presencePollRunnable);
        presenceHandler.post(presencePollRunnable);
        refreshSurvivalChecklist();
        updateDotPulseAnimation();
    }

    @Override
    protected void onStop() {
        activityVisible = false;
        stopDotPulseAnimation();
        presenceHandler.removeCallbacks(presencePollRunnable);
        if (serviceBound) {
            sendToService(ServiceIpc.MSG_UNREGISTER_CLIENT);
            try {
                unbindService(connection);
            } catch (Exception ignored) {
            }
            serviceBound = false;
            serviceMessenger = null;
        }
        super.onStop();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (textSurvivalStatus != null) {
            refreshSurvivalChecklist();
        }
    }

    private void updateSampleRateChip(int rate) {
        if (textSampleRateChip == null) return;
        textSampleRateChip.setText(rate == 48000 ? "48 kHz" : "16 kHz");
    }

    private void toggleMic() {
        if (isStreaming) {
            stopMicService();
            return;
        }
        List<String> needed = new ArrayList<>();
        if (!hasMicPermission()) {
            needed.add(Manifest.permission.RECORD_AUDIO);
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU
                && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.POST_NOTIFICATIONS);
        }
        if (!needed.isEmpty()) {
            permissionLauncher.launch(needed.toArray(new String[0]));
            return;
        }
        startMicService();
    }

    private void startMicService() {
        accountState = store.load();
        if (!accountState.isLoggedIn()) {
            startActivity(new Intent(this, AuthActivity.class));
            finish();
            return;
        }
        Intent startIntent = new Intent(this, MicStreamService.class);
        startIntent.setAction(ServiceIpc.ACTION_START);
        startIntent.putExtra(ServiceIpc.EXTRA_SERVER_URL, accountState.serverUrl);
        startIntent.putExtra(ServiceIpc.EXTRA_ACCESS_TOKEN, accountState.accessToken);
        startIntent.putExtra(ServiceIpc.EXTRA_REFRESH_TOKEN, accountState.refreshToken);
        startIntent.putExtra(ServiceIpc.EXTRA_DEVICE_ID, accountState.deviceId);
        startIntent.putExtra(ServiceIpc.EXTRA_DEVICE_NAME, accountState.deviceName);
        startIntent.putExtra(ServiceIpc.EXTRA_SAMPLE_RATE, accountState.sampleRate);
        startIntent.putExtra(ServiceIpc.EXTRA_VOICE_PROCESSED, accountState.voiceProcessed);

        ContextCompat.startForegroundService(this, startIntent);
        isStreaming = true;
        serviceConnected = false;
        latestRms = 0f;
        lastRttMs = -1;
        selectedToneOverride = TonePalette.TONE_AUTO;
        audioPulseView.setToneOverride(TonePalette.TONE_AUTO);
        renderMicVisuals(0f, 0L, 0);
        syncNeonCards();
    }

    private void stopMicService() {
        if (serviceBound) {
            sendToService(ServiceIpc.MSG_REQUEST_STOP);
        } else {
            Intent stopIntent = new Intent(this, MicStreamService.class);
            stopIntent.setAction(ServiceIpc.ACTION_STOP);
            startService(stopIntent);
        }
        boolean wasLive = isStreaming || lastConnToastState;
        isStreaming = false;
        serviceConnected = false;
        lastConnToastState = false;
        remoteAnyStreaming = false;
        remotePublisherName = "";
        remotePublisherDeviceId = "";
        latestRms = 0f;
        lastRttMs = -1;
        selectedToneOverride = TonePalette.TONE_AUTO;
        activeToneBucket = TonePalette.TONE_QUIET;
        localStopCooldownUntilMs = SystemClock.elapsedRealtime() + 4500L;
        lastDevicesSignature = "";
        audioPulseView.setToneOverride(TonePalette.TONE_AUTO);
        renderMicVisuals(0f, 0L, 0);
        syncNeonCards();
        if (wasLive) {
            showStatusToast("● Disconnected", false);
        }
    }

    /**
     * Zero-allocation high-frequency (~30 Hz) RMS fast path from MicStreamService.
     */
    private void applyRmsUpdate(float rms, int rttMs) {
        if (!isStreaming) return;
        latestRms = Math.max(0f, Math.min(1f, rms));
        audioPulseView.setRms(latestRms);
        for (int i = 0; i < activeNeonCards.size(); i++) {
            activeNeonCards.get(i).updateLiveRms(latestRms);
        }
        if (serviceConnected && rttMs != lastRttMs) {
            lastRttMs = rttMs;
            textMetricRtt.setText(rttMs + " ms");
        }
        if (selectedToneOverride == TonePalette.TONE_AUTO) {
            int nextBucket = TonePalette.classifyRms(latestRms);
            long now = SystemClock.uptimeMillis();
            if (nextBucket != activeToneBucket && now - lastToneUiUpdateMs >= 200L) {
                activeToneBucket = nextBucket;
                lastToneUiUpdateMs = now;
                renderTonePills();
            }
        }
    }

    private void applyServiceState(Bundle b) {
        if (b == null) return;
        boolean streaming = b.getBoolean(ServiceIpc.KEY_STREAMING, false);
        boolean connected = b.getBoolean(ServiceIpc.KEY_CONNECTED, false);
        int desktopCount = b.getInt(ServiceIpc.KEY_DESKTOP_COUNT, 0);
        int mobileCount = b.getInt(ServiceIpc.KEY_MOBILE_COUNT, 0);
        String allDevicesJson = b.getString(ServiceIpc.KEY_ALL_DEVICES_JSON, "[]");
        boolean anyStreaming = b.getBoolean(ServiceIpc.KEY_ANY_STREAMING, false);
        String pubName = b.getString(ServiceIpc.KEY_PUBLISHER_NAME, "");
        String pubPlatform = b.getString(ServiceIpc.KEY_PUBLISHER_PLATFORM, "");
        int rttMs = b.getInt(ServiceIpc.KEY_RTT_MS, 0);
        float rms = b.getFloat(ServiceIpc.KEY_RMS, 0f);
        long elapsed = b.getLong(ServiceIpc.KEY_ELAPSED_SEC, 0L);
        String authExpired = b.getString(ServiceIpc.KEY_AUTH_EXPIRED, "");
        String deviceBlocked = b.getString(ServiceIpc.KEY_DEVICE_BLOCKED, "");

        boolean nowConnected = streaming && connected;
        if (streaming && nowConnected && !lastConnToastState) {
            lastConnToastState = true;
            showStatusToast("● Connected to server", true);
        } else if (streaming && !nowConnected && lastConnToastState) {
            lastConnToastState = false;
            showStatusToast("● Disconnected — reconnecting...", false);
        } else if (!streaming) {
            lastConnToastState = false;
        }
        isStreaming = streaming;
        serviceConnected = nowConnected;
        lastDesktopCount = desktopCount;
        latestRms = streaming ? Math.max(0f, Math.min(1f, rms)) : 0f;

        if (streaming) {
            localStopCooldownUntilMs = 0L;
            remoteAnyStreaming = anyStreaming;
            remotePublisherName = pubName;
            remotePublisherPlatform = pubPlatform;
            renderDevicesList(mobileCount, desktopCount, allDevicesJson, anyStreaming, pubName, pubPlatform);
        } else {
            remoteAnyStreaming = false;
            remotePublisherName = "";
            remotePublisherDeviceId = "";
        }

        renderMicVisuals(latestRms, elapsed, rttMs);

        if (deviceBlocked != null && !deviceBlocked.isEmpty()) {
            Toast.makeText(this, deviceBlocked, Toast.LENGTH_LONG).show();
            logoutLocal();
            return;
        }
        if (authExpired != null && !authExpired.isEmpty()) {
            Toast.makeText(this, authExpired, Toast.LENGTH_LONG).show();
            logoutLocal();
        }
    }

    private void syncNeonCards() {
        for (int i = 0; i < activeNeonCards.size(); i++) {
            activeNeonCards.get(i).setNeonState(isStreaming, latestRms, selectedToneOverride);
        }
    }

    private void renderStatusPill() {
        String text;
        int textColor;
        int dotColor;
        int bgColor;
        int strokeColor;
        boolean shouldPulse = false;

        if (isStreaming) {
            if (!serviceConnected) {
                text = "Connecting...";
                textColor = Color.parseColor("#FFFCD34D");
                dotColor = Color.parseColor("#FFF59E0B");
                bgColor = Color.parseColor("#22F59E0B");
                strokeColor = Color.parseColor("#59F59E0B");
                shouldPulse = true;
            } else if (lastDesktopCount > 0) {
                text = "Connected • Streaming";
                textColor = Color.parseColor("#FF4ADE80");
                dotColor = Color.parseColor("#FF22C55E");
                bgColor = Color.parseColor("#1F22C55E");
                strokeColor = Color.parseColor("#5922C55E");
                shouldPulse = true;
            } else {
                text = "Connected • Waiting for PC";
                textColor = Color.parseColor("#FF7DD3FC");
                dotColor = Color.parseColor("#FF38BDF8");
                bgColor = Color.parseColor("#1F38BDF8");
                strokeColor = Color.parseColor("#5938BDF8");
                shouldPulse = true;
            }
        } else {
            String selfId = store != null ? store.load().deviceId : "";
            boolean otherPhoneLive = remoteAnyStreaming
                    && remotePublisherName != null && !remotePublisherName.isEmpty()
                    && (remotePublisherDeviceId == null || !remotePublisherDeviceId.equals(selfId));
            if (otherPhoneLive) {
                text = "Let's Connect • Live on " + remotePublisherName;
                textColor = Color.parseColor("#FFFCD34D");
                dotColor = Color.parseColor("#FFF59E0B");
                bgColor = Color.parseColor("#1FF59E0B");
                strokeColor = Color.parseColor("#55F59E0B");
            } else {
                text = "Let's Connect";
                textColor = Color.parseColor("#FF94A3B8");
                dotColor = Color.parseColor("#FF64748B");
                bgColor = Color.parseColor("#FF182233");
                strokeColor = Color.parseColor("#FF27344A");
            }
        }

        float d = getResources().getDisplayMetrics().density;
        GradientDrawable pillBg = new GradientDrawable();
        pillBg.setShape(GradientDrawable.RECTANGLE);
        pillBg.setCornerRadius(999f);
        pillBg.setColor(bgColor);
        pillBg.setStroke(Math.max(1, (int) d), strokeColor);
        pillStatusContainer.setBackground(pillBg);

        GradientDrawable dotCoreBg = new GradientDrawable();
        dotCoreBg.setShape(GradientDrawable.OVAL);
        dotCoreBg.setColor(dotColor);
        statusDotCore.setBackground(dotCoreBg);

        GradientDrawable dotRingBg = new GradientDrawable();
        dotRingBg.setShape(GradientDrawable.OVAL);
        dotRingBg.setColor(dotColor);
        statusDotRing.setBackground(dotRingBg);
        statusDotRing.setVisibility(shouldPulse ? View.VISIBLE : View.INVISIBLE);

        textStatusPill.setText(text);
        textStatusPill.setTextColor(textColor);
        updateDotPulseAnimation();
    }

    private void updateDotPulseAnimation() {
        boolean shouldPulse = activityVisible && isStreaming;
        if (!shouldPulse) {
            stopDotPulseAnimation();
            return;
        }
        if (dotPulseAnimator != null && dotPulseAnimator.isRunning()) return;
        ObjectAnimator sx = ObjectAnimator.ofFloat(statusDotRing, View.SCALE_X, 1f, 1.9f);
        ObjectAnimator sy = ObjectAnimator.ofFloat(statusDotRing, View.SCALE_Y, 1f, 1.9f);
        ObjectAnimator alpha = ObjectAnimator.ofFloat(statusDotRing, View.ALPHA, 0.85f, 0f);
        sx.setRepeatCount(ValueAnimator.INFINITE);
        sy.setRepeatCount(ValueAnimator.INFINITE);
        alpha.setRepeatCount(ValueAnimator.INFINITE);
        dotPulseAnimator = new AnimatorSet();
        dotPulseAnimator.playTogether(sx, sy, alpha);
        dotPulseAnimator.setDuration(1400L);
        dotPulseAnimator.start();
    }

    private void stopDotPulseAnimation() {
        if (dotPulseAnimator != null) {
            dotPulseAnimator.cancel();
            dotPulseAnimator = null;
        }
        if (statusDotRing != null) {
            statusDotRing.setScaleX(1f);
            statusDotRing.setScaleY(1f);
            statusDotRing.setAlpha(0f);
        }
    }

    private void renderTonePills() {
        if (tonePills == null || pillToneAuto == null) return;
        float d = getResources().getDisplayMetrics().density;
        int highlightedTier = selectedToneOverride >= 0 ? selectedToneOverride : activeToneBucket;

        for (int i = 0; i < tonePills.length; i++) {
            TextView tv = tonePills[i];
            boolean active = isStreaming && (i == highlightedTier);
            int accent = TonePalette.PRESETS[i].accent;

            GradientDrawable bg = new GradientDrawable();
            bg.setShape(GradientDrawable.RECTANGLE);
            bg.setCornerRadius(999f);
            if (active) {
                bg.setColor(TonePalette.withAlpha(accent, 30));
                bg.setStroke(Math.max(1, (int) (1.1f * d)), accent);
                tv.setTextColor(Color.parseColor("#FFE8EEF8"));
            } else {
                bg.setColor(Color.parseColor("#FF141D2B"));
                bg.setStroke(Math.max(1, (int) d), Color.parseColor("#FF222E42"));
                tv.setTextColor(Color.parseColor(isStreaming ? "#FF8A9BB5" : "#FF64748B"));
            }
            tv.setBackground(bg);
            tv.setAlpha(isStreaming ? 1f : 0.52f);
            tv.setEnabled(isStreaming);
        }

        boolean autoActive = isStreaming && selectedToneOverride == TonePalette.TONE_AUTO;
        GradientDrawable autoBg = new GradientDrawable();
        autoBg.setShape(GradientDrawable.RECTANGLE);
        autoBg.setCornerRadius(999f);
        if (autoActive) {
            autoBg.setColor(Color.parseColor("#1A38BDF8"));
            autoBg.setStroke(Math.max(1, (int) d), Color.parseColor("#8838BDF8"));
            pillToneAuto.setTextColor(Color.parseColor("#FFE8EEF8"));
        } else {
            autoBg.setColor(Color.parseColor("#FF141D2B"));
            autoBg.setStroke(Math.max(1, (int) d), Color.parseColor("#FF222E42"));
            pillToneAuto.setTextColor(Color.parseColor(isStreaming ? "#FF8A9BB5" : "#FF64748B"));
        }
        pillToneAuto.setBackground(autoBg);
        pillToneAuto.setAlpha(isStreaming ? 1f : 0.52f);
        pillToneAuto.setEnabled(isStreaming);
    }

    private void renderMicVisuals(float rms, long elapsedSec, int rttMs) {
        renderStatusPill();
        audioPulseView.setAudioState(isStreaming, serviceConnected, rms);
        if (isStreaming && selectedToneOverride == TonePalette.TONE_AUTO) {
            activeToneBucket = TonePalette.classifyRms(rms);
        }
        renderTonePills();

        if (isStreaming) {
            textMicHint.setText("Streaming continuously in background • Tap to stop");
            textMetricTime.setText(String.format("%02d:%02d", elapsedSec / 60, elapsedSec % 60));
            textMetricRtt.setText(serviceConnected ? (rttMs + " ms") : "-- ms");
            lastRttMs = serviceConnected ? rttMs : -1;
        } else {
            textMicHint.setText("Microphone inactive • Tap to start streaming");
            textMetricTime.setText("00:00");
            textMetricRtt.setText("-- ms");
            lastRttMs = -1;
        }

        switchVoiceProcessing.setEnabled(!isStreaming);
        switchHighRate.setEnabled(!isStreaming);
    }

    private TextView makeBadge(String label, int textColor, int bgColor, int strokeColor) {
        float d = getResources().getDisplayMetrics().density;
        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextSize(9.5f);
        tv.setTypeface(null, Typeface.BOLD);
        tv.setTextColor(textColor);
        tv.setPadding((int) (6.5f * d), (int) (2 * d), (int) (6.5f * d), (int) (2 * d));
        GradientDrawable bg = new GradientDrawable();
        bg.setCornerRadius(999f);
        bg.setColor(bgColor);
        bg.setStroke(Math.max(1, (int) (0.8f * d)), strokeColor);
        tv.setBackground(bg);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        );
        lp.setMarginStart((int) (5 * d));
        tv.setLayoutParams(lp);
        return tv;
    }

    private MaterialButton makeActionButton(
            String label,
            int textColor,
            int bgColor,
            int strokeColor,
            boolean addEndMargin,
            View.OnClickListener onClick
    ) {
        float d = getResources().getDisplayMetrics().density;
        MaterialButton btn = new MaterialButton(this);
        btn.setText(label);
        btn.setAllCaps(false);
        btn.setTextSize(11.5f);
        btn.setTypeface(null, Typeface.BOLD);
        btn.setTextColor(textColor);
        btn.setInsetTop(0);
        btn.setInsetBottom(0);
        btn.setMinWidth(0);
        btn.setMinimumWidth(0);
        btn.setMinHeight(0);
        btn.setMinimumHeight(0);
        btn.setSingleLine(true);
        btn.setEllipsize(TextUtils.TruncateAt.END);
        btn.setCornerRadius((int) (9.5f * d));
        btn.setPadding((int) (10 * d), 0, (int) (10 * d), 0);
        btn.setBackgroundTintList(ColorStateList.valueOf(bgColor));
        btn.setStrokeColor(ColorStateList.valueOf(strokeColor));
        btn.setStrokeWidth(Math.max(1, (int) d));
        btn.setRippleColor(ColorStateList.valueOf(TonePalette.withAlpha(strokeColor, 48)));
        btn.setOnClickListener(onClick);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, (int) (35 * d), 1f);
        if (addEndMargin) {
            lp.setMarginEnd((int) (8 * d));
        }
        btn.setLayoutParams(lp);
        return btn;
    }

    private void renderDevicesList(
            int mobileCount,
            int desktopCount,
            String allDevicesJson,
            boolean anyStreaming,
            String pubName,
            String pubPlatform
    ) {
        String sig = mobileCount + "|" + desktopCount + "|" + anyStreaming + "|" + pubName + "|" + allDevicesJson;
        if (sig.equals(lastDevicesSignature)) {
            return;
        }
        lastDevicesSignature = sig;

        textPcHeader.setText(mobileCount + " Mobile" + (mobileCount == 1 ? "" : "s")
                + " • " + desktopCount + " PC" + (desktopCount == 1 ? "" : "s") + " online");

        if (anyStreaming && pubName != null && !pubName.isEmpty()) {
            String plat = (pubPlatform != null && !pubPlatform.isEmpty()) ? (" (" + pubPlatform + ")") : "";
            textStreamSource.setText("Streaming from " + pubName + plat);
            textStreamSource.setTextColor(ContextCompat.getColor(this, R.color.vm_green_text));
        } else {
            textStreamSource.setText("No active audio stream");
            textStreamSource.setTextColor(ContextCompat.getColor(this, R.color.vm_text_secondary));
        }

        activeNeonCards.clear();
        containerDevices.removeAllViews();

        JSONArray arr;
        try {
            arr = new JSONArray(allDevicesJson != null ? allDevicesJson : "[]");
        } catch (Exception e) {
            arr = new JSONArray();
        }

        if (arr.length() == 0) {
            TextView empty = new TextView(this);
            empty.setText("No devices registered yet.");
            empty.setTextColor(ContextCompat.getColor(this, R.color.vm_text_muted));
            empty.setTextSize(12f);
            containerDevices.addView(empty);
            return;
        }

        final String selfId = store.load().deviceId;
        final float d = getResources().getDisplayMetrics().density;

        // Sort current device ("You") first
        List<JSONObject> sorted = new ArrayList<>();
        for (int i = 0; i < arr.length(); i++) {
            JSONObject obj = arr.optJSONObject(i);
            if (obj == null) continue;
            if (selfId != null && selfId.equals(obj.optString("deviceId", ""))) {
                sorted.add(0, obj);
            } else {
                sorted.add(obj);
            }
        }

        for (int idx = 0; idx < sorted.size(); idx++) {
            final JSONObject dev = sorted.get(idx);
            final String devId = dev.optString("deviceId", "");
            final String devName = dev.optString("deviceName", "Device");
            final String plat = dev.optString("platform", "");
            final String role = dev.optString("role", "desktop");
            final boolean online = dev.optBoolean("online", false);
            final boolean devLive = dev.optBoolean("streaming", false);
            final boolean blocked = dev.optBoolean("blocked", false);
            final boolean micAllowed = dev.optBoolean("micAllowed", true);
            final boolean isSelf = selfId != null && selfId.equals(devId);
            final boolean isLast = (idx == sorted.size() - 1);

            final boolean showNeon = devLive && !blocked;

            // Outer container: NeonArgonCardView for live devices, clean static border otherwise
            ViewGroup cardHost;
            if (showNeon) {
                NeonArgonCardView neonCard = new NeonArgonCardView(this);
                neonCard.setNeonState(true, latestRms, selectedToneOverride);
                activeNeonCards.add(neonCard);
                cardHost = neonCard;
            } else {
                FrameLayout plainCard = new FrameLayout(this);
                plainCard.setBackgroundResource(R.drawable.bg_device_row);
                cardHost = plainCard;
            }

            LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            );
            cardLp.bottomMargin = isLast ? 0 : (int) (10 * d);
            cardHost.setLayoutParams(cardLp);

            LinearLayout inner = new LinearLayout(this);
            inner.setOrientation(LinearLayout.VERTICAL);
            inner.setPadding((int) (12 * d), (int) (11 * d), (int) (12 * d), (int) (11 * d));

            LinearLayout topRow = new LinearLayout(this);
            topRow.setOrientation(LinearLayout.HORIZONTAL);
            topRow.setGravity(Gravity.CENTER_VERTICAL);

            // Crisp 36dp rounded device icon box
            FrameLayout iconBox = new FrameLayout(this);
            LinearLayout.LayoutParams boxLp = new LinearLayout.LayoutParams((int) (36 * d), (int) (36 * d));
            boxLp.setMarginEnd((int) (11 * d));
            GradientDrawable iconBg = new GradientDrawable();
            iconBg.setShape(GradientDrawable.RECTANGLE);
            iconBg.setCornerRadius(10 * d);
            int iconTint;
            if (blocked) {
                iconBg.setColor(Color.parseColor("#24EF4444"));
                iconBg.setStroke(Math.max(1, (int) d), Color.parseColor("#55EF4444"));
                iconTint = Color.parseColor("#FFFCA5A5");
            } else if (devLive) {
                iconBg.setColor(Color.parseColor("#2010B981"));
                iconBg.setStroke(Math.max(1, (int) d), Color.parseColor("#5522C55E"));
                iconTint = Color.parseColor("#FF4ADE80");
            } else if (online && "desktop".equals(role)) {
                iconBg.setColor(Color.parseColor("#1A38BDF8"));
                iconBg.setStroke(Math.max(1, (int) d), Color.parseColor("#4438BDF8"));
                iconTint = Color.parseColor("#FF38BDF8");
            } else if (online) {
                iconBg.setColor(Color.parseColor("#1A3B82F6"));
                iconBg.setStroke(Math.max(1, (int) d), Color.parseColor("#443B82F6"));
                iconTint = Color.parseColor("#FF7DD3FC");
            } else {
                iconBg.setColor(Color.parseColor("#FF182233"));
                iconBg.setStroke(Math.max(1, (int) d), Color.parseColor("#FF222E42"));
                iconTint = Color.parseColor("#FF64748B");
            }
            iconBox.setBackground(iconBg);

            ImageView iconIv = new ImageView(this);
            int iconRes = "mobile".equals(role) ? R.drawable.ic_device_phone : R.drawable.ic_device_pc;
            iconIv.setImageResource(iconRes);
            iconIv.setColorFilter(iconTint);
            FrameLayout.LayoutParams ivLp = new FrameLayout.LayoutParams((int) (18 * d), (int) (18 * d), Gravity.CENTER);
            iconBox.addView(iconIv, ivLp);
            topRow.addView(iconBox, boxLp);

            // Name + pills + status line
            LinearLayout infoCol = new LinearLayout(this);
            infoCol.setOrientation(LinearLayout.VERTICAL);
            LinearLayout.LayoutParams infoLp = new LinearLayout.LayoutParams(
                    0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f
            );

            LinearLayout titleRow = new LinearLayout(this);
            titleRow.setOrientation(LinearLayout.HORIZONTAL);
            titleRow.setGravity(Gravity.CENTER_VERTICAL);

            TextView nameTv = new TextView(this);
            nameTv.setText(devName);
            nameTv.setTextColor(ContextCompat.getColor(this, R.color.vm_text_primary));
            nameTv.setTextSize(13.5f);
            nameTv.setTypeface(null, Typeface.BOLD);
            nameTv.setSingleLine(true);
            nameTv.setEllipsize(TextUtils.TruncateAt.END);
            LinearLayout.LayoutParams nameLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            );
            nameLp.weight = 0f;
            titleRow.addView(nameTv, nameLp);

            if (isSelf) {
                titleRow.addView(makeBadge(
                        "You",
                        Color.parseColor("#FF7DD3FC"),
                        Color.parseColor("#243B82F6"),
                        Color.parseColor("#553B82F6")
                ));
            }
            if (blocked) {
                titleRow.addView(makeBadge(
                        "Blocked",
                        Color.parseColor("#FFFCA5A5"),
                        Color.parseColor("#24EF4444"),
                        Color.parseColor("#55EF4444")
                ));
            } else if (devLive) {
                titleRow.addView(makeBadge(
                        "• LIVE",
                        Color.parseColor("#FF4ADE80"),
                        Color.parseColor("#2422C55E"),
                        Color.parseColor("#5522C55E")
                ));
            } else if (isSelf) {
                titleRow.addView(makeBadge(
                        "Idle",
                        Color.parseColor("#FF94A3B8"),
                        Color.parseColor("#FF182233"),
                        Color.parseColor("#FF2A3950")
                ));
            } else if ("desktop".equals(role) && !micAllowed) {
                titleRow.addView(makeBadge(
                        "Mic OFF",
                        Color.parseColor("#FFFCD34D"),
                        Color.parseColor("#24F59E0B"),
                        Color.parseColor("#55F59E0B")
                ));
            }

            // Subtitle with colored status dot
            TextView subTv = new TextView(this);
            String platNice = plat.isEmpty() ? role : (Character.toUpperCase(plat.charAt(0)) + plat.substring(1));
            String stateWord;
            int subColor;
            if (blocked) {
                stateWord = "Blocked from account";
                subColor = Color.parseColor("#FFFCA5A5");
            } else if (devLive) {
                stateWord = "Streaming audio";
                subColor = Color.parseColor("#FF8A9BB5");
            } else if (isSelf) {
                stateWord = "Not streaming";
                subColor = Color.parseColor("#FF8A9BB5");
            } else if ("desktop".equals(role) && online) {
                stateWord = micAllowed ? "Online • Listening enabled" : "Online • Mic paused";
                subColor = micAllowed ? Color.parseColor("#FF38BDF8") : Color.parseColor("#FFFCD34D");
            } else if (online) {
                stateWord = "Online";
                subColor = Color.parseColor("#FF38BDF8");
            } else {
                stateWord = "Offline";
                subColor = Color.parseColor("#FF64748B");
            }
            String prefixDot = (online && !devLive && !blocked) ? "● " : "";
            subTv.setText(prefixDot + platNice + " • " + stateWord);
            subTv.setTextColor(subColor);
            subTv.setTextSize(11.5f);
            subTv.setSingleLine(true);
            subTv.setEllipsize(TextUtils.TruncateAt.END);
            LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            );
            subLp.topMargin = (int) (2 * d);

            infoCol.addView(titleRow);
            infoCol.addView(subTv, subLp);
            topRow.addView(infoCol, infoLp);
            inner.addView(topRow);

            // Sleek equal-width outlined/tinted action buttons on non-self devices
            if (!isSelf && !devId.isEmpty()) {
                LinearLayout actionsRow = new LinearLayout(this);
                actionsRow.setOrientation(LinearLayout.HORIZONTAL);
                actionsRow.setGravity(Gravity.CENTER_VERTICAL);
                LinearLayout.LayoutParams actionsLp = new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
                );
                actionsLp.topMargin = (int) (10 * d);
                actionsRow.setLayoutParams(actionsLp);

                boolean hasMicBtn = "desktop".equals(role) && !blocked;
                boolean hasRemoveBtn = !online;

                if (hasMicBtn) {
                    actionsRow.addView(makeActionButton(
                            micAllowed ? "Mic ON" : "Mic OFF",
                            Color.parseColor(micAllowed ? "#FF4ADE80" : "#FFFCD34D"),
                            Color.parseColor(micAllowed ? "#1822C55E" : "#1CF59E0B"),
                            Color.parseColor(micAllowed ? "#5922C55E" : "#59F59E0B"),
                            true,
                            v -> performDeviceMicAccessAction(devId, devName, !micAllowed)
                    ));
                }

                if (hasRemoveBtn) {
                    actionsRow.addView(makeActionButton(
                            "Remove",
                            Color.parseColor("#FFCBD5E1"),
                            Color.parseColor("#FF182233"),
                            Color.parseColor("#FF334155"),
                            true,
                            v -> confirmRemoveDevice(devId, devName, blocked)
                    ));
                }

                actionsRow.addView(makeActionButton(
                        blocked ? "Unblock" : "Block",
                        Color.parseColor(blocked ? "#FF4ADE80" : "#FFFCA5A5"),
                        Color.parseColor(blocked ? "#1822C55E" : "#1AEF4444"),
                        Color.parseColor(blocked ? "#5922C55E" : "#59EF4444"),
                        false,
                        v -> confirmToggleBlock(devId, devName, blocked)
                ));

                inner.addView(actionsRow);
            }

            cardHost.addView(inner);
            containerDevices.addView(cardHost);
        }
    }

    private void confirmToggleBlock(String deviceId, String deviceName, boolean currentlyBlocked) {
        if (currentlyBlocked) {
            performDeviceBlockAction(deviceId, deviceName, false);
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Block Device")
                .setMessage("Block \"" + deviceName + "\" from this account? It will be disconnected immediately until unblocked.")
                .setPositiveButton("Block", (d, w) -> performDeviceBlockAction(deviceId, deviceName, true))
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void showStatusToast(String message, boolean isConnectedState) {
        View root = findViewById(R.id.main);
        if (root == null) {
            Toast.makeText(this, message, Toast.LENGTH_SHORT).show();
            return;
        }
        float d = getResources().getDisplayMetrics().density;
        Snackbar sb = Snackbar.make(root, message, Snackbar.LENGTH_SHORT);
        View sbView = sb.getView();
        // Clear Material3's default colorOnSurface (white) background tint BEFORE setting
        // the custom dark rounded drawable so neither the fill nor border gets washed out.
        ViewCompat.setBackgroundTintList(sbView, null);
        sbView.setBackgroundTintList(null);
        GradientDrawable bg = new GradientDrawable();
        bg.setShape(GradientDrawable.RECTANGLE);
        bg.setCornerRadius(14 * d);
        bg.setColor(Color.parseColor("#FF0F172A"));
        bg.setStroke(
                Math.max(1, (int) (1.2f * d)),
                Color.parseColor(isConnectedState ? "#FF22C55E" : "#FFF59E0B")
        );
        sbView.setBackground(bg);
        sbView.setElevation(8 * d);
        sbView.setPadding((int) (12 * d), (int) (2 * d), (int) (12 * d), (int) (2 * d));
        ViewGroup.LayoutParams rawLp = sbView.getLayoutParams();
        if (rawLp instanceof ViewGroup.MarginLayoutParams) {
            ViewGroup.MarginLayoutParams mlp = (ViewGroup.MarginLayoutParams) rawLp;
            int side = (int) (14 * d);
            mlp.setMargins(side, mlp.topMargin, side, (int) (12 * d));
            sbView.setLayoutParams(mlp);
        }
        TextView tv = sbView.findViewById(com.google.android.material.R.id.snackbar_text);
        if (tv != null) {
            tv.setTextColor(Color.parseColor(isConnectedState ? "#FF4ADE80" : "#FFFDE68A"));
            tv.setTypeface(null, Typeface.BOLD);
            tv.setTextSize(13f);
            tv.setGravity(Gravity.CENTER);
            tv.setMaxLines(2);
            tv.setTextAlignment(View.TEXT_ALIGNMENT_CENTER);
        }
        sb.show();
    }

    private void performDeviceMicAccessAction(String deviceId, String deviceName, boolean allow) {
        final SecureTokenStore.State s = store.load();
        if (!s.isLoggedIn() || s.serverUrl.isEmpty()) return;

        new Thread(() -> {
            try {
                JSONObject json = presenceApi.setDeviceMicAccess(s.serverUrl, s.accessToken, deviceId, allow);
                runOnUiThread(() -> showStatusToast(
                        allow ? ("● Mic enabled for " + deviceName) : ("● Mic paused for " + deviceName),
                        allow
                ));
                applyPresenceJson(json, true);
            } catch (AuthApiClient.AuthException e) {
                runOnUiThread(() -> Toast.makeText(
                        this, "Failed: " + e.getMessage(), Toast.LENGTH_LONG
                ).show());
            }
        }, "vmic-dev-mic").start();
    }

    private void confirmRemoveDevice(String deviceId, String deviceName, boolean currentlyBlocked) {
        String msg = "Remove \"" + deviceName + "\" from the device list?\nIt will stay hidden until it comes online again.";
        if (currentlyBlocked) {
            msg += "\n\nNote: This device will remain blocked.";
        }
        new AlertDialog.Builder(this)
                .setTitle("Remove From List")
                .setMessage(msg)
                .setPositiveButton("Remove", (d, w) -> performDeviceRemoveAction(deviceId, deviceName))
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void performDeviceRemoveAction(String deviceId, String deviceName) {
        final SecureTokenStore.State s = store.load();
        if (!s.isLoggedIn() || s.serverUrl.isEmpty()) return;

        new Thread(() -> {
            try {
                JSONObject json = presenceApi.removeDevice(s.serverUrl, s.accessToken, deviceId);
                runOnUiThread(() -> Toast.makeText(
                        this, "Removed " + deviceName + " from list", Toast.LENGTH_SHORT
                ).show());
                applyPresenceJson(json, true);
            } catch (AuthApiClient.AuthException e) {
                runOnUiThread(() -> Toast.makeText(
                        this, "Remove failed: " + e.getMessage(), Toast.LENGTH_LONG
                ).show());
            }
        }, "vmic-dev-remove").start();
    }

    private void performDeviceBlockAction(String deviceId, String deviceName, boolean block) {
        final SecureTokenStore.State s = store.load();
        if (!s.isLoggedIn() || s.serverUrl.isEmpty()) return;

        new Thread(() -> {
            try {
                JSONObject json = presenceApi.setDeviceBlocked(s.serverUrl, s.accessToken, deviceId, block);
                runOnUiThread(() -> Toast.makeText(
                        this, (block ? "Blocked " : "Unblocked ") + deviceName, Toast.LENGTH_SHORT
                ).show());
                applyPresenceJson(json, true);
            } catch (AuthApiClient.AuthException e) {
                runOnUiThread(() -> Toast.makeText(
                        this, "Action failed: " + e.getMessage(), Toast.LENGTH_LONG
                ).show());
            }
        }, "vmic-dev-block").start();
    }

    private void fetchPresenceAsync() {
        final SecureTokenStore.State s = store.load();
        if (!s.isLoggedIn() || s.serverUrl.isEmpty()) return;

        new Thread(() -> {
            try {
                JSONObject json = presenceApi.getDevices(s.serverUrl, s.accessToken);
                applyPresenceJson(json, false);
            } catch (AuthApiClient.AuthException e) {
                if ("DEVICE_BLOCKED".equals(e.code)) {
                    runOnUiThread(() -> {
                        Toast.makeText(this, e.getMessage(), Toast.LENGTH_LONG).show();
                        logoutLocal();
                    });
                    return;
                }
                if (e.status == 401) {
                    try {
                        AuthApiClient.Session refreshed = presenceApi.refresh(
                                s.serverUrl, s.refreshToken, s.deviceId, s.deviceName
                        );
                        store.updateTokens(refreshed.accessToken, refreshed.refreshToken);
                        JSONObject json = presenceApi.getDevices(s.serverUrl, refreshed.accessToken);
                        applyPresenceJson(json, false);
                    } catch (AuthApiClient.AuthException re) {
                        if ("DEVICE_BLOCKED".equals(re.code)) {
                            runOnUiThread(() -> {
                                Toast.makeText(this, re.getMessage(), Toast.LENGTH_LONG).show();
                                logoutLocal();
                            });
                        }
                    }
                }
            }
        }, "vmic-presence").start();
    }

    private void applyPresenceJson(JSONObject obj, boolean forceUpdate) {
        final boolean anyLive = obj.optBoolean("streaming", false);
        JSONObject pub = obj.optJSONObject("publisher");
        final String pubName = pub != null ? pub.optString("deviceName", "") : "";
        final String pubPlatform = pub != null ? pub.optString("platform", "") : "";
        final String pubDeviceId = pub != null ? pub.optString("deviceId", "") : "";
        final int dCount = obj.optInt("desktopCount", 0);
        final int mCount = obj.optInt("mobileCount", 0);
        JSONArray allDevs = obj.optJSONArray("allDevices");
        final String allJson = allDevs != null ? allDevs.toString() : "[]";
        final String selfId = store != null ? store.load().deviceId : "";

        runOnUiThread(() -> {
            if (!activityVisible) return;
            // Ignore stale server presence pointing to THIS phone while stopped/cooling down
            boolean staleSelfLive = !isStreaming && anyLive
                    && ((selfId != null && selfId.equals(pubDeviceId))
                    || SystemClock.elapsedRealtime() < localStopCooldownUntilMs);
            boolean effectiveLive = !staleSelfLive && anyLive;
            String effectivePubName = staleSelfLive ? "" : pubName;
            String effectivePubPlatform = staleSelfLive ? "" : pubPlatform;
            String effectivePubDeviceId = staleSelfLive ? "" : pubDeviceId;

            if (!isStreaming) {
                remoteAnyStreaming = effectiveLive;
                remotePublisherName = effectivePubName;
                remotePublisherPlatform = effectivePubPlatform;
                remotePublisherDeviceId = effectivePubDeviceId;
                lastDesktopCount = dCount;
                renderStatusPill();
            }
            if (!isStreaming || forceUpdate) {
                renderDevicesList(mCount, dCount, allJson, effectiveLive, effectivePubName, effectivePubPlatform);
            }
        });
    }

    private void sendToService(int what) {
        if (serviceMessenger == null) return;
        Message msg = Message.obtain(null, what);
        msg.replyTo = clientMessenger;
        try {
            serviceMessenger.send(msg);
        } catch (RemoteException ignored) {
        }
    }

    private boolean hasMicPermission() {
        return ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
                == PackageManager.PERMISSION_GRANTED;
    }

    private boolean isBatteryOptimizationIgnored() {
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        return pm != null && pm.isIgnoringBatteryOptimizations(getPackageName());
    }

    @SuppressLint("BatteryLife")
    private void requestIgnoreBatteryOptimization() {
        if (isBatteryOptimizationIgnored()) {
            Toast.makeText(this, "Battery optimization is already disabled.", Toast.LENGTH_SHORT).show();
            return;
        }
        try {
            Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
            i.setData(Uri.parse("package:" + getPackageName()));
            startActivity(i);
        } catch (Exception e) {
            BatteryGuideDialog.showOemGuide(this);
        }
    }

    private void refreshSurvivalChecklist() {
        boolean micOk = hasMicPermission();
        boolean notifOk = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU
                || ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                == PackageManager.PERMISSION_GRANTED;
        boolean battOk = isBatteryOptimizationIgnored();

        String text = (micOk ? "✓  " : "✗  ") + "Microphone permission\n"
                + (notifOk ? "✓  " : "✗  ") + "Foreground notification permission\n"
                + (battOk ? "✓  " : "✗  ") + "Unrestricted battery (never sleep)\n"
                + "✓  Isolated :mic process + WakeLock + WifiLock";
        textSurvivalStatus.setText(text);
        btnBatteryFix.setText(battOk ? "Battery OK ✓" : "Disable Battery Kill");
        btnBatteryFix.setEnabled(!battOk);
    }

    private void logout() {
        if (isStreaming) stopMicService();
        SecureTokenStore.State s = store.load();
        new Thread(() -> new AuthApiClient().logout(s.serverUrl, s.refreshToken)).start();
        logoutLocal();
    }

    private void logoutLocal() {
        store.clearAuth();
        startActivity(new Intent(this, AuthActivity.class));
        finish();
    }
}
