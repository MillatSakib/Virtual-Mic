package com.kovence.virtualmic;

import android.Manifest;
import android.annotation.SuppressLint;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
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
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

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
    private boolean remoteAnyStreaming = false;
    private String remotePublisherName = "";
    private String remotePublisherPlatform = "";
    private int lastDesktopCount = 0;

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
        isStreaming = false;
        serviceConnected = false;
        remoteAnyStreaming = false;
        remotePublisherName = "";
        renderMicVisuals(0f, 0L, 0);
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

        isStreaming = streaming;
        serviceConnected = streaming && connected;
        lastDesktopCount = desktopCount;

        // Only update live stream source from service while actively streaming (avoids stale state on launch!)
        if (streaming) {
            remoteAnyStreaming = anyStreaming;
            remotePublisherName = pubName;
            remotePublisherPlatform = pubPlatform;
            renderDevicesList(mobileCount, desktopCount, allDevicesJson, anyStreaming, pubName, pubPlatform);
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
                text = "● LIVE • Streaming to " + lastDesktopCount + " PC" + (lastDesktopCount == 1 ? "" : "s");
                textColor = Color.parseColor("#6EE7B7");
                bgColor = Color.parseColor("#2210B981");
                strokeColor = Color.parseColor("#5510B981");
            } else {
                text = "● Mic Live • Waiting for PC";
                textColor = Color.parseColor("#7DD3FC");
                bgColor = Color.parseColor("#2238BDF8");
                strokeColor = Color.parseColor("#5538BDF8");
            }
        } else if (remoteAnyStreaming && remotePublisherName != null && !remotePublisherName.isEmpty()) {
            text = "● Live on " + remotePublisherName;
            textColor = Color.parseColor("#FCD34D");
            bgColor = Color.parseColor("#22F59E0B");
            strokeColor = Color.parseColor("#55F59E0B");
        } else {
            text = "● Ready";
            textColor = Color.parseColor("#CBD5E1");
            bgColor = Color.parseColor("#FF151F35");
            strokeColor = Color.parseColor("#FF253452");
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
            final boolean isSelf = selfId != null && selfId.equals(devId);

            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.HORIZONTAL);
            card.setGravity(Gravity.CENTER_VERTICAL);
            card.setBackgroundResource(R.drawable.bg_device_row);
            card.setPadding((int) (12 * d), (int) (10 * d), (int) (10 * d), (int) (10 * d));
            LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            );
            cardLp.bottomMargin = (int) (8 * d);
            card.setLayoutParams(cardLp);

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
            card.addView(dot);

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
            }

            TextView subTv = new TextView(this);
            String stateWord = blocked ? "Blocked from account" : (devLive ? "Streaming audio" : (online ? "Online" : "Offline"));
            String platNice = plat.isEmpty() ? role : (Character.toUpperCase(plat.charAt(0)) + plat.substring(1));
            subTv.setText(platNice + " • " + stateWord);
            subTv.setTextColor(ContextCompat.getColor(this, R.color.vm_text_muted));
            subTv.setTextSize(11.5f);

            infoCol.addView(titleRow);
            infoCol.addView(subTv);
            card.addView(infoCol, infoLp);

            if (!isSelf && !devId.isEmpty()) {
                MaterialButton btn = new MaterialButton(this);
                btn.setText(blocked ? "Unblock" : "Block");
                btn.setAllCaps(false);
                btn.setTextSize(11f);
                btn.setInsetTop(0);
                btn.setInsetBottom(0);
                btn.setMinHeight(0);
                btn.setMinimumHeight(0);
                btn.setCornerRadius((int) (8 * d));
                btn.setPadding((int) (12 * d), (int) (5 * d), (int) (12 * d), (int) (5 * d));
                btn.setBackgroundTintList(ContextCompat.getColorStateList(
                        this, blocked ? R.color.vm_green_dark : R.color.vm_red
                ));
                btn.setOnClickListener(v -> confirmToggleBlock(devId, devName, blocked));
                LinearLayout.LayoutParams btnLp = new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.WRAP_CONTENT, (int) (32 * d)
                );
                btnLp.setMarginStart((int) (8 * d));
                card.addView(btn, btnLp);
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
        final int dCount = obj.optInt("desktopCount", 0);
        final int mCount = obj.optInt("mobileCount", 0);
        JSONArray allDevs = obj.optJSONArray("allDevices");
        final String allJson = allDevs != null ? allDevs.toString() : "[]";

        runOnUiThread(() -> {
            if (!activityVisible) return;
            if (!isStreaming) {
                remoteAnyStreaming = anyLive;
                remotePublisherName = pubName;
                remotePublisherPlatform = pubPlatform;
                lastDesktopCount = dCount;
                renderStatusPill();
            }
            if (!isStreaming || forceUpdate) {
                renderDevicesList(mCount, dCount, allJson, anyLive, pubName, pubPlatform);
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
