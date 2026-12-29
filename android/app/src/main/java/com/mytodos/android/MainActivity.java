package com.mytodos.android;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.inputmethod.EditorInfo;
import android.webkit.SslErrorHandler;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebChromeClient;
import android.webkit.WebViewClient;
import android.webkit.JsPromptResult;
import android.webkit.JsResult;
import android.net.http.SslError;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.Locale;

public final class MainActivity extends Activity {
    private static final String PREFERENCES = "mytodos";
    private static final String SERVER_URL_KEY = "server_url";
    private static final String SERVER_CHANGE_SCHEME = "mytodos";
    private static final String SERVER_CHANGE_HOST = "change-server";
    private static final int BACKGROUND = Color.rgb(21, 28, 24);
    private static final int SURFACE = Color.rgb(30, 41, 35);
    private static final int TEXT = Color.rgb(228, 235, 230);
    private static final int MUTED = Color.rgb(154, 168, 160);
    private static final int GREEN = Color.rgb(57, 122, 86);

    private WebView webView;
    private URI serverUri;
    private String serverUrl;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Window window = getWindow();
        window.setStatusBarColor(BACKGROUND);
        window.setNavigationBarColor(BACKGROUND);

        serverUrl = getPreferences(MODE_PRIVATE).getString(SERVER_URL_KEY, null);
        if (serverUrl == null) {
            showServerForm("");
        } else {
            try {
                serverUri = parseHttpsUrl(serverUrl);
                showWebApp();
            } catch (IllegalArgumentException error) {
                serverUrl = null;
                showServerForm("Saved server address is invalid. Enter it again.");
            }
        }
    }

    private void showServerForm(String message) {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setGravity(Gravity.CENTER_VERTICAL);
        page.setPadding(dp(24), dp(32), dp(24), dp(32));
        page.setBackgroundColor(BACKGROUND);

        TextView title = new TextView(this);
        title.setText("Connect to your household");
        title.setTextColor(TEXT);
        title.setTextSize(26);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        page.addView(title, matchWrap());

        TextView description = new TextView(this);
        description.setText("Enter the HTTPS address where your MyTodos server is hosted.");
        description.setTextColor(MUTED);
        description.setTextSize(15);
        LinearLayout.LayoutParams descriptionParams = matchWrap();
        descriptionParams.topMargin = dp(10);
        page.addView(description, descriptionParams);

        EditText address = new EditText(this);
        address.setSingleLine(true);
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setImeOptions(EditorInfo.IME_ACTION_GO);
        address.setHint("https://todos.example.com");
        address.setTextColor(TEXT);
        address.setHintTextColor(MUTED);
        address.setText(serverUrl == null ? "" : serverUrl);
        address.setSelectAllOnFocus(true);
        address.setPadding(dp(14), 0, dp(14), 0);
        address.setBackground(rounded(SURFACE, dp(10)));
        LinearLayout.LayoutParams addressParams = matchWrap();
        addressParams.topMargin = dp(24);
        page.addView(address, addressParams);

        TextView error = new TextView(this);
        error.setText(message);
        error.setTextColor(Color.rgb(240, 143, 137));
        error.setTextSize(13);
        error.setVisibility(TextUtils.isEmpty(message) ? View.GONE : View.VISIBLE);
        LinearLayout.LayoutParams errorParams = matchWrap();
        errorParams.topMargin = dp(10);
        page.addView(error, errorParams);

        Button connect = new Button(this);
        connect.setText("Connect");
        connect.setTextColor(Color.WHITE);
        connect.setBackgroundTintList(android.content.res.ColorStateList.valueOf(GREEN));
        LinearLayout.LayoutParams connectParams = matchWrap();
        connectParams.topMargin = dp(18);
        page.addView(connect, connectParams);

        Runnable connectToServer = () -> {
            try {
                serverUri = parseHttpsUrl(address.getText().toString());
                serverUrl = serverUri.toString();
                getPreferences(MODE_PRIVATE).edit()
                    .putString(SERVER_URL_KEY, serverUrl)
                    .apply();
                showWebApp();
            } catch (IllegalArgumentException exception) {
                error.setText(exception.getMessage());
                error.setVisibility(View.VISIBLE);
            }
        };
        connect.setOnClickListener(view -> connectToServer.run());
        address.setOnEditorActionListener((view, actionId, event) -> {
            if (actionId == EditorInfo.IME_ACTION_GO) {
                connectToServer.run();
                return true;
            }
            return false;
        });

        if (serverUrl != null) {
            Button backToSignIn = new Button(this);
            backToSignIn.setText("Back to sign in");
            backToSignIn.setTextColor(TEXT);
            backToSignIn.setBackgroundTintList(
                android.content.res.ColorStateList.valueOf(SURFACE)
            );
            LinearLayout.LayoutParams backParams = matchWrap();
            backParams.topMargin = dp(8);
            page.addView(backToSignIn, backParams);
            backToSignIn.setOnClickListener(view -> showWebApp());
        }

        TextView privacy = new TextView(this);
        privacy.setText("The app only connects to the HTTPS server you enter. Use a trusted TLS certificate; self-signed certificates are not accepted.");
        privacy.setTextColor(MUTED);
        privacy.setTextSize(12);
        LinearLayout.LayoutParams privacyParams = matchWrap();
        privacyParams.topMargin = dp(20);
        page.addView(privacy, privacyParams);

        setScreen(page);
    }

    private void showWebApp() {
        if (webView == null) {
            createWebView();
        }

        ViewGroup oldParent = (ViewGroup) webView.getParent();
        if (oldParent != null) {
            oldParent.removeView(webView);
        }
        setScreen(webView);
        webView.loadUrl(serverUrl);
    }

    private void createWebView() {
        webView = new WebView(this);
        webView.setBackgroundColor(BACKGROUND);
        WebSettings settings = webView.getSettings();
        settings.setUserAgentString(settings.getUserAgentString() + " MyTodosAndroidApp");
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setSupportMultipleWindows(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            settings.setSafeBrowsingEnabled(true);
        }
        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onJsConfirm(
                WebView view, String url, String message, JsResult result
            ) {
                if (!isSameHttpsOrigin(Uri.parse(url))) {
                    result.cancel();
                    return true;
                }
                new AlertDialog.Builder(MainActivity.this)
                    .setTitle("MyTodos")
                    .setMessage(message)
                    .setPositiveButton("Confirm", (dialog, which) -> result.confirm())
                    .setNegativeButton("Cancel", (dialog, which) -> result.cancel())
                    .setOnCancelListener(dialog -> result.cancel())
                    .show();
                return true;
            }

            @Override
            public boolean onJsPrompt(
                WebView view,
                String url,
                String message,
                String defaultValue,
                JsPromptResult result
            ) {
                if (!isSameHttpsOrigin(Uri.parse(url))) {
                    result.cancel();
                    return true;
                }
                EditText input = new EditText(MainActivity.this);
                input.setSingleLine(true);
                input.setText(defaultValue);
                input.setSelection(input.length());
                input.setPadding(dp(20), dp(8), dp(20), dp(8));
                new AlertDialog.Builder(MainActivity.this)
                    .setTitle(message)
                    .setView(input)
                    .setPositiveButton("Save", (dialog, which) ->
                        result.confirm(input.getText().toString()))
                    .setNegativeButton("Cancel", (dialog, which) -> result.cancel())
                    .setOnCancelListener(dialog -> result.cancel())
                    .show();
                return true;
            }
        });
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return handleNavigation(request.getUrl());
            }

            @Override
            @SuppressWarnings("deprecation")
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return handleNavigation(Uri.parse(url));
            }

            @Override
            public void onReceivedSslError(
                WebView view, SslErrorHandler handler, SslError error
            ) {
                handler.cancel();
                Toast.makeText(
                    MainActivity.this,
                    "The server's HTTPS certificate is not trusted.",
                    Toast.LENGTH_LONG
                ).show();
            }

            @Override
            public void onReceivedError(
                WebView view, WebResourceRequest request, WebResourceError error
            ) {
                if (request.isForMainFrame()) {
                    Toast.makeText(
                        MainActivity.this,
                        "Unable to reach the MyTodos server. Check the address and connection.",
                        Toast.LENGTH_LONG
                    ).show();
                }
            }
        });
    }

    private boolean handleNavigation(Uri uri) {
        if (uri != null
            && SERVER_CHANGE_SCHEME.equalsIgnoreCase(uri.getScheme())
            && SERVER_CHANGE_HOST.equalsIgnoreCase(uri.getHost())
            && uri.getPort() == -1
            && TextUtils.isEmpty(uri.getPath())
            && uri.getQuery() == null
            && uri.getFragment() == null
            && uri.getEncodedUserInfo() == null) {
            showServerForm("");
            return true;
        }
        return !isSameHttpsOrigin(uri);
    }

    private boolean isSameHttpsOrigin(Uri uri) {
        return uri != null
            && "https".equalsIgnoreCase(uri.getScheme())
            && uri.getHost() != null
            && uri.getHost().equalsIgnoreCase(serverUri.getHost())
            && uri.getPort() == serverUri.getPort()
            && uri.getEncodedUserInfo() == null;
    }

    private URI parseHttpsUrl(String value) {
        String candidate = value == null ? "" : value.trim();
        try {
            URI uri = new URI(candidate);
            int port = uri.getPort();
            if (!"https".equalsIgnoreCase(uri.getScheme())
                || uri.getHost() == null
                || uri.getRawUserInfo() != null
                || uri.getRawQuery() != null
                || uri.getRawFragment() != null
                || port == 0
                || port > 65535) {
                throw new IllegalArgumentException();
            }
            return uri;
        } catch (URISyntaxException | IllegalArgumentException error) {
            throw new IllegalArgumentException(
                "Enter a valid HTTPS address, such as https://todos.example.com."
            );
        }
    }

    private void setScreen(View content) {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(BACKGROUND);
        root.addView(content, new FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
        ));
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            } else {
                view.setPadding(
                    insets.getSystemWindowInsetLeft(),
                    insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(),
                    insets.getSystemWindowInsetBottom()
                );
            }
            return insets;
        });
        setContentView(root);
    }

    private GradientDrawable rounded(int color, int radius) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(color);
        drawable.setCornerRadius(radius);
        drawable.setStroke(dp(1), Color.rgb(56, 71, 61));
        return drawable;
    }

    private LinearLayout.LayoutParams matchWrap() {
        return new LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        );
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
