package de.offlinehome.app;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.speech.RecognizerIntent;
import android.speech.tts.TextToSpeech;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.Locale;

public class MainActivity extends Activity {

    private static final String PREFS_NAME = "offline_home_prefs";
    private static final String KEY_SERVER_URL = "server_url";
    private static final String KEY_THEME = "theme";
    private static final String DEFAULT_SERVER_URL = "http://192.168.178.195:8099/";

    private static final int REQ_VOICE_RECOGNITION = 1001;
    private static final int REQ_RECORD_AUDIO = 1002;

    private FrameLayout rootLayout;
    private WebView webView;
    private LinearLayout offlineOverlay;
    private TextView offlineTitleView;
    private TextView offlineDescView;
    private TextView offlineUrlView;
    private SharedPreferences prefs;

    private TextToSpeech textToSpeech = null;
    private boolean ttsReady = false;
    private String pendingSpeakText = null;

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Runnable autoRetryRunnable = new Runnable() {
        @Override
        public void run() {
            if (offlineOverlay != null && offlineOverlay.getVisibility() == View.VISIBLE && webView != null) {
                loadConfiguredServer();
            }
        }
    };

    private PermissionRequest pendingWebPermissionRequest = null;
    private boolean mainFrameHadError = false;
    private String currentTheme = "dark";

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
        currentTheme = prefs.getString(KEY_THEME, "dark");

        rootLayout = new FrameLayout(this);
        rootLayout.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));

        // Respect system bars, camera cutout, and soft keyboard cleanly on Android 10–16 (incl. Z Fold)
        rootLayout.setOnApplyWindowInsetsListener((v, insets) -> {
            int left;
            int top;
            int right;
            int bottom;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                android.graphics.Insets sys = insets.getInsets(
                        WindowInsets.Type.systemBars()
                                | WindowInsets.Type.displayCutout()
                                | WindowInsets.Type.ime()
                );
                left = sys.left;
                top = sys.top;
                right = sys.right;
                bottom = sys.bottom;
            } else {
                left = insets.getSystemWindowInsetLeft();
                top = insets.getSystemWindowInsetTop();
                right = insets.getSystemWindowInsetRight();
                bottom = insets.getSystemWindowInsetBottom();
            }
            v.setPadding(left, top, right, bottom);
            return insets;
        });

        webView = new WebView(this);
        webView.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));
        webView.setOverScrollMode(View.OVER_SCROLL_NEVER);

        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        settings.setSupportMultipleWindows(true);
        settings.setJavaScriptCanOpenWindowsAutomatically(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        settings.setCacheMode(WebSettings.LOAD_DEFAULT);
        settings.setUserAgentString(settings.getUserAgentString() + " OfflineHomeAndroid/1.8.0");

        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(webView, true);

        webView.addJavascriptInterface(new NativeBridge(), "OfflineHomeAndroid");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri == null) return false;
                if (isSameServerOrigin(uri)) {
                    return false;
                }
                openExternalUri(uri);
                return true;
            }

            @Override
            public void onPageStarted(WebView view, String url, Bitmap favicon) {
                super.onPageStarted(view, url, favicon);
                mainFrameHadError = false;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                if (!mainFrameHadError) {
                    hideOfflineOverlay();
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                super.onReceivedError(view, request, error);
                if (request != null && request.isForMainFrame()) {
                    mainFrameHadError = true;
                    showOfflineOverlay();
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                runOnUiThread(() -> {
                    String[] resources = request.getResources();
                    boolean needsAudio = false;
                    for (String res : resources) {
                        if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(res)) {
                            needsAudio = true;
                            break;
                        }
                    }
                    if (needsAudio && checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                            != PackageManager.PERMISSION_GRANTED) {
                        pendingWebPermissionRequest = request;
                        requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_RECORD_AUDIO);
                    } else {
                        request.grant(resources);
                    }
                });
            }

            @Override
            public boolean onCreateWindow(WebView view, boolean isDialog, boolean isUserGesture, Message resultMsg) {
                WebView tempWebView = new WebView(MainActivity.this);
                tempWebView.setWebViewClient(new WebViewClient() {
                    @Override
                    public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
                        if (req != null && req.getUrl() != null) {
                            openExternalUri(req.getUrl());
                        }
                        v.destroy();
                        return true;
                    }
                });
                WebView.WebViewTransport transport = (WebView.WebViewTransport) resultMsg.obj;
                transport.setWebView(tempWebView);
                resultMsg.sendToTarget();
                return true;
            }
        });

        webView.setDownloadListener((url, userAgent, contentDisposition, mimetype, contentLength) -> {
            if (url != null) {
                openExternalUri(Uri.parse(url));
            }
        });

        rootLayout.addView(webView);
        offlineOverlay = buildOfflineOverlay();
        offlineOverlay.setVisibility(View.GONE);
        rootLayout.addView(offlineOverlay);

        setContentView(rootLayout);
        applyNativeTheme(currentTheme);
        initTextToSpeech();

        loadConfiguredServer();
    }

    private LinearLayout buildOfflineOverlay() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        int pad = dp(28);
        box.setPadding(pad, pad, pad, pad);
        box.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));

        TextView icon = new TextView(this);
        icon.setText("⚡");
        icon.setTextSize(TypedValue.COMPLEX_UNIT_SP, 44);
        icon.setGravity(Gravity.CENTER);
        box.addView(icon);

        offlineTitleView = new TextView(this);
        offlineTitleView.setText("Verbinde mit Offline Home…");
        offlineTitleView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 20);
        offlineTitleView.setTypeface(null, Typeface.BOLD);
        offlineTitleView.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        titleLp.topMargin = dp(12);
        box.addView(offlineTitleView, titleLp);

        offlineDescView = new TextView(this);
        offlineDescView.setText(
                "Heimnetz aktuell nicht erreichbar.\nUnterwegs bitte WG Tunnel prüfen (App „Offline Home“ im Tunnel-Modus aktivieren)."
        );
        offlineDescView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        offlineDescView.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams descLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        descLp.topMargin = dp(10);
        box.addView(offlineDescView, descLp);

        offlineUrlView = new TextView(this);
        offlineUrlView.setText(getServerUrl());
        offlineUrlView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        offlineUrlView.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams urlLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        urlLp.topMargin = dp(8);
        box.addView(offlineUrlView, urlLp);

        Button retryBtn = createPillButton("Jetzt erneut versuchen", Color.parseColor("#2563EB"), Color.WHITE);
        retryBtn.setOnClickListener(v -> loadConfiguredServer());
        LinearLayout.LayoutParams retryLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        retryLp.topMargin = dp(22);
        box.addView(retryBtn, retryLp);

        Button cfgBtn = createPillButton("Server-Adresse ändern", Color.parseColor("#334155"), Color.WHITE);
        cfgBtn.setOnClickListener(v -> showServerUrlDialog());
        LinearLayout.LayoutParams cfgLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        cfgLp.topMargin = dp(12);
        box.addView(cfgBtn, cfgLp);

        return box;
    }

    private Button createPillButton(String text, int bgColor, int textColor) {
        Button btn = new Button(this);
        btn.setText(text);
        btn.setAllCaps(false);
        btn.setTextColor(textColor);
        btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        btn.setPadding(dp(22), dp(12), dp(22), dp(12));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(bgColor);
        bg.setCornerRadius(dp(999));
        btn.setBackground(bg);
        return btn;
    }

    private int dp(int value) {
        return Math.round(TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, value, getResources().getDisplayMetrics()
        ));
    }

    private String getServerUrl() {
        String raw = prefs.getString(KEY_SERVER_URL, DEFAULT_SERVER_URL);
        if (raw == null || raw.trim().isEmpty()) {
            return DEFAULT_SERVER_URL;
        }
        String trimmed = raw.trim();
        if (!trimmed.startsWith("http://") && !trimmed.startsWith("https://")) {
            trimmed = "http://" + trimmed;
        }
        return trimmed;
    }

    private void loadConfiguredServer() {
        mainHandler.removeCallbacks(autoRetryRunnable);
        String url = getServerUrl();
        if (offlineUrlView != null) {
            offlineUrlView.setText(url);
        }
        if (webView != null) {
            webView.loadUrl(url);
        }
    }

    private boolean isSameServerOrigin(Uri uri) {
        Uri base = Uri.parse(getServerUrl());
        String baseHost = base.getHost();
        String host = uri.getHost();
        if (baseHost == null || host == null) return false;
        int basePort = base.getPort() > 0 ? base.getPort() : ("https".equalsIgnoreCase(base.getScheme()) ? 443 : 80);
        int port = uri.getPort() > 0 ? uri.getPort() : ("https".equalsIgnoreCase(uri.getScheme()) ? 443 : 80);
        return baseHost.equalsIgnoreCase(host) && basePort == port;
    }

    private void openExternalUri(Uri uri) {
        try {
            Intent intent = new Intent(Intent.ACTION_VIEW, uri);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(intent);
        } catch (ActivityNotFoundException ex) {
            Toast.makeText(this, "Keine App zum Öffnen dieses Links gefunden.", Toast.LENGTH_SHORT).show();
        }
    }

    private void showOfflineOverlay() {
        runOnUiThread(() -> {
            if (offlineOverlay != null) {
                offlineOverlay.setVisibility(View.VISIBLE);
            }
            mainHandler.removeCallbacks(autoRetryRunnable);
            mainHandler.postDelayed(autoRetryRunnable, 3000);
        });
    }

    private void hideOfflineOverlay() {
        runOnUiThread(() -> {
            mainHandler.removeCallbacks(autoRetryRunnable);
            if (offlineOverlay != null) {
                offlineOverlay.setVisibility(View.GONE);
            }
        });
    }

    private void applyNativeTheme(String theme) {
        boolean isLight = "light".equalsIgnoreCase(theme);
        currentTheme = isLight ? "light" : "dark";
        prefs.edit().putString(KEY_THEME, currentTheme).apply();

        int bgColor = isLight ? Color.parseColor("#F2F4F8") : Color.parseColor("#111318");
        int primaryText = isLight ? Color.parseColor("#0F172A") : Color.parseColor("#EEF1F7");
        int secondaryText = isLight ? Color.parseColor("#475569") : Color.parseColor("#A1ABBE");

        runOnUiThread(() -> {
            if (rootLayout != null) rootLayout.setBackgroundColor(bgColor);
            if (webView != null) webView.setBackgroundColor(bgColor);
            if (offlineOverlay != null) offlineOverlay.setBackgroundColor(bgColor);
            if (offlineTitleView != null) offlineTitleView.setTextColor(primaryText);
            if (offlineDescView != null) offlineDescView.setTextColor(secondaryText);
            if (offlineUrlView != null) offlineUrlView.setTextColor(secondaryText);

            Window window = getWindow();
            if (window != null) {
                window.setStatusBarColor(bgColor);
                window.setNavigationBarColor(bgColor);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    WindowInsetsController controller = window.getInsetsController();
                    if (controller != null) {
                        int mask = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                                | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                        controller.setSystemBarsAppearance(isLight ? mask : 0, mask);
                    }
                } else {
                    View decor = window.getDecorView();
                    int flags = decor.getSystemUiVisibility();
                    if (isLight) {
                        flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                    } else {
                        flags &= ~(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
                    }
                    decor.setSystemUiVisibility(flags);
                }
            }
        });
    }

    private void showServerUrlDialog() {
        runOnUiThread(() -> {
            EditText input = new EditText(this);
            input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
            input.setText(getServerUrl());
            input.setSelection(input.getText().length());
            int pad = dp(18);
            input.setPadding(pad, dp(12), pad, dp(12));

            new AlertDialog.Builder(this)
                    .setTitle("Offline Home Server-Adresse")
                    .setMessage("Lokale Adresse deines Home Assistant Add-ons:")
                    .setView(input)
                    .setPositiveButton("Speichern", (dialog, which) -> {
                        String val = input.getText().toString().trim();
                        if (!val.isEmpty()) {
                            if (!val.startsWith("http://") && !val.startsWith("https://")) {
                                val = "http://" + val;
                            }
                            if (!val.endsWith("/")) {
                                val = val + "/";
                            }
                            prefs.edit().putString(KEY_SERVER_URL, val).apply();
                            loadConfiguredServer();
                        }
                    })
                    .setNeutralButton("Standard", (dialog, which) -> {
                        prefs.edit().putString(KEY_SERVER_URL, DEFAULT_SERVER_URL).apply();
                        loadConfiguredServer();
                    })
                    .setNegativeButton("Abbrechen", null)
                    .show();
        });
    }

    private void initTextToSpeech() {
        try {
            textToSpeech = new TextToSpeech(this, status -> {
                if (status == TextToSpeech.SUCCESS && textToSpeech != null) {
                    int langRes = textToSpeech.setLanguage(Locale.GERMANY);
                    if (langRes == TextToSpeech.LANG_MISSING_DATA || langRes == TextToSpeech.LANG_NOT_SUPPORTED) {
                        textToSpeech.setLanguage(Locale.GERMAN);
                    }
                    textToSpeech.setSpeechRate(1.02f);
                    ttsReady = true;
                    String queued = pendingSpeakText;
                    pendingSpeakText = null;
                    if (queued != null && !queued.isEmpty()) {
                        speakGerman(queued);
                    }
                }
            });
        } catch (Exception ignored) {
            ttsReady = false;
        }
    }

    private void speakGerman(String text) {
        if (text == null) return;
        String clean = text
                .replace("°C", " Grad")
                .replace("·", ", ")
                .replaceAll("[\\p{So}\\p{Cn}]", " ")
                .replaceAll("\\s+", " ")
                .trim();
        if (clean.isEmpty()) return;

        runOnUiThread(() -> {
            if (textToSpeech == null) {
                pendingSpeakText = clean;
                initTextToSpeech();
                return;
            }
            if (!ttsReady) {
                pendingSpeakText = clean;
                return;
            }
            try {
                textToSpeech.speak(clean, TextToSpeech.QUEUE_FLUSH, null, "ohc_reply");
            } catch (Exception ignored) {
            }
        });
    }

    private void stopSpeakingNative() {
        pendingSpeakText = null;
        runOnUiThread(() -> {
            if (textToSpeech != null) {
                try {
                    textToSpeech.stop();
                } catch (Exception ignored) {
                }
            }
        });
    }

    private void launchNativeVoiceRecognition() {
        stopSpeakingNative();
        runOnUiThread(() -> {
            Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
            intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
            intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "de-DE");
            intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "de-DE");
            intent.putExtra(RecognizerIntent.EXTRA_ONLY_RETURN_LANGUAGE_PREFERENCE, false);
            intent.putExtra(RecognizerIntent.EXTRA_PROMPT, "Offline Home – Sprich deinen Befehl…");
            try {
                startActivityForResult(intent, REQ_VOICE_RECOGNITION);
            } catch (ActivityNotFoundException ex) {
                notifyWebVoiceError("Auf diesem Gerät ist keine Android-Spracherkennung installiert.");
            }
        });
    }

    private void notifyWebVoiceResult(String text) {
        String safe = escapeJsString(text);
        runOnUiThread(() -> {
            if (webView != null) {
                webView.evaluateJavascript(
                        "window.__ohcNativeVoiceResult && window.__ohcNativeVoiceResult(" + safe + ");",
                        null
                );
            }
        });
    }

    private void notifyWebVoiceError(String msg) {
        String safe = escapeJsString(msg);
        runOnUiThread(() -> {
            if (webView != null) {
                webView.evaluateJavascript(
                        "window.__ohcNativeVoiceError && window.__ohcNativeVoiceError(" + safe + ");",
                        null
                );
            }
        });
    }

    private static String escapeJsString(String s) {
        if (s == null) return "\"\"";
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '\\': sb.append("\\\\"); break;
                case '"': sb.append("\\\""); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default: sb.append(c);
            }
        }
        sb.append("\"");
        return sb.toString();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_VOICE_RECOGNITION) {
            if (resultCode == RESULT_OK && data != null) {
                ArrayList<String> matches = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
                if (matches != null && !matches.isEmpty() && matches.get(0) != null && !matches.get(0).trim().isEmpty()) {
                    notifyWebVoiceResult(matches.get(0).trim());
                    return;
                }
            }
            notifyWebVoiceError("");
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_RECORD_AUDIO && pendingWebPermissionRequest != null) {
            if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                pendingWebPermissionRequest.grant(pendingWebPermissionRequest.getResources());
            } else {
                pendingWebPermissionRequest.deny();
            }
            pendingWebPermissionRequest = null;
        }
    }

    @Override
    public void onBackPressed() {
        if (offlineOverlay != null && offlineOverlay.getVisibility() == View.VISIBLE) {
            super.onBackPressed();
            return;
        }
        if (webView != null) {
            webView.evaluateJavascript(
                    "(function(){ return Boolean(window.__ohcHandleNativeBack && window.__ohcHandleNativeBack()); })()",
                    value -> {
                        if ("true".equals(value)) {
                            return;
                        }
                        if (webView.canGoBack()) {
                            webView.goBack();
                        } else {
                            MainActivity.super.onBackPressed();
                        }
                    }
            );
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (webView != null) {
            webView.onResume();
        }
        if (offlineOverlay != null && offlineOverlay.getVisibility() == View.VISIBLE) {
            loadConfiguredServer();
        }
    }

    @Override
    protected void onPause() {
        mainHandler.removeCallbacks(autoRetryRunnable);
        if (webView != null) {
            webView.onPause();
        }
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        mainHandler.removeCallbacks(autoRetryRunnable);
        if (textToSpeech != null) {
            try {
                textToSpeech.stop();
                textToSpeech.shutdown();
            } catch (Exception ignored) {
            }
            textToSpeech = null;
            ttsReady = false;
        }
        if (webView != null) {
            webView.destroy();
        }
        super.onDestroy();
    }

    private class NativeBridge {
        @JavascriptInterface
        public boolean isNativeApp() {
            return true;
        }

        @JavascriptInterface
        public String getAppVersion() {
            return "1.8.3";
        }

        @JavascriptInterface
        public void setTheme(String theme) {
            applyNativeTheme(theme);
        }

        @JavascriptInterface
        public void startVoiceRecognition() {
            launchNativeVoiceRecognition();
        }

        @JavascriptInterface
        public void speak(String text) {
            speakGerman(text);
        }

        @JavascriptInterface
        public void stopSpeaking() {
            stopSpeakingNative();
        }

        @JavascriptInterface
        public void openServerSettings() {
            showServerUrlDialog();
        }
    }
}
