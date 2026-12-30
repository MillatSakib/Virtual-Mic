package com.kovence.virtualmic.service;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

import com.kovence.virtualmic.auth.SecureTokenStore;

/**
 * On Android 14+ (targetSdk 34+), apps cannot silently launch a microphone foreground service
 * from BOOT_COMPLETED without user interaction. If the user had the mic ON before reboot/update,
 * we immediately show a high-priority one-tap Resume notification.
 */
public final class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || intent.getAction() == null) return;
        SecureTokenStore store = new SecureTokenStore(context);
        SecureTokenStore.State state = store.load();
        if (state.isLoggedIn() && state.streamingDesired) {
            NotificationHelper.showRecoveryNotification(
                    context,
                    "Phone restarted while mic was active."
            );
        }
    }
}
