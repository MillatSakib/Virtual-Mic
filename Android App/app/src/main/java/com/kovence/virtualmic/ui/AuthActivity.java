package com.kovence.virtualmic.ui;

import android.content.Intent;
import android.os.Bundle;
import android.view.View;
import android.widget.ProgressBar;
import android.widget.TextView;

import androidx.appcompat.app.AppCompatActivity;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;

import com.google.android.material.button.MaterialButton;
import com.google.android.material.textfield.TextInputEditText;
import com.kovence.virtualmic.MainActivity;
import com.kovence.virtualmic.R;
import com.kovence.virtualmic.auth.AuthApiClient;
import com.kovence.virtualmic.auth.SecureTokenStore;

public class AuthActivity extends AppCompatActivity {
    private SecureTokenStore store;
    private final AuthApiClient api = new AuthApiClient();

    private TextInputEditText inputServer;
    private TextInputEditText inputDeviceName;
    private TextInputEditText inputEmail;
    private TextInputEditText inputPassword;
    private TextInputEditText inputDisplayName;
    private TextView textError;
    private ProgressBar progress;
    private MaterialButton btnLogin;
    private MaterialButton btnRegister;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        WindowCompat.enableEdgeToEdge(getWindow());
        setContentView(R.layout.activity_auth);
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.auth_root), (v, insets) -> {
            Insets bars = insets.getInsets(WindowInsetsCompat.Type.systemBars());
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return insets;
        });

        store = new SecureTokenStore(this);
        SecureTokenStore.State state = store.load();

        inputServer = findViewById(R.id.input_server_url);
        inputDeviceName = findViewById(R.id.input_device_name);
        inputEmail = findViewById(R.id.input_email);
        inputPassword = findViewById(R.id.input_password);
        inputDisplayName = findViewById(R.id.input_display_name);
        textError = findViewById(R.id.text_auth_error);
        progress = findViewById(R.id.auth_progress);
        btnLogin = findViewById(R.id.btn_login);
        btnRegister = findViewById(R.id.btn_register);

        if (state.serverUrl != null && !state.serverUrl.isEmpty()) {
            inputServer.setText(state.serverUrl);
        }
        inputDeviceName.setText(state.deviceName);
        if (state.email != null && !state.email.isEmpty()) {
            inputEmail.setText(state.email);
        }

        btnLogin.setOnClickListener(v -> submit(false));
        btnRegister.setOnClickListener(v -> submit(true));
    }

    private void submit(boolean isRegister) {
        String server = textOf(inputServer);
        String deviceName = textOf(inputDeviceName);
        String email = textOf(inputEmail);
        String password = textOf(inputPassword);
        String displayName = textOf(inputDisplayName);

        if (server.isEmpty() || email.isEmpty() || password.isEmpty()) {
            showError("Server URL, email, and password are required.");
            return;
        }

        textError.setVisibility(View.GONE);
        setLoading(true);

        SecureTokenStore.State current = store.load();
        String finalDeviceName = deviceName.isEmpty() ? current.deviceName : deviceName;
        String finalDisplayName = displayName.isEmpty() ? email.split("@")[0] : displayName;

        new Thread(() -> {
            try {
                AuthApiClient.Session session = isRegister
                        ? api.register(server, email, password, finalDisplayName, current.deviceId, finalDeviceName)
                        : api.login(server, email, password, current.deviceId, finalDeviceName);

                SecureTokenStore.State updated = store.load();
                updated.serverUrl = AuthApiClient.normalizeServerUrl(server);
                updated.deviceId = current.deviceId;
                updated.deviceName = finalDeviceName;
                updated.email = session.email;
                updated.displayName = session.displayName;
                updated.accessToken = session.accessToken;
                updated.refreshToken = session.refreshToken;
                store.save(updated);

                runOnUiThread(() -> {
                    setLoading(false);
                    startActivity(new Intent(this, MainActivity.class));
                    finish();
                });
            } catch (AuthApiClient.AuthException e) {
                runOnUiThread(() -> {
                    setLoading(false);
                    showError(e.getMessage());
                });
            }
        }, "vmic-auth").start();
    }

    private void setLoading(boolean loading) {
        progress.setVisibility(loading ? View.VISIBLE : View.GONE);
        btnLogin.setEnabled(!loading);
        btnRegister.setEnabled(!loading);
    }

    private void showError(String msg) {
        textError.setText(msg);
        textError.setVisibility(View.VISIBLE);
    }

    private static String textOf(TextInputEditText edit) {
        return edit.getText() != null ? edit.getText().toString().trim() : "";
    }
}
