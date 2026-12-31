package com.kovence.virtualmic.service;

/**
 * Message codes and bundle keys for cross-process Messenger IPC
 * between MainActivity (UI process) and MicStreamService (:mic process).
 */
public final class ServiceIpc {
    public static final int MSG_REGISTER_CLIENT = 1;
    public static final int MSG_UNREGISTER_CLIENT = 2;
    public static final int MSG_REQUEST_STOP = 3;
    public static final int MSG_STATE_UPDATE = 10;
    public static final int MSG_RMS_UPDATE = 11;

    public static final String KEY_STREAMING = "streaming";
    public static final String KEY_CONNECTED = "connected";
    public static final String KEY_DESKTOP_COUNT = "desktopCount";
    public static final String KEY_MOBILE_COUNT = "mobileCount";
    public static final String KEY_DESKTOP_SUMMARY = "desktopSummary";
    public static final String KEY_MOBILE_SUMMARY = "mobileSummary";
    public static final String KEY_ALL_DEVICES_JSON = "allDevicesJson";
    public static final String KEY_ANY_STREAMING = "anyStreaming";
    public static final String KEY_PUBLISHER_NAME = "publisherName";
    public static final String KEY_PUBLISHER_PLATFORM = "publisherPlatform";
    public static final String KEY_RTT_MS = "rttMs";
    public static final String KEY_RMS = "rms";
    public static final String KEY_ELAPSED_SEC = "elapsedSec";
    public static final String KEY_STATUS_TEXT = "statusText";
    public static final String KEY_AUTH_EXPIRED = "authExpired";
    public static final String KEY_DEVICE_BLOCKED = "deviceBlocked";

    // Service start/stop intent actions & extras
    public static final String ACTION_START = "com.kovence.virtualmic.action.START";
    public static final String ACTION_STOP = "com.kovence.virtualmic.action.STOP";

    public static final String EXTRA_SERVER_URL = "serverUrl";
    public static final String EXTRA_ACCESS_TOKEN = "accessToken";
    public static final String EXTRA_REFRESH_TOKEN = "refreshToken";
    public static final String EXTRA_DEVICE_ID = "deviceId";
    public static final String EXTRA_DEVICE_NAME = "deviceName";
    public static final String EXTRA_SAMPLE_RATE = "sampleRate";
    public static final String EXTRA_VOICE_PROCESSED = "voiceProcessed";

    private ServiceIpc() {
    }
}
