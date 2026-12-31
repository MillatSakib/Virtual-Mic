package com.kovence.virtualmic.service;

import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.AudioManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkRequest;
import android.net.wifi.WifiManager;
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
import android.util.Log;

import androidx.annotation.NonNull;
import androidx.annotation.Nullable;

import com.kovence.virtualmic.audio.AudioCaptureEngine;
import com.kovence.virtualmic.auth.SecureTokenStore;
import com.kovence.virtualmic.network.SocketStreamClient;

import java.lang.ref.WeakReference;
import java.util.concurrent.CopyOnWriteArrayList;

/**
 * Maximum-resilience Foreground Service running in its own lightweight isolated process (:mic).
 *
 * Survival techniques applied:
 * - foregroundServiceType="microphone" (highest standard app priority for live audio)
 * - android:process=":mic" (zero UI/View memory overhead -> lower PSS -> survives LMK longest)
 * - START_STICKY + stopWithTask="false" + onTaskRemoved() override
 * - PARTIAL_WAKE_LOCK (CPU stays alive when screen is off)
 * - WifiLock (WIFI_MODE_FULL_LOW_LATENCY on API 29+, HIGH_PERF fallback)
 * - NetworkCallback immediate reconnect on Wi-Fi <-> Mobile Data transitions
 * - AudioFocus awareness (mutes cleanly during phone calls instead of dying)
 * - onTrimMemory() safe shedding of non-essential references
 * - Recovery notification if OS kills the process under extreme RAM starvation
 */
public final class MicStreamService extends Service {
    private static final String TAG = "MicStreamService";

    private SecureTokenStore store;
    private AudioCaptureEngine captureEngine;
    private SocketStreamClient socketClient;
    private PowerManager.WakeLock wakeLock;
    private WifiManager.WifiLock wifiLock;
    private ConnectivityManager connectivityManager;
    private ConnectivityManager.NetworkCallback networkCallback;
    private volatile boolean initialNetworkSeen = false;
    private volatile long activeNetworkHandle = -1L;
    private AudioManager audioManager;
    private AudioManager.OnAudioFocusChangeListener focusListener;

    private final CopyOnWriteArrayList<Messenger> clients = new CopyOnWriteArrayList<>();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private Messenger serviceMessenger;

    private volatile boolean streaming = false;
    private volatile boolean socketConnected = false;
    private volatile boolean userStopped = false;
    private volatile int desktopCount = 0;
    private volatile int mobileCount = 0;
    private volatile String desktopSummary = "";
    private volatile String mobileSummary = "";
    private volatile String allDevicesJson = "[]";
    private volatile boolean anyStreaming = false;
    private volatile String publisherName = "";
    private volatile String publisherPlatform = "";
    private volatile String currentDeviceName = "";
    private volatile int rttMs = 0;
    private volatile float lastRms = 0f;
    private volatile String statusText = "Ready";
    private volatile String authExpiredMessage = "";
    private volatile String deviceBlockedMessage = "";
    private long startElapsedRealtime = 0L;
    private long lastUiPushMs = 0L;
    private long lastNotifUpdateMs = 0L;
    private String lastNotifKey = "";

    private final Runnable tickerRunnable = new Runnable() {
        @Override
        public void run() {
            if (!streaming) return;
            // Throttle notification Binder updates to every 5s unless state changes (saves battery!)
            if (SystemClock.elapsedRealtime() - lastNotifUpdateMs >= 5000L) {
                updateNotification();
            }
            if (!clients.isEmpty()) {
                pushStateToClients();
                mainHandler.postDelayed(this, 1000);
            } else {
                // Sleep 5x longer when UI isn't bound (screen off) to save battery
                mainHandler.postDelayed(this, 5000);
            }
        }
    };

    private static final class IncomingHandler extends Handler {
        private final WeakReference<MicStreamService> ref;

        IncomingHandler(MicStreamService service) {
            super(Looper.getMainLooper());
            this.ref = new WeakReference<>(service);
        }

        @Override
        public void handleMessage(@NonNull Message msg) {
            MicStreamService svc = ref.get();
            if (svc == null) return;
            switch (msg.what) {
                case ServiceIpc.MSG_REGISTER_CLIENT:
                    if (msg.replyTo != null && !svc.clients.contains(msg.replyTo)) {
                        svc.clients.add(msg.replyTo);
                    }
                    svc.pushStateToClients();
                    break;
                case ServiceIpc.MSG_UNREGISTER_CLIENT:
                    if (msg.replyTo != null) {
                        svc.clients.remove(msg.replyTo);
                    }
                    break;
                case ServiceIpc.MSG_REQUEST_STOP:
                    svc.stopStreamingAndSelf("user");
                    break;
                default:
                    super.handleMessage(msg);
            }
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        store = new SecureTokenStore(this);
        serviceMessenger = new Messenger(new IncomingHandler(this));
        NotificationHelper.ensureChannels(this);
    }

    @Nullable
    @Override
    public IBinder onBind(Intent intent) {
        return serviceMessenger.getBinder();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : null;

        if (ServiceIpc.ACTION_STOP.equals(action)) {
            stopStreamingAndSelf("user");
            return START_NOT_STICKY;
        }

        NotificationHelper.cancelRecoveryNotification(this);

        // Must enter foreground immediately before doing heavy work
        if (!enterForegroundSafely("Starting microphone...", "Preparing stream...")) {
            stopSelf();
            return START_NOT_STICKY;
        }

        SecureTokenStore.State persisted = store.load();
        String serverUrl = persisted.serverUrl;
        String accessToken = persisted.accessToken;
        String refreshToken = persisted.refreshToken;
        String deviceId = persisted.deviceId;
        String deviceName = persisted.deviceName;
        int sampleRate = persisted.sampleRate;
        boolean voiceProcessed = persisted.voiceProcessed;

        if (intent != null && ServiceIpc.ACTION_START.equals(action)) {
            if (intent.hasExtra(ServiceIpc.EXTRA_SERVER_URL)) {
                serverUrl = intent.getStringExtra(ServiceIpc.EXTRA_SERVER_URL);
            }
            if (intent.hasExtra(ServiceIpc.EXTRA_ACCESS_TOKEN)) {
                accessToken = intent.getStringExtra(ServiceIpc.EXTRA_ACCESS_TOKEN);
            }
            if (intent.hasExtra(ServiceIpc.EXTRA_REFRESH_TOKEN)) {
                refreshToken = intent.getStringExtra(ServiceIpc.EXTRA_REFRESH_TOKEN);
            }
            if (intent.hasExtra(ServiceIpc.EXTRA_DEVICE_ID)) {
                deviceId = intent.getStringExtra(ServiceIpc.EXTRA_DEVICE_ID);
            }
            if (intent.hasExtra(ServiceIpc.EXTRA_DEVICE_NAME)) {
                deviceName = intent.getStringExtra(ServiceIpc.EXTRA_DEVICE_NAME);
            }
            sampleRate = intent.getIntExtra(ServiceIpc.EXTRA_SAMPLE_RATE, sampleRate);
            voiceProcessed = intent.getBooleanExtra(ServiceIpc.EXTRA_VOICE_PROCESSED, voiceProcessed);
        } else if (!persisted.streamingDesired || !persisted.isLoggedIn()) {
            // Sticky restart after user already stopped or logged out
            stopSelf();
            return START_NOT_STICKY;
        }

        if (accessToken == null || accessToken.isEmpty() || serverUrl == null || serverUrl.isEmpty()) {
            NotificationHelper.showRecoveryNotification(this, "Sign in again to resume.");
            stopSelf();
            return START_NOT_STICKY;
        }

        userStopped = false;
        authExpiredMessage = "";
        deviceBlockedMessage = "";
        store.updateStreamingDesired(true);

        if (!streaming) {
            startPipeline(serverUrl, accessToken, refreshToken, deviceId, deviceName, sampleRate, voiceProcessed);
        }

        return START_STICKY;
    }

    private boolean enterForegroundSafely(String title, String content) {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                        NotificationHelper.NOTIF_ID_LIVE,
                        NotificationHelper.buildLiveNotification(this, title, content),
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
                );
            } else {
                startForeground(
                        NotificationHelper.NOTIF_ID_LIVE,
                        NotificationHelper.buildLiveNotification(this, title, content)
                );
            }
            return true;
        } catch (Exception e) {
            Log.e(TAG, "Cannot start microphone foreground service", e);
            NotificationHelper.showRecoveryNotification(this, "Android blocked background mic start.");
            return false;
        }
    }

    private void startPipeline(
            String serverUrl,
            String accessToken,
            String refreshToken,
            String deviceId,
            String deviceName,
            int sampleRate,
            boolean voiceProcessed
    ) {
        acquireLocks();
        registerNetworkCallback();
        registerAudioFocus();

        streaming = true;
        currentDeviceName = deviceName;
        publisherName = deviceName;
        publisherPlatform = "android";
        anyStreaming = true;
        startElapsedRealtime = SystemClock.elapsedRealtime();
        statusText = "Connecting to server...";

        socketClient = new SocketStreamClient(
                serverUrl,
                accessToken,
                refreshToken,
                deviceId,
                deviceName,
                sampleRate,
                voiceProcessed,
                new SocketStreamClient.Listener() {
                    @Override
                    public void onConnected(boolean connected) {
                        socketConnected = connected;
                        statusText = connected ? "Live — Streaming" : "Reconnecting...";
                        updateNotification();
                        pushStateToClients();
                    }

                    @Override
                    public void onStreamState(
                            int dCount,
                            int mCount,
                            String dSummary,
                            String mSummary,
                            String allDevsJson,
                            boolean isAnyLive,
                            String pubName,
                            String pubPlatform
                    ) {
                        desktopCount = dCount;
                        mobileCount = mCount;
                        desktopSummary = dSummary;
                        mobileSummary = mSummary;
                        allDevicesJson = allDevsJson != null ? allDevsJson : "[]";
                        anyStreaming = isAnyLive;
                        publisherName = pubName;
                        publisherPlatform = pubPlatform;
                        updateNotification();
                        pushStateToClients();
                    }

                    @Override
                    public void onRttMs(int rtt) {
                        rttMs = rtt;
                    }

                    @Override
                    public void onTakeover(String newDeviceName) {
                        statusText = "Paused — active on " + newDeviceName;
                        stopStreamingAndSelf("takeover");
                    }

                    @Override
                    public void onTokensRefreshed(String newAccess, String newRefresh) {
                        store.updateTokens(newAccess, newRefresh);
                    }

                    @Override
                    public void onAuthExpired(String message) {
                        authExpiredMessage = message;
                        statusText = message;
                        pushStateToClients();
                        stopStreamingAndSelf("auth_expired");
                    }

                    @Override
                    public void onDeviceBlocked(String message) {
                        deviceBlockedMessage = message;
                        statusText = message;
                        store.clearAuth();
                        pushStateToClients();
                        NotificationHelper.showRecoveryNotification(MicStreamService.this, message);
                        stopStreamingAndSelf("blocked");
                    }
                }
        );
        socketClient.connectAndPublish();

        captureEngine = new AudioCaptureEngine(sampleRate, voiceProcessed, new AudioCaptureEngine.Listener() {
            @Override
            public void onAudioFrame(byte[] frame, float rmsLevel) {
                lastRms = rmsLevel;
                SocketStreamClient sc = socketClient;
                if (sc != null) {
                    sc.emitAudioFrame(frame);
                }
                long now = SystemClock.uptimeMillis();
                if (now - lastUiPushMs >= 33 && !clients.isEmpty()) {
                    lastUiPushMs = now;
                    pushRmsToClients();
                }
            }

            @Override
            public void onError(String message) {
                statusText = message;
                pushStateToClients();
                updateNotification();
            }
        });
        captureEngine.start();

        mainHandler.removeCallbacks(tickerRunnable);
        mainHandler.postDelayed(tickerRunnable, 1000);
        updateNotification();
        pushStateToClients();
    }

    private void stopStreamingAndSelf(String reason) {
        userStopped = true;
        streaming = false;
        socketConnected = false;
        anyStreaming = false;
        publisherName = "";
        publisherPlatform = "";
        statusText = "Ready";
        lastRms = 0f;
        startElapsedRealtime = 0L;
        lastNotifKey = "";
        store.updateStreamingDesired(false);
        mainHandler.removeCallbacks(tickerRunnable);

        if (captureEngine != null) {
            captureEngine.stop();
            captureEngine = null;
        }
        if (socketClient != null) {
            socketClient.disconnect(reason);
            socketClient = null;
        }
        unregisterAudioFocus();
        unregisterNetworkCallback();
        releaseLocks();

        pushStateToClients();
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        // Intentionally do NOT stop streaming when the user swipes the app away from Recents.
        Log.i(TAG, "Task removed from Recents — keeping :mic foreground service alive");
        super.onTaskRemoved(rootIntent);
    }

    @Override
    public void onTrimMemory(int level) {
        super.onTrimMemory(level);
        // Shed non-essential UI client references if RAM gets critical; audio & socket remain untouched.
        if (level >= TRIM_MEMORY_RUNNING_CRITICAL) {
            Log.w(TAG, "Low memory trim level=" + level + " — keeping minimal :mic footprint");
            desktopSummary = "";
        }
    }

    @Override
    public void onTimeout(int startId, int fgsType) {
        Log.w(TAG, "FGS timeout received for type=" + fgsType);
        NotificationHelper.showRecoveryNotification(this, "System timed out the mic service.");
        stopStreamingAndSelf("timeout");
    }

    @Override
    public void onDestroy() {
        mainHandler.removeCallbacks(tickerRunnable);
        boolean unexpectedKill = streaming && !userStopped;
        if (captureEngine != null) {
            captureEngine.stop();
            captureEngine = null;
        }
        if (socketClient != null) {
            socketClient.disconnect("destroy");
            socketClient = null;
        }
        unregisterAudioFocus();
        unregisterNetworkCallback();
        releaseLocks();

        if (unexpectedKill) {
            NotificationHelper.showRecoveryNotification(this, "System stopped the mic due to low memory.");
        }
        super.onDestroy();
    }

    private void acquireLocks() {
        try {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null && wakeLock == null) {
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "VirtualMic::StreamCpuLock");
                wakeLock.setReferenceCounted(false);
                wakeLock.acquire();
            }
        } catch (Exception e) {
            Log.w(TAG, "WakeLock failed: " + e.getMessage());
        }

        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wm != null && wifiLock == null) {
                int mode = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
                        ? WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                        : WifiManager.WIFI_MODE_FULL_HIGH_PERF;
                wifiLock = wm.createWifiLock(mode, "VirtualMic::StreamWifiLock");
                wifiLock.setReferenceCounted(false);
                wifiLock.acquire();
            }
        } catch (Exception e) {
            Log.w(TAG, "WifiLock failed: " + e.getMessage());
        }
    }

    private void releaseLocks() {
        if (wakeLock != null) {
            try {
                if (wakeLock.isHeld()) wakeLock.release();
            } catch (Exception ignored) {
            }
            wakeLock = null;
        }
        if (wifiLock != null) {
            try {
                if (wifiLock.isHeld()) wifiLock.release();
            } catch (Exception ignored) {
            }
            wifiLock = null;
        }
    }

    private void registerNetworkCallback() {
        try {
            connectivityManager = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
            if (connectivityManager == null) return;
            initialNetworkSeen = false;
            activeNetworkHandle = -1L;
            networkCallback = new ConnectivityManager.NetworkCallback() {
                @Override
                public void onAvailable(@NonNull Network network) {
                    long handle = network.getNetworkHandle();
                    if (!initialNetworkSeen) {
                        initialNetworkSeen = true;
                        activeNetworkHandle = handle;
                        return;
                    }
                    if (handle != activeNetworkHandle) {
                        activeNetworkHandle = handle;
                        SocketStreamClient sc = socketClient;
                        if (streaming && sc != null) {
                            sc.forceReconnect("network_switch");
                        }
                    }
                }

                @Override
                public void onLost(@NonNull Network network) {
                    if (network.getNetworkHandle() == activeNetworkHandle) {
                        activeNetworkHandle = -1L;
                        SocketStreamClient sc = socketClient;
                        if (streaming && sc != null) {
                            sc.onNetworkLost();
                        }
                    }
                }
            };
            connectivityManager.registerDefaultNetworkCallback(networkCallback);
        } catch (Exception e) {
            Log.w(TAG, "NetworkCallback skipped: " + e.getMessage());
        }
    }

    private void unregisterNetworkCallback() {
        if (connectivityManager != null && networkCallback != null) {
            try {
                connectivityManager.unregisterNetworkCallback(networkCallback);
            } catch (Exception ignored) {
            }
        }
        networkCallback = null;
        initialNetworkSeen = false;
        activeNetworkHandle = -1L;
    }

    private void registerAudioFocus() {
        audioManager = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        if (audioManager == null) return;
        focusListener = focusChange -> {
            AudioCaptureEngine eng = captureEngine;
            if (eng == null) return;
            if (focusChange == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT
                    || focusChange == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK) {
                // Mute cleanly during phone calls without shutting down the mic service
                eng.setMuted(true);
                statusText = "Muted during call / audio focus loss";
                pushStateToClients();
            } else if (focusChange == AudioManager.AUDIOFOCUS_GAIN) {
                eng.setMuted(false);
                statusText = socketConnected ? "Live — Streaming" : "Reconnecting...";
                pushStateToClients();
            }
        };
        try {
            audioManager.requestAudioFocus(
                    focusListener,
                    AudioManager.STREAM_VOICE_CALL,
                    AudioManager.AUDIOFOCUS_GAIN
            );
        } catch (Exception ignored) {
        }
    }

    private void unregisterAudioFocus() {
        if (audioManager != null && focusListener != null) {
            try {
                audioManager.abandonAudioFocus(focusListener);
            } catch (Exception ignored) {
            }
        }
        focusListener = null;
    }

    private long elapsedSeconds() {
        if (!streaming || startElapsedRealtime == 0L) return 0L;
        return Math.max(0L, (SystemClock.elapsedRealtime() - startElapsedRealtime) / 1000L);
    }

    private void updateNotification() {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm == null) return;
        long sec = elapsedSeconds();
        String timeStr = String.format("%02d:%02d", sec / 60, sec % 60);
        String who = publisherName.isEmpty() ? currentDeviceName : publisherName;
        String key = socketConnected + "|" + who + "|" + desktopCount;
        long now = SystemClock.elapsedRealtime();
        if (key.equals(lastNotifKey) && now - lastNotifUpdateMs < 4800L) {
            return;
        }
        lastNotifKey = key;
        lastNotifUpdateMs = now;
        String title = socketConnected
                ? "Virtual Mic LIVE (" + who + ") • " + timeStr
                : "Virtual Mic Reconnecting • " + timeStr;
        String content = desktopCount > 0
                ? "Streaming to " + desktopCount + " PC" + (desktopCount == 1 ? "" : "s")
                : "Waiting for PC to sign in with same account";
        nm.notify(
                NotificationHelper.NOTIF_ID_LIVE,
                NotificationHelper.buildLiveNotification(this, title, content)
        );
    }

    private void pushRmsToClients() {
        if (clients.isEmpty()) return;
        int rmsBits = Float.floatToRawIntBits(lastRms);
        int currentRtt = rttMs;
        for (Messenger client : clients) {
            Message msg = Message.obtain(null, ServiceIpc.MSG_RMS_UPDATE, rmsBits, currentRtt);
            try {
                client.send(msg);
            } catch (RemoteException dead) {
                clients.remove(client);
            }
        }
    }

    private void pushStateToClients() {
        if (clients.isEmpty()) return;
        Bundle b = new Bundle();
        b.putBoolean(ServiceIpc.KEY_STREAMING, streaming);
        b.putBoolean(ServiceIpc.KEY_CONNECTED, socketConnected);
        b.putInt(ServiceIpc.KEY_DESKTOP_COUNT, desktopCount);
        b.putInt(ServiceIpc.KEY_MOBILE_COUNT, mobileCount);
        b.putString(ServiceIpc.KEY_DESKTOP_SUMMARY, desktopSummary);
        b.putString(ServiceIpc.KEY_MOBILE_SUMMARY, mobileSummary);
        b.putString(ServiceIpc.KEY_ALL_DEVICES_JSON, allDevicesJson);
        b.putBoolean(ServiceIpc.KEY_ANY_STREAMING, anyStreaming);
        b.putString(ServiceIpc.KEY_PUBLISHER_NAME, publisherName);
        b.putString(ServiceIpc.KEY_PUBLISHER_PLATFORM, publisherPlatform);
        b.putInt(ServiceIpc.KEY_RTT_MS, rttMs);
        b.putFloat(ServiceIpc.KEY_RMS, lastRms);
        b.putLong(ServiceIpc.KEY_ELAPSED_SEC, elapsedSeconds());
        b.putString(ServiceIpc.KEY_STATUS_TEXT, statusText);
        b.putString(ServiceIpc.KEY_AUTH_EXPIRED, authExpiredMessage);
        b.putString(ServiceIpc.KEY_DEVICE_BLOCKED, deviceBlockedMessage);

        for (Messenger client : clients) {
            Message msg = Message.obtain(null, ServiceIpc.MSG_STATE_UPDATE);
            msg.setData(b);
            try {
                client.send(msg);
            } catch (RemoteException dead) {
                clients.remove(client);
            }
        }
    }
}
