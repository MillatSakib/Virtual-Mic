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
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import io.socket.client.IO;
import io.socket.client.Socket;
import okhttp3.OkHttpClient;

/**
 * Reliable Socket.IO client (WebSocket/TCP transport) with automatic reconnect,
 * silent access-token refresh, and real-time RTT probing.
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
    private final AtomicBoolean refreshing = new AtomicBoolean(false);

    private Socket socket;
    private OkHttpClient httpClient;
    private ScheduledExecutorService pingExecutor;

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

    public synchronized void connectAndPublish() {
        closed = false;
        publishing = true;
        buildAndConnect();
        startPingLoop();
    }

    public synchronized void reconnectNow() {
        if (closed) return;
        if (socket != null && !socket.connected()) {
            try {
                socket.connect();
            } catch (Exception e) {
                Log.w(TAG, "Immediate reconnect failed: " + e.getMessage());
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
        if (pingExecutor != null) {
            pingExecutor.shutdownNow();
            pingExecutor = null;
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
            socket.off();
            socket.disconnect();
            socket.close();
            socket = null;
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
            httpClient = new OkHttpClient.Builder()
                    .connectTimeout(10, TimeUnit.SECONDS)
                    .readTimeout(0, TimeUnit.MILLISECONDS)
                    .writeTimeout(10, TimeUnit.SECONDS)
                    .pingInterval(15, TimeUnit.SECONDS)
                    .retryOnConnectionFailure(true)
                    .build();

            IO.Options opts = new IO.Options();
            opts.transports = new String[]{"websocket"};
            opts.reconnection = true;
            opts.reconnectionAttempts = Integer.MAX_VALUE;
            opts.reconnectionDelay = 1000;
            opts.reconnectionDelayMax = 6000;
            opts.randomizationFactor = 0.25;
            opts.timeout = 10000;
            opts.callFactory = httpClient;
            opts.webSocketFactory = httpClient;
            opts.auth = buildAuthMap();

            socket = IO.socket(serverUrl, opts);
            registerHandlers(socket);
            socket.connect();
        } catch (URISyntaxException e) {
            Log.e(TAG, "Invalid server URL: " + serverUrl, e);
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
            Log.i(TAG, "Socket connected");
            listener.onConnected(true);
            emitStreamStart();
        });

        s.on(Socket.EVENT_DISCONNECT, args -> {
            Log.w(TAG, "Socket disconnected");
            listener.onConnected(false);
        });

        s.on(Socket.EVENT_CONNECT_ERROR, args -> {
            String msg = args.length > 0 && args[0] != null ? args[0].toString() : "connect_error";
            Log.w(TAG, "Socket connect_error: " + msg);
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
            String msg = "This device has been blocked from your account.";
            if (args.length > 0 && args[0] instanceof JSONObject) {
                msg = ((JSONObject) args[0]).optString("message", msg);
            }
            closed = true;
            publishing = false;
            listener.onDeviceBlocked(msg);
        });

        s.on("stream:state", args -> {
            if (args.length == 0 || !(args[0] instanceof JSONObject)) return;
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
            if (args.length == 0 || !(args[0] instanceof JSONObject)) return;
            JSONObject obj = (JSONObject) args[0];
            long sent = obj.optLong("clientTimeMs", 0);
            if (sent > 0) {
                int rtt = (int) Math.max(0, System.currentTimeMillis() - sent);
                listener.onRttMs(rtt);
            }
        });

        s.on("publisher:takeover", args -> {
            String by = "another phone";
            if (args.length > 0 && args[0] instanceof JSONObject) {
                by = ((JSONObject) args[0]).optString("newDeviceName", by);
            }
            publishing = false;
            listener.onTakeover(by);
        });
    }

    private void startPingLoop() {
        pingExecutor = Executors.newSingleThreadScheduledExecutor();
        pingExecutor.scheduleAtFixedRate(() -> {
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
                        if (socket != null) {
                            socket.off();
                            socket.disconnect();
                            socket.close();
                        }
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
