package com.kovence.virtualmic.ui;

import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import androidx.appcompat.app.AlertDialog;

public final class BatteryGuideDialog {
    private BatteryGuideDialog() {
    }

    public static void showOemGuide(Context ctx) {
        String brand = Build.MANUFACTURER != null ? Build.MANUFACTURER : "Your phone";
        String tips = "To prevent " + brand + " from killing Virtual Mic when RAM gets low:\n\n"
                + "1. Set Battery usage for Virtual Mic to \"Unrestricted\" / \"Don't optimize\".\n"
                + "2. Open Recents view and LOCK Virtual Mic (padlock icon).\n"
                + "3. On Xiaomi / HyperOS: enable Autostart + disable MIUI battery saver for Virtual Mic.\n"
                + "4. On Samsung: Settings → Battery → Background usage limits → add to \"Never sleeping apps\".\n"
                + "5. On Oppo / Realme / OnePlus / Vivo: allow Background Activity & Auto-launch.\n\n"
                + "Tip: Never press Force Stop or toggle Airplane mode while streaming.";

        new AlertDialog.Builder(ctx)
                .setTitle("Keep Alive in Background (" + brand + ")")
                .setMessage(tips)
                .setPositiveButton("Open App Settings", (d, w) -> {
                    Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
                    i.setData(Uri.parse("package:" + ctx.getPackageName()));
                    ctx.startActivity(i);
                })
                .setNegativeButton("Close", null)
                .show();
    }
}
