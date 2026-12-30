package com.kovence.virtualmic;

import android.Manifest;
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
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import com.google.android.material.snackbar.Snackbar;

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

import com.google.android.material.button.MaterialButton;
import com.google.android.material.switchmaterial.SwitchMaterial;
import com.kovence.virtualmic.auth.AuthApiClient;
import com.kovence.virtualmic.auth.SecureTokenStore;
import com.kovence.virtualmic.service.MicStreamService;
import com.kovence.virtualmic.service.NotificationHelper;
import com.kovence.virtualmic.service.ServiceIpc;
import com.kovence.virtualmic.ui.AudioPulseView;
import com.kovence.virtualmic.ui.AuthActivity;
import com.kovence.virtualmic.ui.BatteryGuideDialog;

import org.json.JSONArray;
import org.json.JSONObject;

import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends AppCompatActivity {
    private SecureTokenStore store;
    private SecureTokenStore.State accountState;

    private TextView textAccount;
    private TextView textStatusPill;
    private ImageButton btnMicToggle;
    private AudioPulseView audioPulseView;
    private TextView textMicHint;
    private TextView textMetricTime;
    private TextView textMetricRtt;
    private TextView textPcHeader;
    private TextView textStreamSource;
    private LinearLayout containerDevices;
    private TextView textSurvivalStatus;
    private SwitchMaterial switchVoiceProcessing;
    private SwitchMaterial switchHighRate;
    private MaterialButton btnBatteryFix;

    // Single-source-of-truth UI state
    private boolean isStreaming = false;
    private boolean serviceConnected = false;
    private boolean lastConnToastState = false;
    private boolean remoteAnyStreaming = false;
    private String remotePublisherName = "";
    private String remotePublisherPlatform = "";
    private String remotePublisherDeviceId = "";
    private int lastDesktopCount = 0;
    private long localStopCooldownUntilMs = 0L;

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
            if (msg.what == ServiceIpc.MSG_STATE_UPDATE) {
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
            renderStatusPill();
            audioPulseView.setAudioState(false, false, 0f);
        }
    };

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

        textAccount = findViewById(R.id.text_account);
        textStatusPill = findViewById(R.id.text_status_pill);
        btnMicToggle = findViewById(R.id.btn_mic_toggle);
        audioPulseView = findViewById(R.id.audio_pulse_view);
        textMicHint = findViewById(R.id.text_mic_hint);
        textMetricTime = findViewById(R.id.text_metric_time);
        textMetricRtt = findViewById(R.id.text_metric_rtt);
        textPcHeader = findViewById(R.id.text_pc_header);
        textStreamSource = findViewById(R.id.text_stream_source);
        containerDevices = findViewById(R.id.container_devices);
        textSurvivalStatus = findViewById(R.id.text_survival_status);
        switchVoiceProcessing = findViewById(R.id.switch_voice_processing);
        switchHighRate = findViewById(R.id.switch_high_rate);
        btnBatteryFix = findViewById(R.id.btn_battery_fix);

        String who = accountState.displayName.isEmpty() ? accountState.email : accountState.displayName;
        textAccount.setText(who + "  •  " + accountState.deviceName);
        switchVoiceProcessing.setChecked(accountState.voiceProcessed);
        switchHighRate.setChecked(accountState.sampleRate == 48000);

        switchVoiceProcessing.setOnCheckedChangeListener((b, checked) -> {
            accountState.voiceProcessed = checked;
            store.save(accountState);
        });
        switchHighRate.setOnCheckedChangeListener((b, checked) -> {
            accountState.sampleRate = checked ? 48000 : 16000;
            store.save(accountState);
        });

        btnMicToggle.setOnClickListener(v -> toggleMic());
        btnBatteryFix.setOnClickListener(v -> requestIgnoreBatteryOptimization());
        findViewById(R.id.btn_oem_guide).setOnClickListener(v -> BatteryGuideDialog.showOemGuide(this));
        findViewById(R.id.btn_logout).setOnClickListener(v -> logout());

        // Start cleanly in Ready state until service/presence confirms live state
        renderStatusPill();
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
    }

    @Override
    protected void onStop() {
        activityVisible = false;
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
        renderMicVisuals(0f, 0L, 0);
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
        localStopCooldownUntilMs = android.os.SystemClock.elapsedRealtime() + 4500L;
        lastDevicesSignature = "";
        renderMicVisuals(0f, 0L, 0);
        if (wasLive) {
            showStatusToast("● Disconnected", false);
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

        // Only update live stream source from service while actively streaming (avoids stale state on launch/stop!)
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

        renderMicVisuals(rms, elapsed, rttMs);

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

    private void renderStatusPill() {
        String text;
        int textColor;
        int bgColor;
        int strokeColor;

        if (isStreaming) {
            if (!serviceConnected) {
                text = "● Connecting...";
                textColor = Color.parseColor("#FCD34D");
                bgColor = Color.parseColor("#22F59E0B");
                strokeColor = Color.parseColor("#55F59E0B");
            } else if (lastDesktopCount > 0) {
                text = "● Connected • Streaming";
                textColor = Color.parseColor("#6EE7B7");
                bgColor = Color.parseColor("#2210B981");
                strokeColor = Color.parseColor("#5510B981");
            } else {
                text = "● Connected • Waiting for PC";
                textColor = Color.parseColor("#7DD3FC");
                bgColor = Color.parseColor("#2238BDF8");
                strokeColor = Color.parseColor("#5538BDF8");
            }
        } else {
            String selfId = store != null ? store.load().deviceId : "";
            boolean otherPhoneLive = remoteAnyStreaming
                    && remotePublisherName != null && !remotePublisherName.isEmpty()
                    && (remotePublisherDeviceId == null || !remotePublisherDeviceId.equals(selfId));
            if (otherPhoneLive) {
                text = "● Let's Connect • Live on " + remotePublisherName;
                textColor = Color.parseColor("#FCD34D");
                bgColor = Color.parseColor("#22F59E0B");
                strokeColor = Color.parseColor("#55F59E0B");
            } else {
                text = "● Let's Connect";
                textColor = Color.parseColor("#CBD5E1");
                bgColor = Color.parseColor("#FF151F35");
                strokeColor = Color.parseColor("#FF253452");
            }
        }

        GradientDrawable pillBg = new GradientDrawable();
        pillBg.setShape(GradientDrawable.RECTANGLE);
        pillBg.setCornerRadius(999f);
        pillBg.setColor(bgColor);
        pillBg.setStroke(Math.max(1, (int) getResources().getDisplayMetrics().density), strokeColor);

        textStatusPill.setBackground(pillBg);
        textStatusPill.setText(text);
        textStatusPill.setTextColor(textColor);
    }

    private void renderMicVisuals(float rms, long elapsedSec, int rttMs) {
        renderStatusPill();
        audioPulseView.setAudioState(isStreaming, serviceConnected, rms);

        if (isStreaming) {
            btnMicToggle.setBackgroundResource(R.drawable.bg_mic_live);
            textMicHint.setText("Streaming continuously in background • Tap to stop");
            textMetricTime.setText(String.format("%02d:%02d", elapsedSec / 60, elapsedSec % 60));
            textMetricRtt.setText(serviceConnected ? (rttMs + " ms") : "-- ms");
        } else {
            btnMicToggle.setBackgroundResource(R.drawable.bg_mic_idle);
            textMicHint.setText("Tap to keep microphone live in background");
            textMetricTime.setText("00:00");
            textMetricRtt.setText("-- ms");
        }

        switchVoiceProcessing.setEnabled(!isStreaming);
        switchHighRate.setEnabled(!isStreaming);
    }

    private TextView makeBadge(String label, int textColor, int bgColor, int strokeColor) {
        float d = getResources().getDisplayMetrics().density;
        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextSize(10f);
        tv.setTypeface(null, Typeface.BOLD);
        tv.setTextColor(textColor);
        tv.setPadding((int) (7 * d), (int) (2 * d), (int) (7 * d), (int) (2 * d));
        GradientDrawable bg = new GradientDrawable();
        bg.setCornerRadius(999f);
        bg.setColor(bgColor);
        bg.setStroke(Math.max(1, (int) (0.8f * d)), strokeColor);
        tv.setBackground(bg);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        );
        lp.setMarginStart((int) (6 * d));
        tv.setLayoutParams(lp);
        return tv;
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
            textStreamSource.setTextColor(ContextCompat.getColor(this, R.color.vm_green));
        } else {
            textStreamSource.setText("No active stream");
            textStreamSource.setTextColor(ContextCompat.getColor(this, R.color.vm_text_secondary));
        }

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
            empty.setTextSize(12.5f);
            containerDevices.addView(empty);
            return;
        }

        final String selfId = store.load().deviceId;
        final float d = getResources().getDisplayMetrics().density;

        // Sort current device ("You") first for immediate visual clarity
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

        for (JSONObject dev : sorted) {
            final String devId = dev.optString("deviceId", "");
            final String devName = dev.optString("deviceName", "Device");
            final String plat = dev.optString("platform", "");
            final String role = dev.optString("role", "desktop");
            final boolean online = dev.optBoolean("online", false);
            final boolean devLive = dev.optBoolean("streaming", false);
            final boolean blocked = dev.optBoolean("blocked", false);
            final boolean micAllowed = dev.optBoolean("micAllowed", true);
            final boolean isSelf = selfId != null && selfId.equals(devId);

            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.VERTICAL);
            card.setBackgroundResource(R.drawable.bg_device_row);
            card.setPadding((int) (12 * d), (int) (10 * d), (int) (12 * d), (int) (10 * d));
            LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            );
            cardLp.bottomMargin = (int) (8 * d);
            card.setLayoutParams(cardLp);

            LinearLayout topRow = new LinearLayout(this);
            topRow.setOrientation(LinearLayout.HORIZONTAL);
            topRow.setGravity(Gravity.CENTER_VERTICAL);

            // Colored status dot
            TextView dot = new TextView(this);
            dot.setText("●");
            dot.setTextSize(12f);
            int dotColor;
            if (blocked) dotColor = Color.parseColor("#EF4444");
            else if (devLive) dotColor = Color.parseColor("#10B981");
            else if (online) dotColor = Color.parseColor("mobile".equals(role) ? "#38BDF8" : "#60A5FA");
            else dotColor = Color.parseColor("#475569");
            dot.setTextColor(dotColor);
            dot.setPadding(0, 0, (int) (10 * d), 0);
            topRow.addView(dot);

            // Name + badges + subtitle column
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
            titleRow.addView(nameTv);

            if (isSelf) {
                titleRow.addView(makeBadge("You", Color.parseColor("#7DD3FC"), Color.parseColor("#2238BDF8"), Color.parseColor("#5538BDF8")));
            }
            if (blocked) {
                titleRow.addView(makeBadge("Blocked", Color.parseColor("#FCA5A5"), Color.parseColor("#22EF4444"), Color.parseColor("#55EF4444")));
            } else if (devLive) {
                titleRow.addView(makeBadge("LIVE", Color.parseColor("#6EE7B7"), Color.parseColor("#2210B981"), Color.parseColor("#5510B981")));
            } else if ("desktop".equals(role) && !micAllowed) {
                titleRow.addView(makeBadge("Mic OFF", Color.parseColor("#FCD34D"), Color.parseColor("#22F59E0B"), Color.parseColor("#55F59E0B")));
            }

            TextView subTv = new TextView(this);
            String stateWord;
            if (blocked) {
                stateWord = "Blocked from account";
            } else if (devLive) {
                stateWord = "Streaming audio";
            } else if ("desktop".equals(role) && online) {
                stateWord = micAllowed ? "Online • Listening enabled" : "Online • Mic paused";
            } else {
                stateWord = online ? "Online" : "Offline";
            }
            String platNice = plat.isEmpty() ? role : (Character.toUpperCase(plat.charAt(0)) + plat.substring(1));
            subTv.setText(platNice + " • " + stateWord);
            subTv.setTextColor(ContextCompat.getColor(this, R.color.vm_text_muted));
            subTv.setTextSize(11.5f);

            infoCol.addView(titleRow);
            infoCol.addView(subTv);
            topRow.addView(infoCol, infoLp);
            card.addView(topRow);

            if (!isSelf && !devId.isEmpty()) {
                LinearLayout actionsRow = new LinearLayout(this);
                actionsRow.setOrientation(LinearLayout.HORIZONTAL);
                actionsRow.setGravity(Gravity.END | Gravity.CENTER_VERTICAL);
                LinearLayout.LayoutParams actionsLp = new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
                );
                actionsLp.topMargin = (int) (8 * d);
                actionsRow.setLayoutParams(actionsLp);

                if ("desktop".equals(role) && !blocked) {
                    MaterialButton micBtn = new MaterialButton(this);
                    micBtn.setText(micAllowed ? "Mic ON" : "Mic OFF");
                    micBtn.setAllCaps(false);
                    micBtn.setTextSize(11.5f);
                    micBtn.setTypeface(null, Typeface.BOLD);
                    micBtn.setTextColor(Color.WHITE);
                    micBtn.setInsetTop(0);
                    micBtn.setInsetBottom(0);
                    micBtn.setMinWidth(0);
                    micBtn.setMinimumWidth(0);
                    micBtn.setMinHeight(0);
                    micBtn.setMinimumHeight(0);
                    micBtn.setCornerRadius((int) (8 * d));
                    micBtn.setPadding((int) (12 * d), (int) (4 * d), (int) (12 * d), (int) (4 * d));
                    micBtn.setBackgroundTintList(ColorStateList.valueOf(
                            Color.parseColor(micAllowed ? "#059669" : "#B45309")
                    ));
                    micBtn.setStrokeColor(ColorStateList.valueOf(
                            Color.parseColor(micAllowed ? "#10B981" : "#F59E0B")
                    ));
                    micBtn.setStrokeWidth(Math.max(1, (int) (0.8f * d)));
                    micBtn.setOnClickListener(v -> performDeviceMicAccessAction(devId, devName, !micAllowed));
                    LinearLayout.LayoutParams micLp = new LinearLayout.LayoutParams(
                            LinearLayout.LayoutParams.WRAP_CONTENT, (int) (32 * d)
                    );
                    micLp.setMarginEnd((int) (8 * d));
                    actionsRow.addView(micBtn, micLp);
                }

                if (!online) {
                    MaterialButton removeBtn = new MaterialButton(this);
                    removeBtn.setText("Remove");
                    removeBtn.setAllCaps(false);
                    removeBtn.setTextSize(11.5f);
                    removeBtn.setTypeface(null, Typeface.BOLD);
                    removeBtn.setInsetTop(0);
                    removeBtn.setInsetBottom(0);
                    removeBtn.setMinWidth(0);
                    removeBtn.setMinimumWidth(0);
                    removeBtn.setMinHeight(0);
                    removeBtn.setMinimumHeight(0);
                    removeBtn.setCornerRadius((int) (8 * d));
                    removeBtn.setPadding((int) (14 * d), (int) (4 * d), (int) (14 * d), (int) (4 * d));
                    removeBtn.setTextColor(Color.parseColor("#E2E8F0"));
                    removeBtn.setBackgroundTintList(ColorStateList.valueOf(Color.parseColor("#1E293B")));
                    removeBtn.setStrokeColor(ColorStateList.valueOf(Color.parseColor("#475569")));
                    removeBtn.setStrokeWidth(Math.max(1, (int) d));
                    removeBtn.setOnClickListener(v -> confirmRemoveDevice(devId, devName, blocked));
                    LinearLayout.LayoutParams rmLp = new LinearLayout.LayoutParams(
                            LinearLayout.LayoutParams.WRAP_CONTENT, (int) (32 * d)
                    );
                    rmLp.setMarginEnd((int) (8 * d));
                    actionsRow.addView(removeBtn, rmLp);
                }

                MaterialButton btn = new MaterialButton(this);
                btn.setText(blocked ? "Unblock" : "Block");
                btn.setAllCaps(false);
                btn.setTextSize(11.5f);
                btn.setTypeface(null, Typeface.BOLD);
                btn.setTextColor(Color.WHITE);
                btn.setInsetTop(0);
                btn.setInsetBottom(0);
                btn.setMinWidth(0);
                btn.setMinimumWidth(0);
                btn.setMinHeight(0);
                btn.setMinimumHeight(0);
                btn.setCornerRadius((int) (8 * d));
                btn.setPadding((int) (14 * d), (int) (4 * d), (int) (14 * d), (int) (4 * d));
                btn.setBackgroundTintList(ColorStateList.valueOf(
                        Color.parseColor(blocked ? "#059669" : "#DC2626")
                ));
                btn.setStrokeColor(ColorStateList.valueOf(
                        Color.parseColor(blocked ? "#10B981" : "#EF4444")
                ));
                btn.setStrokeWidth(Math.max(1, (int) (0.8f * d)));
                btn.setOnClickListener(v -> confirmToggleBlock(devId, devName, blocked));
                LinearLayout.LayoutParams btnLp = new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.WRAP_CONTENT, (int) (32 * d)
                );
                actionsRow.addView(btn, btnLp);
                card.addView(actionsRow);
            }

            containerDevices.addView(card);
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
                Color.parseColor(isConnectedState ? "#FF10B981" : "#FFF59E0B")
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
            tv.setTextColor(Color.parseColor(isConnectedState ? "#A7F3D0" : "#FDE68A"));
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
                    || android.os.SystemClock.elapsedRealtime() < localStopCooldownUntilMs);
            boolean effectiveLive = staleSelfLive ? false : anyLive;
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
