package com.kovence.virtualmic.network;

import android.util.Log;

import com.kovence.virtualmic.audio.AudioFrameProtocol;
import com.kovence.virtualmic.auth.AuthApiClient;

import org.json.JSONArray;
import org.json.JSONObject;

import java.net.URISyntaxException;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import io.socket.client.IO;
import io.socket.client.Socket;
import okhttp3.OkHttpClient;

/**
 * Reliable Socket.IO client (WebSocket/TCP transport) with instant network-switch
 * failover, stale connection pool eviction, silent token refresh, and RTT probing.
 */
public final class SocketStreamClient {
    private static final String TAG = "SocketStreamClient";

    public interface Listener {
        void onConnected(boolean connected);
        void onStreamState(
                int desktopCount,
                int mobileCount,
                String desktopSummary,
                String mobileSummary,
                String allDevicesJson,
                boolean anyStreaming,
                String publisherName,
                String publisherPlatform
        );
        void onRttMs(int rttMs);
        void onTakeover(String newDeviceName);
        void onTokensRefreshed(String accessToken, String refreshToken);
        void onAuthExpired(String message);
        void onDeviceBlocked(String message);
    }

    private final String serverUrl;
    private final String deviceId;
    private final String deviceName;
    private final int sampleRate;
    private final boolean voiceProcessed;
    private final Listener listener;
    private final AuthApiClient authClient = new AuthApiClient();

    private volatile String accessToken;
    private volatile String refreshToken;
    private volatile boolean publishing = false;
    private volatile boolean closed = false;
    private volatile boolean connected = false;
    private final AtomicBoolean refreshing = new AtomicBoolean(false);

    private Socket socket;
    private OkHttpClient httpClient;
    private ScheduledExecutorService executor;
    private ScheduledFuture<?> pendingReconnect;

    public SocketStreamClient(
            String serverUrl,
            String accessToken,
            String refreshToken,
            String deviceId,
            String deviceName,
            int sampleRate,
            boolean voiceProcessed,
            Listener listener
    ) {
        this.serverUrl = AuthApiClient.normalizeServerUrl(serverUrl);
        this.accessToken = accessToken;
        this.refreshToken = refreshToken;
        this.deviceId = deviceId;
        this.deviceName = deviceName;
        this.sampleRate = sampleRate;
        this.voiceProcessed = voiceProcessed;
        this.listener = listener;
    }

    private OkHttpClient ensureHttpClient() {
        if (httpClient == null) {
            httpClient = new OkHttpClient.Builder()
                    .connectTimeout(5, TimeUnit.SECONDS)
                    .readTimeout(0, TimeUnit.MILLISECONDS)
                    .writeTimeout(5, TimeUnit.SECONDS)
                    .pingInterval(5, TimeUnit.SECONDS)
                    .retryOnConnectionFailure(true)
                    .build();
        }
        return httpClient;
    }

    private void ensureExecutor() {
        if (executor == null || executor.isShutdown()) {
            executor = Executors.newSingleThreadScheduledExecutor();
        }
    }

    public synchronized void connectAndPublish() {
        closed = false;
        publishing = true;
        ensureExecutor();
        buildAndConnect();
        startPingLoop();
    }

    /**
     * Immediately drops any half-open/stale TCP socket bound to the previous network
     * interface and establishes a fresh WebSocket on the new active network.
     */
    public synchronized void forceReconnect(String reason) {
        if (closed || !publishing) return;
        ensureExecutor();
        if (pendingReconnect != null) {
            pendingReconnect.cancel(false);
            pendingReconnect = null;
        }
        pendingReconnect = executor.schedule(() -> doForceReconnect(reason), 150, TimeUnit.MILLISECONDS);
    }

    /**
     * Called when the active default network is lost (e.g. Wi-Fi dropped before 4G took over).
     * Immediately updates UI and clears zombie sockets so failover is instant when the next
     * network becomes available.
     */
    public synchronized void onNetworkLost() {
        if (closed || !publishing) return;
        ensureExecutor();
        if (pendingReconnect != null) {
            pendingReconnect.cancel(false);
            pendingReconnect = null;
        }
        executor.execute(() -> {
            synchronized (SocketStreamClient.this) {
                if (closed || !publishing) return;
                Log.i(TAG, "Default network lost — clearing stale socket & pool");
                teardownSocketOnly();
                evictPoolQuietly();
                if (connected) {
                    connected = false;
                    listener.onConnected(false);
                }
            }
        });
        // Safety fallback retry in case OS brings the route back without a fresh onAvailable
        pendingReconnect = executor.schedule(() -> doForceReconnect("network_retry"), 2500, TimeUnit.MILLISECONDS);
    }

    private void doForceReconnect(String reason) {
        synchronized (this) {
            if (closed || !publishing) return;
            pendingReconnect = null;
            Log.i(TAG, "Forcing immediate reconnect (" + reason + ")");
            teardownSocketOnly();
            evictPoolQuietly();
            if (connected) {
                connected = false;
                listener.onConnected(false);
            }
            buildAndConnect();
        }
    }

    private void teardownSocketOnly() {
        if (socket != null) {
            try {
                socket.off();
                socket.disconnect();
                socket.close();
            } catch (Exception ignored) {
            }
            socket = null;
        }
    }

    private void evictPoolQuietly() {
        OkHttpClient hc = this.httpClient;
        if (hc != null) {
            try {
                hc.dispatcher().cancelAll();
                hc.connectionPool().evictAll();
            } catch (Exception ignored) {
            }
        }
    }

    public void emitAudioFrame(byte[] frame) {
        Socket s = this.socket;
        if (s != null && s.connected() && publishing && !closed) {
            s.emit("audio:frame", (Object) frame);
        }
    }

    public synchronized void disconnect(String reason) {
        closed = true;
        publishing = false;
        connected = false;
        if (pendingReconnect != null) {
            pendingReconnect.cancel(false);
            pendingReconnect = null;
        }
        if (executor != null) {
            executor.shutdownNow();
            executor = null;
        }
        if (socket != null) {
            try {
                if (socket.connected()) {
                    JSONObject stop = new JSONObject();
                    stop.put("reason", reason);
                    socket.emit("stream:stop", stop);
                }
            } catch (Exception ignored) {
            }
            teardownSocketOnly();
        }
        if (httpClient != null) {
            try {
                httpClient.dispatcher().cancelAll();
                httpClient.connectionPool().evictAll();
                httpClient.dispatcher().executorService().shutdown();
            } catch (Exception ignored) {
            }
            httpClient = null;
        }
    }

    private void emitStreamStart() {
        Socket s = this.socket;
        if (s == null || !s.connected() || !publishing) return;
        try {
            JSONObject obj = new JSONObject();
            obj.put("codec", AudioFrameProtocol.CODEC_PCM_S16LE_MONO);
            obj.put("sampleRate", sampleRate);
            obj.put("channels", 1);
            obj.put("voiceProcessed", voiceProcessed);
            s.emit("stream:start", obj);
        } catch (Exception e) {
            Log.e(TAG, "stream:start emit error", e);
        }
    }

    private void buildAndConnect() {
        try {
            OkHttpClient hc = ensureHttpClient();

            IO.Options opts = new IO.Options();
            opts.transports = new String[]{"websocket"};
            opts.reconnection = true;
            opts.reconnectionAttempts = Integer.MAX_VALUE;
            opts.reconnectionDelay = 400;
            opts.reconnectionDelayMax = 4000;
            opts.randomizationFactor = 0.2;
            opts.timeout = 6000;
            opts.callFactory = hc;
            opts.webSocketFactory = hc;
            opts.auth = buildAuthMap();

            Socket s = IO.socket(serverUrl, opts);
            socket = s;
            registerHandlers(s);
            s.connect();
        } catch (URISyntaxException e) {
            Log.e(TAG, "Invalid server URL: " + serverUrl, e);
            connected = false;
            listener.onConnected(false);
        }
    }

    private Map<String, String> buildAuthMap() {
        Map<String, String> auth = new HashMap<>();
        auth.put("token", accessToken);
        auth.put("role", "mobile");
        auth.put("deviceId", deviceId);
        auth.put("deviceName", deviceName);
        auth.put("platform", "android");
        return auth;
    }

    private void registerHandlers(Socket s) {
        s.on(Socket.EVENT_CONNECT, args -> {
            if (s != socket || closed) return;
            Log.i(TAG, "Socket connected");
            connected = true;
            listener.onConnected(true);
            emitStreamStart();
        });

        s.on(Socket.EVENT_DISCONNECT, args -> {
            if (s != socket) return;
            Log.w(TAG, "Socket disconnected");
            connected = false;
            listener.onConnected(false);
        });

        s.on(Socket.EVENT_CONNECT_ERROR, args -> {
            if (s != socket || closed) return;
            String msg = args.length > 0 && args[0] != null ? args[0].toString() : "connect_error";
            Log.w(TAG, "Socket connect_error: " + msg);
            connected = false;
            listener.onConnected(false);
            if (msg.contains("DEVICE_BLOCKED")) {
                closed = true;
                publishing = false;
                listener.onDeviceBlocked("This device has been blocked from your account.");
                return;
            }
            if (msg.contains("AUTH_EXPIRED") || msg.contains("UNAUTHORIZED")) {
                tryRefreshToken();
            }
        });

        s.on("device:blocked", args -> {
            if (s != socket) return;
            String msg = "This device has been blocked from your account.";
            if (args.length > 0 && args[0] instanceof JSONObject) {
                msg = ((JSONObject) args[0]).optString("message", msg);
            }
            closed = true;
            publishing = false;
            connected = false;
            listener.onDeviceBlocked(msg);
        });

        s.on("stream:state", args -> {
            if (s != socket || args.length == 0 || !(args[0] instanceof JSONObject)) return;
            JSONObject obj = (JSONObject) args[0];
            boolean anyStreaming = obj.optBoolean("streaming", false);
            JSONObject pub = obj.optJSONObject("publisher");
            String pubName = pub != null ? pub.optString("deviceName", "") : "";
            String pubPlatform = pub != null ? pub.optString("platform", "") : "";
            String pubDeviceId = pub != null ? pub.optString("deviceId", "") : "";

            JSONArray desktops = obj.optJSONArray("desktops");
            int desktopCount = obj.optInt("desktopCount", desktops != null ? desktops.length() : 0);
            StringBuilder desktopSb = new StringBuilder();
            if (desktops != null) {
                for (int i = 0; i < desktops.length(); i++) {
                    JSONObject d = desktops.optJSONObject(i);
                    if (d == null) continue;
                    if (desktopSb.length() > 0) desktopSb.append('\n');
                    desktopSb.append("● ").append(d.optString("deviceName", "PC"))
                            .append(" (").append(d.optString("platform", "desktop")).append(')');
                }
            }

            JSONArray mobiles = obj.optJSONArray("mobiles");
            int mobileCount = obj.optInt("mobileCount", mobiles != null ? mobiles.length() : 0);
            StringBuilder mobileSb = new StringBuilder();
            if (mobiles != null) {
                for (int i = 0; i < mobiles.length(); i++) {
                    JSONObject m = mobiles.optJSONObject(i);
                    if (m == null) continue;
                    if (mobileSb.length() > 0) mobileSb.append('\n');
                    String mName = m.optString("deviceName", "Mobile");
                    String mPlat = m.optString("platform", "android");
                    String mDevId = m.optString("deviceId", "");
                    boolean isLive = m.optBoolean("streaming", false)
                            || (anyStreaming && !pubDeviceId.isEmpty() && pubDeviceId.equals(mDevId));
                    mobileSb.append("● ").append(mName).append(" (").append(mPlat).append(')');
                    if (deviceId.equals(mDevId)) mobileSb.append(" [This phone]");
                    if (isLive) mobileSb.append(" — LIVE STREAMING");
                }
            }

            JSONArray allDevs = obj.optJSONArray("allDevices");
            String allDevsJson = allDevs != null ? allDevs.toString() : "[]";

            listener.onStreamState(
                    desktopCount,
                    mobileCount,
                    desktopSb.toString(),
                    mobileSb.toString(),
                    allDevsJson,
                    anyStreaming,
                    pubName,
                    pubPlatform
            );
        });

        s.on("pong:rtt", args -> {
            if (s != socket || args.length == 0 || !(args[0] instanceof JSONObject)) return;
            JSONObject obj = (JSONObject) args[0];
            long sent = obj.optLong("clientTimeMs", 0);
            if (sent > 0) {
                int rtt = (int) Math.max(0, System.currentTimeMillis() - sent);
                listener.onRttMs(rtt);
            }
        });

        s.on("publisher:takeover", args -> {
            if (s != socket) return;
            String by = "another phone";
            if (args.length > 0 && args[0] instanceof JSONObject) {
                by = ((JSONObject) args[0]).optString("newDeviceName", by);
            }
            publishing = false;
            listener.onTakeover(by);
        });
    }

    private void startPingLoop() {
        ensureExecutor();
        executor.scheduleAtFixedRate(() -> {
            Socket s = this.socket;
            if (s != null && s.connected() && !closed) {
                try {
                    JSONObject ping = new JSONObject();
                    ping.put("clientTimeMs", System.currentTimeMillis());
                    s.emit("ping:rtt", ping);
                } catch (Exception ignored) {
                }
            }
        }, 1, 3, TimeUnit.SECONDS);
    }

    private void tryRefreshToken() {
        if (closed || !refreshing.compareAndSet(false, true)) return;
        new Thread(() -> {
            try {
                AuthApiClient.Session refreshed = authClient.refresh(serverUrl, refreshToken, deviceId, deviceName);
                accessToken = refreshed.accessToken;
                refreshToken = refreshed.refreshToken;
                listener.onTokensRefreshed(accessToken, refreshToken);
                synchronized (this) {
                    if (!closed) {
                        teardownSocketOnly();
                        evictPoolQuietly();
                        buildAndConnect();
                    }
                }
            } catch (AuthApiClient.AuthException e) {
                if (e.status == 401) {
                    listener.onAuthExpired("Session expired. Please sign in again.");
                }
            } finally {
                refreshing.set(false);
            }
        }, "vmic-token-refresh").start();
    }
}
