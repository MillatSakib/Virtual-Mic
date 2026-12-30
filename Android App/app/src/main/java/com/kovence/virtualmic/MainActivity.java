package com.kovence.virtualmic;

import android.Manifest;
import android.annotation.SuppressLint;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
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
import android.text.Html;
import android.view.Gravity;
import android.view.View;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import androidx.appcompat.app.AlertDialog;

import org.json.JSONArray;
import org.json.JSONObject;

import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.annotation.NonNull;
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
import com.kovence.virtualmic.ui.AuthActivity;
import com.kovence.virtualmic.ui.BatteryGuideDialog;

import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends AppCompatActivity {
    private SecureTokenStore store;
    private SecureTokenStore.State accountState;

    private TextView textAccount;
    private TextView textStatusPill;
    private ImageButton btnMicToggle;
    private View viewLevelRing;
    private TextView textMicHint;
    private TextView textStats;
    private TextView textPcHeader;
    private TextView textStreamSource;
    private LinearLayout containerDevices;
    private TextView textSurvivalStatus;
    private SwitchMaterial switchVoiceProcessing;
    private SwitchMaterial switchHighRate;
    private MaterialButton btnBatteryFix;

    private boolean isStreaming = false;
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
        viewLevelRing = findViewById(R.id.view_level_ring);
        textMicHint = findViewById(R.id.text_mic_hint);
        textStats = findViewById(R.id.text_stats);
        textPcHeader = findViewById(R.id.text_pc_header);
        textStreamSource = findViewById(R.id.text_stream_source);
        containerDevices = findViewById(R.id.container_devices);
        textSurvivalStatus = findViewById(R.id.text_survival_status);
        switchVoiceProcessing = findViewById(R.id.switch_voice_processing);
        switchHighRate = findViewById(R.id.switch_high_rate);
        btnBatteryFix = findViewById(R.id.btn_battery_fix);

        textAccount.setText((accountState.displayName.isEmpty() ? accountState.email : accountState.displayName)
                + "  •  " + accountState.deviceName);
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
        updateMicVisuals(true, false, 0f, 0, "Starting microphone...");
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
        updateMicVisuals(false, false, 0f, 0, "Ready — Tap mic to start");
    }

    private void applyServiceState(Bundle b) {
        if (b == null) return;
        boolean streaming = b.getBoolean(ServiceIpc.KEY_STREAMING, false);
        boolean connected = b.getBoolean(ServiceIpc.KEY_CONNECTED, false);
        int desktopCount = b.getInt(ServiceIpc.KEY_DESKTOP_COUNT, 0);
        int mobileCount = b.getInt(ServiceIpc.KEY_MOBILE_COUNT, 0);
        String allDevicesJson = b.getString(ServiceIpc.KEY_ALL_DEVICES_JSON, "[]");
        boolean anyStreaming = b.getBoolean(ServiceIpc.KEY_ANY_STREAMING, streaming);
        String pubName = b.getString(ServiceIpc.KEY_PUBLISHER_NAME, "");
        String pubPlatform = b.getString(ServiceIpc.KEY_PUBLISHER_PLATFORM, "");
        int rttMs = b.getInt(ServiceIpc.KEY_RTT_MS, 0);
        float rms = b.getFloat(ServiceIpc.KEY_RMS, 0f);
        long elapsed = b.getLong(ServiceIpc.KEY_ELAPSED_SEC, 0L);
        String status = b.getString(ServiceIpc.KEY_STATUS_TEXT, "");
        String authExpired = b.getString(ServiceIpc.KEY_AUTH_EXPIRED, "");
        String deviceBlocked = b.getString(ServiceIpc.KEY_DEVICE_BLOCKED, "");

        isStreaming = streaming;
        updateMicVisuals(streaming, connected, rms, elapsed, status.isEmpty() ? "Ready" : status);
        textStats.setText(String.format("%02d:%02d  •  RTT %s",
                elapsed / 60, elapsed % 60, connected ? (rttMs + " ms") : "-- ms"));
        renderDevicesList(mobileCount, desktopCount, allDevicesJson, anyStreaming, pubName, pubPlatform);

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
            return; // Zero flicker & zero wasted layout inflation when state hasn't changed!
        }
        lastDevicesSignature = sig;

        textPcHeader.setText("Active Nodes & Devices (" + mobileCount + " Mobile" + (mobileCount == 1 ? "" : "s")
                + " • " + desktopCount + " PC" + (desktopCount == 1 ? "" : "s") + ")");

        if (anyStreaming && pubName != null && !pubName.isEmpty()) {
            String plat = (pubPlatform != null && !pubPlatform.isEmpty()) ? (" (" + pubPlatform + ")") : "";
            textStreamSource.setText("● Streaming from: " + pubName + plat);
            textStreamSource.setTextColor(ContextCompat.getColor(this, R.color.vm_green));
        } else {
            textStreamSource.setText("No active stream right now");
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
            empty.setTextColor(ContextCompat.getColor(this, R.color.vm_text_secondary));
            empty.setTextSize(13f);
            containerDevices.addView(empty);
            return;
        }

        final String selfId = store.load().deviceId;
        final float density = getResources().getDisplayMetrics().density;

        for (int i = 0; i < arr.length(); i++) {
            JSONObject d = arr.optJSONObject(i);
            if (d == null) continue;
            final String devId = d.optString("deviceId", "");
            final String devName = d.optString("deviceName", "Device");
            final String plat = d.optString("platform", "");
            final String role = d.optString("role", "desktop");
            final boolean online = d.optBoolean("online", false);
            final boolean devLive = d.optBoolean("streaming", false);
            final boolean blocked = d.optBoolean("blocked", false);
            final boolean isSelf = selfId != null && selfId.equals(devId);

            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(0, (int) (4 * density), 0, (int) (4 * density));

            String colorHex;
            String badge;
            if (blocked) {
                colorHex = "#EF4444";
                badge = "BLOCKED";
            } else if (devLive) {
                colorHex = "#22C55E";
                badge = "LIVE STREAMING";
            } else if (online) {
                colorHex = "mobile".equals(role) ? "#38BDF8" : "#60A5FA";
                badge = "Online";
            } else {
                colorHex = "#64748B";
                badge = "Offline";
            }

            String selfTag = isSelf ? " [This phone]" : "";
            String html = "<font color='" + colorHex + "'>●</font> <b>" + escapeHtml(devName) + "</b>"
                    + " <font color='#94A3B8'>(" + escapeHtml(plat + selfTag) + ")</font>"
                    + " — <font color='" + colorHex + "'><b>" + badge + "</b></font>";

            TextView tv = new TextView(this);
            tv.setText(Html.fromHtml(html, Html.FROM_HTML_MODE_LEGACY));
            tv.setTextColor(ContextCompat.getColor(this, R.color.vm_text_primary));
            tv.setTextSize(12.5f);
            LinearLayout.LayoutParams tvLp = new LinearLayout.LayoutParams(
                    0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f
            );
            row.addView(tv, tvLp);

            if (!isSelf && !devId.isEmpty()) {
                MaterialButton btn = new MaterialButton(this);
                btn.setText(blocked ? "Unblock" : "Block");
                btn.setAllCaps(false);
                btn.setTextSize(11f);
                btn.setInsetTop(0);
                btn.setInsetBottom(0);
                btn.setMinHeight(0);
                btn.setMinimumHeight(0);
                btn.setPadding((int) (10 * density), (int) (4 * density), (int) (10 * density), (int) (4 * density));
                btn.setBackgroundTintList(ContextCompat.getColorStateList(
                        this, blocked ? R.color.vm_green_dark : R.color.vm_red
                ));
                btn.setOnClickListener(v -> confirmToggleBlock(devId, devName, blocked));
                LinearLayout.LayoutParams btnLp = new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.WRAP_CONTENT, (int) (30 * density)
                );
                btnLp.setMarginStart((int) (8 * density));
                row.addView(btn, btnLp);
            }

            containerDevices.addView(row);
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
            if (activityVisible && (!isStreaming || forceUpdate)) {
                renderDevicesList(mCount, dCount, allJson, anyLive, pubName, pubPlatform);
            }
        });
    }

    private static String escapeHtml(String s) {
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }

    private void updateMicVisuals(boolean streaming, boolean connected, float rms, long elapsed, String status) {
        if (streaming) {
            btnMicToggle.setBackgroundResource(R.drawable.bg_mic_live);
            textMicHint.setText("Always ON in background • Tap to STOP");
            textStatusPill.setText((connected ? "● LIVE — " : "● ") + status);
            textStatusPill.setTextColor(ContextCompat.getColor(
                    this, connected ? R.color.vm_green : R.color.vm_amber));
            float scale = 1.0f + (Math.min(1f, rms) * 0.35f);
            viewLevelRing.setScaleX(scale);
            viewLevelRing.setScaleY(scale);
            viewLevelRing.setAlpha(0.25f + Math.min(1f, rms) * 0.75f);
        } else {
            btnMicToggle.setBackgroundResource(R.drawable.bg_mic_idle);
            textMicHint.setText("Tap once to keep mic ON continuously");
            textStatusPill.setText("● " + status);
            textStatusPill.setTextColor(ContextCompat.getColor(this, R.color.vm_text_primary));
            viewLevelRing.setAlpha(0f);
            viewLevelRing.setScaleX(1f);
            viewLevelRing.setScaleY(1f);
        }
        switchVoiceProcessing.setEnabled(!streaming);
        switchHighRate.setEnabled(!streaming);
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

        String text = (micOk ? "✓ " : "✗ ") + "Microphone permission\n"
                + (notifOk ? "✓ " : "✗ ") + "Notification permission (foreground alert)\n"
                + (battOk ? "✓ " : "✗ ") + "Battery optimization disabled (Unrestricted)\n"
                + "✓ Isolated :mic process + WakeLock + WifiLock enabled";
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
