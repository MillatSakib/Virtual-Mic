package com.kovence.virtualmic.service;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.os.Build;

import androidx.core.app.NotificationCompat;

import com.kovence.virtualmic.MainActivity;
import com.kovence.virtualmic.R;

public final class NotificationHelper {
    public static final String CHANNEL_LIVE = "vmic_live_channel";
    public static final String CHANNEL_ALERT = "vmic_alert_channel";
    public static final int NOTIF_ID_LIVE = 1001;
    public static final int NOTIF_ID_RECOVERY = 1002;

    private NotificationHelper() {
    }

    public static void ensureChannels(Context ctx) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null) return;

        NotificationChannel live = new NotificationChannel(
                CHANNEL_LIVE,
                ctx.getString(R.string.notif_channel_live),
                NotificationManager.IMPORTANCE_LOW
        );
        live.setDescription(ctx.getString(R.string.notif_channel_live_desc));
        live.setShowBadge(false);
        live.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        nm.createNotificationChannel(live);

        NotificationChannel alert = new NotificationChannel(
                CHANNEL_ALERT,
                ctx.getString(R.string.notif_channel_alert),
                NotificationManager.IMPORTANCE_HIGH
        );
        alert.setDescription(ctx.getString(R.string.notif_channel_alert_desc));
        nm.createNotificationChannel(alert);
    }

    public static Notification buildLiveNotification(Context ctx, String title, String content) {
        ensureChannels(ctx);

        Intent openIntent = new Intent(ctx, MainActivity.class)
                .setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent openPi = PendingIntent.getActivity(
                ctx, 0, openIntent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );

        Intent stopIntent = new Intent(ctx, MicStreamService.class)
                .setAction(ServiceIpc.ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(
                ctx, 1, stopIntent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );

        return new NotificationCompat.Builder(ctx, CHANNEL_LIVE)
                .setSmallIcon(R.drawable.ic_mic)
                .setContentTitle(title)
                .setContentText(content)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setSilent(true)
                .setCategory(NotificationCompat.CATEGORY_SERVICE)
                .setPriority(NotificationCompat.PRIORITY_MAX)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
                .setContentIntent(openPi)
                .addAction(R.drawable.ic_mic_off, ctx.getString(R.string.action_stop), stopPi)
                .build();
    }

    public static void showRecoveryNotification(Context ctx, String reason) {
        ensureChannels(ctx);
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm == null) return;

        Intent openIntent = new Intent(ctx, MainActivity.class)
                .setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent openPi = PendingIntent.getActivity(
                ctx, 2, openIntent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );

        Notification notif = new NotificationCompat.Builder(ctx, CHANNEL_ALERT)
                .setSmallIcon(R.drawable.ic_mic_off)
                .setContentTitle("Virtual Mic paused")
                .setContentText(reason + " Tap to resume streaming.")
                .setAutoCancel(true)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setContentIntent(openPi)
                .addAction(R.drawable.ic_mic, ctx.getString(R.string.action_resume), openPi)
                .build();
        nm.notify(NOTIF_ID_RECOVERY, notif);
    }

    public static void cancelRecoveryNotification(Context ctx) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(NOTIF_ID_RECOVERY);
    }
}
