package com.kovence.virtualmic.auth;

import android.annotation.SuppressLint;
import android.content.Context;
import android.os.Build;
import android.provider.Settings;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import org.json.JSONObject;

import java.io.File;
import java.io.RandomAccessFile;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.util.UUID;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * Multi-process safe, Android Keystore AES-256-GCM encrypted config & token store.
 * Safe for concurrent access between the UI process and the isolated :mic service process
 * (unlike SharedPreferences, which is not safe across processes).
 */
public final class SecureTokenStore {
    private static final String KEY_ALIAS = "vmic_aes_key_v1";
    private static final String ANDROID_KEYSTORE = "AndroidKeyStore";
    private static final String STORE_FILE = "vmic_secure_state.enc";
    private static final int GCM_IV_LEN = 12;
    private static final int GCM_TAG_BITS = 128;

    private final File file;
    private final String stableFallbackDeviceId;
    private static volatile String cachedFallbackRandomId = null;
    private static State cachedState = null;
    private static long cachedLastMod = -1L;
    private static long cachedLength = -1L;

    public SecureTokenStore(Context context) {
        File dir = context.getNoBackupFilesDir();
        if (!dir.exists()) {
            //noinspection ResultOfMethodCallIgnored
            dir.mkdirs();
        }
        this.file = new File(dir, STORE_FILE);
        this.stableFallbackDeviceId = computeStableAndroidDeviceId(context);
    }

    @SuppressLint("HardwareIds")
    private static String computeStableAndroidDeviceId(Context context) {
        try {
            String androidId = Settings.Secure.getString(
                    context.getContentResolver(),
                    Settings.Secure.ANDROID_ID
            );
            if (androidId == null || androidId.trim().isEmpty() || "9774d56d682e549c".equals(androidId)) {
                return null;
            }
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(("vmic:" + androidId.trim()).getBytes(StandardCharsets.UTF_8));
            StringBuilder hex = new StringBuilder(16);
            for (int i = 0; i < 8; i++) {
                hex.append(String.format("%02x", digest[i] & 0xff));
            }
            return "and-" + hex;
        } catch (Exception ignored) {
            return null;
        }
    }

    private String resolveDefaultDeviceId() {
        if (stableFallbackDeviceId != null && !stableFallbackDeviceId.isEmpty()) {
            return stableFallbackDeviceId;
        }
        if (cachedFallbackRandomId == null) {
            cachedFallbackRandomId = "and-" + UUID.randomUUID().toString().replace("-", "").substring(0, 16);
        }
        return cachedFallbackRandomId;
    }

    public static final class State {
        public String serverUrl = "";
        public String deviceId = "";
        public String deviceName = "";
        public String email = "";
        public String displayName = "";
        public String accessToken = "";
        public String refreshToken = "";
        public boolean streamingDesired = false;
        public boolean voiceProcessed = true;
        public int sampleRate = 16000;

        public boolean isLoggedIn() {
            return accessToken != null && !accessToken.isEmpty()
                    && refreshToken != null && !refreshToken.isEmpty();
        }
    }

    private SecretKey getOrCreateKey() throws Exception {
        KeyStore ks = KeyStore.getInstance(ANDROID_KEYSTORE);
        ks.load(null);
        if (ks.containsAlias(KEY_ALIAS)) {
            return ((KeyStore.SecretKeyEntry) ks.getEntry(KEY_ALIAS, null)).getSecretKey();
        }
        KeyGenerator kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE);
        kg.init(new KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT
        )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build());
        return kg.generateKey();
    }

    private byte[] encrypt(String json) throws Exception {
        SecretKey key = getOrCreateKey();
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key);
        byte[] iv = cipher.getIV();
        byte[] ct = cipher.doFinal(json.getBytes(StandardCharsets.UTF_8));
        byte[] out = new byte[iv.length + ct.length];
        System.arraycopy(iv, 0, out, 0, iv.length);
        System.arraycopy(ct, 0, out, iv.length, ct.length);
        return Base64.encode(out, Base64.NO_WRAP);
    }

    private String decrypt(byte[] encoded) throws Exception {
        byte[] raw = Base64.decode(encoded, Base64.NO_WRAP);
        if (raw.length <= GCM_IV_LEN) {
            throw new IllegalStateException("Corrupt encrypted store");
        }
        byte[] iv = new byte[GCM_IV_LEN];
        byte[] ct = new byte[raw.length - GCM_IV_LEN];
        System.arraycopy(raw, 0, iv, 0, GCM_IV_LEN);
        System.arraycopy(raw, GCM_IV_LEN, ct, 0, ct.length);

        SecretKey key = getOrCreateKey();
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(GCM_TAG_BITS, iv));
        return new String(cipher.doFinal(ct), StandardCharsets.UTF_8);
    }

    public synchronized State load() {
        if (file.exists()) {
            long mod = file.lastModified();
            long len = file.length();
            if (cachedState != null && mod == cachedLastMod && len == cachedLength) {
                return copyState(cachedState);
            }
        }
        State state = new State();
        if (!file.exists()) {
            state.deviceId = resolveDefaultDeviceId();
            state.deviceName = Build.MANUFACTURER + " " + Build.MODEL;
            return state;
        }
        try (RandomAccessFile raf = new RandomAccessFile(file, "r");
             FileChannel ch = raf.getChannel();
             FileLock lock = ch.lock(0, Long.MAX_VALUE, true)) {
            byte[] buf = new byte[(int) raf.length()];
            raf.readFully(buf);
            if (buf.length > 0) {
                JSONObject obj = new JSONObject(decrypt(buf));
                state.serverUrl = obj.optString("serverUrl", "");
                state.deviceId = obj.optString("deviceId", "");
                state.deviceName = obj.optString("deviceName", Build.MANUFACTURER + " " + Build.MODEL);
                state.email = obj.optString("email", "");
                state.displayName = obj.optString("displayName", "");
                state.accessToken = obj.optString("accessToken", "");
                state.refreshToken = obj.optString("refreshToken", "");
                state.streamingDesired = obj.optBoolean("streamingDesired", false);
                state.voiceProcessed = obj.optBoolean("voiceProcessed", true);
                state.sampleRate = obj.optInt("sampleRate", 16000);
            }
        } catch (Exception ignored) {
            // Reset corrupt state cleanly
        }
        if (state.deviceId == null || state.deviceId.isEmpty()) {
            state.deviceId = resolveDefaultDeviceId();
        }
        if (state.deviceName == null || state.deviceName.isEmpty()) {
            state.deviceName = Build.MANUFACTURER + " " + Build.MODEL;
        }
        cachedState = copyState(state);
        cachedLastMod = file.lastModified();
        cachedLength = file.length();
        return state;
    }

    private static State copyState(State src) {
        State copy = new State();
        copy.serverUrl = src.serverUrl;
        copy.deviceId = src.deviceId;
        copy.deviceName = src.deviceName;
        copy.email = src.email;
        copy.displayName = src.displayName;
        copy.accessToken = src.accessToken;
        copy.refreshToken = src.refreshToken;
        copy.streamingDesired = src.streamingDesired;
        copy.voiceProcessed = src.voiceProcessed;
        copy.sampleRate = src.sampleRate;
        return copy;
    }

    public synchronized void save(State s) {
        try {
            JSONObject obj = new JSONObject();
            obj.put("serverUrl", s.serverUrl != null ? s.serverUrl : "");
            obj.put("deviceId", s.deviceId != null ? s.deviceId : "");
            obj.put("deviceName", s.deviceName != null ? s.deviceName : "");
            obj.put("email", s.email != null ? s.email : "");
            obj.put("displayName", s.displayName != null ? s.displayName : "");
            obj.put("accessToken", s.accessToken != null ? s.accessToken : "");
            obj.put("refreshToken", s.refreshToken != null ? s.refreshToken : "");
            obj.put("streamingDesired", s.streamingDesired);
            obj.put("voiceProcessed", s.voiceProcessed);
            obj.put("sampleRate", s.sampleRate);

            byte[] encrypted = encrypt(obj.toString());
            try (RandomAccessFile raf = new RandomAccessFile(file, "rw");
                 FileChannel ch = raf.getChannel();
                 FileLock lock = ch.lock()) {
                raf.setLength(0);
                raf.write(encrypted);
                ch.force(true);
            }
            cachedState = copyState(s);
            cachedLastMod = file.lastModified();
            cachedLength = file.length();
        } catch (Exception ignored) {
        }
    }

    public synchronized void updateStreamingDesired(boolean desired) {
        State s = load();
        s.streamingDesired = desired;
        save(s);
    }

    public synchronized void updateTokens(String accessToken, String refreshToken) {
        State s = load();
        s.accessToken = accessToken;
        s.refreshToken = refreshToken;
        save(s);
    }

    public synchronized void clearAuth() {
        State s = load();
        s.accessToken = "";
        s.refreshToken = "";
        s.streamingDesired = false;
        save(s);
    }
}
