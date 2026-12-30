package com.kovence.virtualmic.auth;

import org.json.JSONObject;

import java.io.IOException;
import java.util.concurrent.TimeUnit;

import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;

public final class AuthApiClient {
    private static final MediaType JSON_MEDIA = MediaType.get("application/json; charset=utf-8");

    private final OkHttpClient client = new OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(12, TimeUnit.SECONDS)
            .writeTimeout(12, TimeUnit.SECONDS)
            .build();

    public static final class AuthException extends Exception {
        public final String code;
        public final int status;

        public AuthException(String message, String code, int status) {
            super(message);
            this.code = code;
            this.status = status;
        }
    }

    public static final class Session {
        public final String userId;
        public final String email;
        public final String displayName;
        public final String accessToken;
        public final String refreshToken;

        public Session(String userId, String email, String displayName, String accessToken, String refreshToken) {
            this.userId = userId;
            this.email = email;
            this.displayName = displayName;
            this.accessToken = accessToken;
            this.refreshToken = refreshToken;
        }
    }

    public static String normalizeServerUrl(String url) {
        String cleaned = url == null ? "" : url.trim();
        while (cleaned.endsWith("/")) {
            cleaned = cleaned.substring(0, cleaned.length() - 1);
        }
        if (!cleaned.isEmpty() && !cleaned.startsWith("http://") && !cleaned.startsWith("https://")) {
            cleaned = "http://" + cleaned;
        }
        return cleaned;
    }

    private JSONObject postJson(String serverUrl, String path, JSONObject body) throws AuthException {
        String base = normalizeServerUrl(serverUrl);
        Request request = new Request.Builder()
                .url(base + path)
                .post(RequestBody.create(body.toString(), JSON_MEDIA))
                .build();

        try (Response resp = client.newCall(request).execute()) {
            String raw = resp.body() != null ? resp.body().string() : "{}";
            JSONObject json;
            try {
                json = new JSONObject(raw);
            } catch (Exception e) {
                json = new JSONObject();
            }
            if (!resp.isSuccessful()) {
                String msg = json.optString("message", "Server returned HTTP " + resp.code());
                String code = json.optString("error", "HTTP_ERROR");
                throw new AuthException(msg, code, resp.code());
            }
            return json;
        } catch (IOException io) {
            throw new AuthException("Cannot reach server (" + base + "): " + io.getMessage(), "NETWORK_ERROR", 0);
        }
    }

    public Session login(String serverUrl, String email, String password, String deviceId, String deviceName)
            throws AuthException {
        try {
            JSONObject body = new JSONObject();
            body.put("email", email.trim());
            body.put("password", password);
            body.put("deviceId", deviceId);
            body.put("deviceName", deviceName);
            body.put("platform", "android");
            return parseSession(postJson(serverUrl, "/api/auth/login", body));
        } catch (AuthException e) {
            throw e;
        } catch (Exception e) {
            throw new AuthException(e.getMessage(), "CLIENT_ERROR", 0);
        }
    }

    public Session register(String serverUrl, String email, String password, String displayName, String deviceId, String deviceName)
            throws AuthException {
        try {
            JSONObject body = new JSONObject();
            body.put("email", email.trim());
            body.put("password", password);
            body.put("displayName", displayName.trim());
            body.put("deviceId", deviceId);
            body.put("deviceName", deviceName);
            body.put("platform", "android");
            return parseSession(postJson(serverUrl, "/api/auth/register", body));
        } catch (AuthException e) {
            throw e;
        } catch (Exception e) {
            throw new AuthException(e.getMessage(), "CLIENT_ERROR", 0);
        }
    }

    public Session refresh(String serverUrl, String refreshToken, String deviceId, String deviceName)
            throws AuthException {
        try {
            JSONObject body = new JSONObject();
            body.put("refreshToken", refreshToken);
            body.put("deviceId", deviceId);
            body.put("deviceName", deviceName);
            body.put("platform", "android");
            return parseSession(postJson(serverUrl, "/api/auth/refresh", body));
        } catch (AuthException e) {
            throw e;
        } catch (Exception e) {
            throw new AuthException(e.getMessage(), "CLIENT_ERROR", 0);
        }
    }

    public JSONObject getDevices(String serverUrl, String accessToken) throws AuthException {
        String base = normalizeServerUrl(serverUrl);
        Request request = new Request.Builder()
                .url(base + "/api/devices")
                .header("Authorization", "Bearer " + accessToken)
                .get()
                .build();

        try (Response resp = client.newCall(request).execute()) {
            String raw = resp.body() != null ? resp.body().string() : "{}";
            JSONObject json;
            try {
                json = new JSONObject(raw);
            } catch (Exception e) {
                json = new JSONObject();
            }
            if (!resp.isSuccessful()) {
                String msg = json.optString("message", "Server returned HTTP " + resp.code());
                String code = json.optString("error", "HTTP_ERROR");
                throw new AuthException(msg, code, resp.code());
            }
            return json;
        } catch (IOException io) {
            throw new AuthException("Cannot reach server: " + io.getMessage(), "NETWORK_ERROR", 0);
        }
    }

    public JSONObject setDeviceBlocked(String serverUrl, String accessToken, String deviceId, boolean block)
            throws AuthException {
        return authedPostDeviceAction(serverUrl, accessToken, block ? "/api/devices/block" : "/api/devices/unblock", deviceId);
    }

    public JSONObject removeDevice(String serverUrl, String accessToken, String deviceId)
            throws AuthException {
        return authedPostDeviceAction(serverUrl, accessToken, "/api/devices/remove", deviceId);
    }

    public JSONObject setDeviceMicAccess(String serverUrl, String accessToken, String deviceId, boolean allowed)
            throws AuthException {
        String base = normalizeServerUrl(serverUrl);
        try {
            JSONObject body = new JSONObject();
            body.put("deviceId", deviceId);
            body.put("allowed", allowed);
            Request request = new Request.Builder()
                    .url(base + "/api/devices/mic-access")
                    .header("Authorization", "Bearer " + accessToken)
                    .post(RequestBody.create(body.toString(), JSON_MEDIA))
                    .build();

            try (Response resp = client.newCall(request).execute()) {
                String raw = resp.body() != null ? resp.body().string() : "{}";
                JSONObject json;
                try {
                    json = new JSONObject(raw);
                } catch (Exception e) {
                    json = new JSONObject();
                }
                if (!resp.isSuccessful()) {
                    String msg = json.optString("message", "Server returned HTTP " + resp.code());
                    String code = json.optString("error", "HTTP_ERROR");
                    throw new AuthException(msg, code, resp.code());
                }
                return json;
            }
        } catch (AuthException e) {
            throw e;
        } catch (Exception e) {
            throw new AuthException("Cannot reach server: " + e.getMessage(), "NETWORK_ERROR", 0);
        }
    }

    private JSONObject authedPostDeviceAction(String serverUrl, String accessToken, String path, String deviceId)
            throws AuthException {
        String base = normalizeServerUrl(serverUrl);
        try {
            JSONObject body = new JSONObject();
            body.put("deviceId", deviceId);
            Request request = new Request.Builder()
                    .url(base + path)
                    .header("Authorization", "Bearer " + accessToken)
                    .post(RequestBody.create(body.toString(), JSON_MEDIA))
                    .build();

            try (Response resp = client.newCall(request).execute()) {
                String raw = resp.body() != null ? resp.body().string() : "{}";
                JSONObject json;
                try {
                    json = new JSONObject(raw);
                } catch (Exception e) {
                    json = new JSONObject();
                }
                if (!resp.isSuccessful()) {
                    String msg = json.optString("message", "Server returned HTTP " + resp.code());
                    String code = json.optString("error", "HTTP_ERROR");
                    throw new AuthException(msg, code, resp.code());
                }
                return json;
            }
        } catch (AuthException e) {
            throw e;
        } catch (Exception e) {
            throw new AuthException("Cannot reach server: " + e.getMessage(), "NETWORK_ERROR", 0);
        }
    }

    public void logout(String serverUrl, String refreshToken) {
        if (refreshToken == null || refreshToken.isEmpty()) return;
        try {
            JSONObject body = new JSONObject();
            body.put("refreshToken", refreshToken);
            postJson(serverUrl, "/api/auth/logout", body);
        } catch (Exception ignored) {
        }
    }

    private static Session parseSession(JSONObject json) {
        JSONObject user = json.optJSONObject("user");
        return new Session(
                user != null ? user.optString("id", "") : "",
                user != null ? user.optString("email", "") : "",
                user != null ? user.optString("displayName", "") : "",
                json.optString("accessToken", ""),
                json.optString("refreshToken", "")
        );
    }
}
