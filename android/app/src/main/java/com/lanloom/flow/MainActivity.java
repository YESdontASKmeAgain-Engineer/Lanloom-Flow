package com.lanloom.flow;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.ProgressDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.provider.Settings;
import android.text.InputFilter;
import android.util.TypedValue;
import android.view.ContextThemeWrapper;
import android.view.Gravity;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.graphics.SurfaceTexture;
import android.view.TextureView;
import android.widget.CheckBox;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Lanloom Flow controller for Android tablets and phones.
 * One adaptive screen: connect with the PC's LAN address + six-digit PIN, then
 * view the remote desktop and drive it with touch, touchpad gestures, keyboard
 * or a paired hardware keyboard. Works against the Windows host's /ws and /file.
 */
public class MainActivity extends Activity implements RemoteView.Host {

    private static final int REQ_FILE = 4102;

    // Keep in sync with android/build_apk.py (VERSION_CODE / VERSION_NAME) and host.py
    // (APK_VERSION / ANDROID_VERSION_CODE) when the app changes.
    private static final int APP_VERSION_CODE = 34;
    private static final String APP_VERSION_NAME = "1.0.33";

    private Prefs prefs;
    private Handler main;
    private ExecutorService decodeExec;
    private LanClient client;
    private volatile boolean connected = false;
    private boolean connecting = false;
    private boolean remoteVisible = false;
    private boolean menuOpen = false;
    private boolean uploading = false;
    private boolean updateDownloading = false;
    private boolean settingsOpen = false;
    private boolean screenPending;
    private boolean recoveringScreen;
    private boolean awaitingFrame = false;
    private volatile int generation = 0;
    private int selectedScreenPos = 0;
    private int resolution;
    private int fps;
    private int quality;
    private String lang;
    private boolean dark;
    private Palette palette;

    private int framesInWindow = 0;
    private long statsStart = 0;
    private int lastFps = 0;
    private int lastKb = 0;

    private String msgKey = null;
    private String msgRaw = null;
    private int msgKind = 0;
    private String remoteStatusRaw = null;

    private final List<LanClient.ScreenInfo> screens = new ArrayList<>();
    private final Set<String> mods = new HashSet<>();
    private final Map<Integer, String> heldKeys = new HashMap<>();

    // views
    private View root;
    private ScrollView connectScroll;
    private LinearLayout connectContent;
    private TextView langBtn;
    private TextView themeBtn;
    private TextView updateBtn;
    private View hero;
    private TextView heroLogo;
    private TextView heroEyebrow;
    private TextView heroTitle;
    private TextView heroSubtitle;
    private LinearLayout connectCard;
    private TextView connectLabel;
    private TextView discoverBtn;
    private TextView lastDevice;
    private LanDiscovery discovery;
    private AlertDialog discoveryDialog;
    private String pairedAddress = "";
    private String pendingAddress = "";
    private String pendingPin = "";
    private TextView hostLabel;
    private EditText hostInput;
    private TextView pinLabel;
    private EditText pinInput;
    private TextView connectBtn;
    private TextView connectMsg;
    private TextView connectHint;
    private TextView connectFoot;
    private FrameLayout remotePanel;
    private LinearLayout remoteTop;
    private TextView backBtn;
    private View statusDot;
    private TextView remoteStatus;
    private TextView switchScreenBtn;
    private TextView settingsBtn;
    private FrameLayout stage;
    private RemoteView remoteView;
    private TextureView videoTexture;
    private TextView statsText;
    private TextView stageHint;
    private HorizontalScrollView bottomScroll;
    private LinearLayout remoteBottom;
    private TextView btnLeft;
    private TextView btnRight;
    private TextView btnFile;
    private TextView menuFab;
    private ImeEditText imeCatcher;
    private H264Decoder h264Decoder;
    private GlassControls glass;
    private int videoWidth, videoHeight;
    private static final String AVC_STREAM = "h264-au1";
    private boolean supportsAvc, tryingAvc, waitingForTexture, avcVisible;
    private boolean jpegBusy;
    private byte[] latestJpeg;
    private int pictureEpoch;
    private final VideoRecovery recovery = new VideoRecovery();
    private final Runnable retryAvc = () -> retryCurrentScreen();

    private void retryCurrentScreen() {
        if (client != null && VideoRecovery.canRetry(connected,foreground,screenPending,
                supportsAvc,prefs.jpegOnly(),tryingAvc)) {
            logH264("retry screen=" + (selectedScreenPos+1));
            beginVideo();
        }
    }

    private void resetVideoVisit() {
        if (main != null) main.removeCallbacks(retryAvc);
        recovery.reset();
    }

    private void videoAfterSwitch(boolean changed) {
        VideoRecovery.Action action = recovery.selected(changed,supportsAvc,prefs.jpegOnly(),tryingAvc);
        if (action == VideoRecovery.Action.UNCHANGED) return;
        main.removeCallbacks(retryAvc);
        pictureEpoch++;
        latestJpeg = null;
        framesInWindow = lastFps = 0;
        statsStart = 0;
        logH264("screen=" + (selectedScreenPos+1) + " action=" + action);
        if (action == VideoRecovery.Action.KEEP_JPEG) return;
        // Invalidate old codec callbacks as soon as the host confirms the change,
        // before the new preview, SPS/PPS or first keyframe can arrive.
        // Drop any warm-up still from the previous monitor without resetting input.
        if (avcVisible) remoteView.discardPreview();
        releaseDecoder();
        h264Fed = textureUpdates = 0;
        statsText.setText("H.264 …");
        if (action == VideoRecovery.Action.REQUEST_AVC) beginVideo();
        else if (!waitingForTexture) armVideoTimeout();
    }
    private int h264Fed, textureUpdates, videoKb;
    private final Runnable videoTimeout = () -> {
        if (connected && tryingAvc) fallbackJpeg("no texture update in 3 seconds");
    };
    private final Runnable jpegTimeout = () -> {
        if (connected && !tryingAvc) {
            statsText.setText(tr("noPicture"));
            showStageHint(tr("noPicture"));
            if (client != null) client.requestFrame();
        }
    };

    private final Runnable hideHintRunnable = new Runnable() {
        @Override
        public void run() {
            if (!uploading) {
                stageHint.setVisibility(View.GONE);
            }
        }
    };

    private final Runnable frameTimeout = new Runnable() {
        @Override
        public void run() {
            if (!awaitingFrame || !connected) {
                return;
            }
            awaitingFrame = false;
            generation++;
            connected = false;
            connecting = false;
            main.removeCallbacks(connectTimeout);
            cleanupClient();
            hideIme();
            showConnectPanel();
            connectBtn.setEnabled(true);
            setConnectMsgKey("frameTimeout", 1);
        }
    };

    private final Runnable connectTimeout = new Runnable() {
        @Override
        public void run() {
            if (!connecting || connected) {
                return;
            }
            generation++;
            connecting = false;
            cleanupClient();
            connectBtn.setEnabled(true);
            setConnectMsgKey("noServer", 1);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        installCrashHandler();
        prefs = new Prefs(this);
        lang = prefs.getLang();
        dark = prefs.isDark();
        // Show any previous crash report before inflating the layout, so a crash
        // during startup can still surface its stack trace on the next launch.
        if (showCrashReportIfAny()) {
            return;
        }
        resolution = prefs.getResolution();
        fps = prefs.getFps();
        quality = prefs.getQuality();
        main = new Handler(Looper.getMainLooper());
        decodeExec = Executors.newSingleThreadExecutor(runnable -> {
            Thread thread = new Thread(runnable, "lanloom-decode");
            thread.setDaemon(true);
            return thread;
        });
        setContentView(R.layout.activity_main);
        bindViews();
        tuneLayoutForScreen();
        setupListeners();
        hostInput.setText(prefs.getHost());
        pairedAddress = endpoint(prefs.getHost());
        pinInput.setText(prefs.getPin());
        hostInput.addTextChangedListener(new android.text.TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) { }
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) { }
            @Override public void afterTextChanged(android.text.Editable text) {
                if (!pairedAddress.isEmpty() && !pairedAddress.equals(endpoint(text.toString()))) {
                    pinInput.setText("");
                    pairedAddress = "";
                }
            }
        });
        applyPalette();
        applyLanguage();
        updateTools();
        updateModeUi();
        showConnectPanel();
        uiStore = new UiSync(getFilesDir(), APP_VERSION_CODE);
        renderUi(UiBundle.current);
    }

    /** Keeps the stack trace of a fatal error so the next launch can show it to the user. */
    private void installCrashHandler() {
        final Thread.UncaughtExceptionHandler previous = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((thread, error) -> {
            try (FileOutputStream out = openFileOutput("last_crash.txt", MODE_PRIVATE)) {
                StringWriter buffer = new StringWriter();
                PrintWriter writer = new PrintWriter(buffer);
                writer.println("thread: " + thread.getName());
                error.printStackTrace(writer);
                writer.flush();
                out.write(buffer.toString().getBytes(StandardCharsets.UTF_8));
            } catch (Throwable ignored) {
                // never mask the original crash
            }
            if (previous != null) {
                previous.uncaughtException(thread, error);
            } else {
                android.os.Process.killProcess(android.os.Process.myPid());
                System.exit(10);
            }
        });
    }

    private boolean showCrashReportIfAny() {
        try {
            final File report = new File(getFilesDir(), "last_crash.txt");
            if (!report.isFile()) {
                return false;
            }
            byte[] raw = java.nio.file.Files.readAllBytes(report.toPath());
            report.delete();
            final String text = new String(raw, StandardCharsets.UTF_8).trim();
            if (text.isEmpty()) {
                return false;
            }
            Context themed = new ContextThemeWrapper(this,
                    dark ? android.R.style.Theme_Material_Dialog_Alert : android.R.style.Theme_Material_Light_Dialog_Alert);
            new AlertDialog.Builder(themed)
                    .setTitle(tr("crashReportTitle"))
                    .setMessage(text)
                    .setPositiveButton(tr("copy"), (dialog, which) -> {
                        try {
                            ClipboardManager clipboard = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                            if (clipboard != null) {
                                clipboard.setPrimaryClip(ClipData.newPlainText("Lanloom crash", text));
                                Toast.makeText(this, tr("copyDone"), Toast.LENGTH_SHORT).show();
                            }
                        } catch (Throwable ignored) {
                            // clipboard may be restricted by the system
                        }
                    })
                    .setNegativeButton(tr("close"), null)
                    .show();
            return true;
        } catch (Throwable ignored) {
            // showing the report must never break startup
            return false;
        }
    }

    private void bindViews() {
        root = findViewById(R.id.root);
        connectScroll = findViewById(R.id.connectScroll);
        connectContent = findViewById(R.id.connectContent);
        langBtn = findViewById(R.id.langBtn);
        themeBtn = findViewById(R.id.themeBtn);
        updateBtn = findViewById(R.id.updateBtn);
        hero = findViewById(R.id.hero);
        heroLogo = findViewById(R.id.heroLogo);
        heroEyebrow = findViewById(R.id.heroEyebrow);
        heroTitle = findViewById(R.id.heroTitle);
        heroSubtitle = findViewById(R.id.heroSubtitle);
        connectCard = findViewById(R.id.connectCard);
        connectLabel = findViewById(R.id.connectLabel);
        discoverBtn = findViewById(R.id.discoverBtn);
        lastDevice = findViewById(R.id.lastDevice);
        discoverBtn.setOnClickListener(v -> showDiscovery());
        lastDevice.setOnClickListener(v -> chooseAddress(prefs.getHost(), prefs.lastDeviceId()));
        hostLabel = findViewById(R.id.hostLabel);
        hostInput = findViewById(R.id.hostInput);
        pinLabel = findViewById(R.id.pinLabel);
        pinInput = findViewById(R.id.pinInput);
        connectBtn = findViewById(R.id.connectBtn);
        connectMsg = findViewById(R.id.connectMsg);
        connectHint = findViewById(R.id.connectHint);
        connectFoot = findViewById(R.id.connectFoot);
        remotePanel = findViewById(R.id.remotePanel);
        remoteTop = findViewById(R.id.remoteTop);
        backBtn = findViewById(R.id.backBtn);
        statusDot = findViewById(R.id.statusDot);
        remoteStatus = findViewById(R.id.remoteStatus);
        switchScreenBtn = findViewById(R.id.switchScreenBtn);
        settingsBtn = findViewById(R.id.settingsBtn);
        stage = findViewById(R.id.stage);
        remoteView = findViewById(R.id.remoteView);
        videoTexture = findViewById(R.id.videoTexture);
        remoteView.bindTexture(videoTexture, prefs.displayMode());
        videoTexture.setSurfaceTextureListener(new TextureView.SurfaceTextureListener() {
            @Override public void onSurfaceTextureAvailable(SurfaceTexture texture, int width, int height) {
                if (connected && tryingAvc && waitingForTexture) requestVideo();
            }

            @Override public void onSurfaceTextureSizeChanged(SurfaceTexture texture, int width, int height) { }

            @Override public boolean onSurfaceTextureDestroyed(SurfaceTexture texture) {
                if (tryingAvc && connected) {
                    waitingForTexture = true;
                    main.removeCallbacks(videoTimeout);
                    releaseDecoder();
                    if (client != null) client.stopStream();
                }
                return true;
            }

            @Override public void onSurfaceTextureUpdated(SurfaceTexture texture) {
                if (!tryingAvc || h264Decoder == null || h264Fed == 0 || !h264Decoder.hasRenderedOutput()) return;
                if (!avcVisible) {
                    avcVisible = true;
                    remoteView.setRenderFrame(false);
                    logH264("first texture update, received=" + h264Fed);
                    framesInWindow = 0;
                    statsStart = 0;
                    lastFps = 0;
                }
                textureUpdates++;
                armVideoTimeout();
                onFrameShown(videoKb);
            }
        });
        statsText = findViewById(R.id.statsText);
        stageHint = findViewById(R.id.stageHint);
        bottomScroll = findViewById(R.id.bottomScroll);
        remoteBottom = findViewById(R.id.remoteBottom);
        btnLeft = findViewById(R.id.btnLeft);
        btnRight = findViewById(R.id.btnRight);
        btnFile = findViewById(R.id.btnFile);
        menuFab = findViewById(R.id.menuFab);
        imeCatcher = findViewById(R.id.imeCatcher);
        remoteView.setHost(this);
        glass = new GlassControls(remoteView, backBtn, settingsBtn, btnLeft, btnRight, btnFile,
                switchScreenBtn, menuFab);
    }

    private WindowLayout adaptive;

    private void tuneLayoutForScreen() {
        adaptive = new WindowLayout(this, prefs, () -> {
            if (adaptive.tucked()) menuOpen = false;
            refreshScreens();
            applyMenuVisibility();
        });
    }

    @Override public void onConfigurationChanged(android.content.res.Configuration config) {
        super.onConfigurationChanged(config);
        if (adaptive != null) {
            root.requestApplyInsets();
            adaptive.schedule();
        }
    }

    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (!focused && remoteView != null) remoteView.cancelGestures();
        if (!focused && adaptive != null) adaptive.cancelDrag();
        if (focused && remoteVisible && !settingsOpen) setFullscreenImmersive(true);
    }

    @Override public boolean dispatchTouchEvent(android.view.MotionEvent event) {
        // Observe ownership before Android dispatches to the controls. Keep native clicks intact.
        if (remoteVisible && connected && remoteView != null) remoteView.trackTouch(event);
        return super.dispatchTouchEvent(event);
    }

    @Override public boolean dispatchGenericMotionEvent(android.view.MotionEvent event) {
        if (remoteVisible && connected && remoteView != null && remoteView.finishOverControl(event)) return true;
        return super.dispatchGenericMotionEvent(event);
    }

    private void setupListeners() {
        switchScreenBtn.setOnClickListener(v -> switchToNextScreen());
        // WindowLayout reserves room for both rows and the display cutout.

        langBtn.setOnClickListener(v -> {
            lang = "en".equals(lang) ? "zh" : "en";
            prefs.setLang(lang);
            applyLanguage();
            updateTools();
        });
        themeBtn.setOnClickListener(v -> {
            dark = !dark;
            prefs.setDark(dark);
            applyPalette();
            applyLanguage();
            updateTools();
        });
        updateBtn.setOnClickListener(v -> checkForUpdates());

        pinInput.setFilters(new InputFilter[]{new InputFilter.LengthFilter(6)});
        pinInput.setOnEditorActionListener((v, actionId, event) -> {
            if (actionId == EditorInfo.IME_ACTION_GO || actionId == EditorInfo.IME_ACTION_DONE) {
                startConnect();
                return true;
            }
            return false;
        });
        hostInput.setOnEditorActionListener((v, actionId, event) -> {
            if (actionId == EditorInfo.IME_ACTION_NEXT) {
                pinInput.requestFocus();
                return true;
            }
            return false;
        });
        connectBtn.setOnClickListener(v -> startConnect());
        backBtn.setOnClickListener(v -> disconnectToConnect(true));
        settingsBtn.setOnClickListener(v -> showSettingsDialog());
        menuFab.setOnClickListener(v -> {
            if (adaptive.tucked()) adaptive.restore();
            else toggleMenu();
        });

        btnLeft.setOnClickListener(v -> {
            LanClient c = client;
            if (connected && c != null) {
                c.mouseHere("click", "left");
            }
        });
        btnRight.setOnClickListener(v -> {
            LanClient c = client;
            if (connected && c != null) {
                c.mouseHere("click", "right");
            }
        });
        btnFile.setOnClickListener(v -> {
            if (!connected || client == null || uploading) {
                return;
            }
            Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            intent.setType("*/*");
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            try {
                startActivityForResult(intent, REQ_FILE);
            } catch (Exception error) {
                Toast.makeText(this, tr("uploadFailed"), Toast.LENGTH_SHORT).show();
            }
        });

        imeCatcher.setSink(new ImeEditText.Sink() {
            @Override
            public void onCommitText(String text) {
                LanClient c = client;
                if (connected && c != null && text != null && !text.isEmpty()) {
                    c.typeText(text);
                }
            }

            @Override
            public void onDeleteBackward() {
                sendNamedKeyTap("Backspace");
            }

            @Override
            public void onImeKey(int keyCode) {
                String name = specialKeyName(keyCode);
                if ("Backspace".equals(name) || "Enter".equals(name) || "Escape".equals(name) || "Tab".equals(name)
                        || (name != null && name.startsWith("Arrow"))) {
                    sendNamedKeyTap(name);
                }
            }
        });
    }

    // ---------------------------------------------------------------- palette

    private static Palette lightPalette() {
        Palette p = new Palette();
        p.bgStart = 0xFFF7F8FC;
        p.bgEnd = 0xFFE9EDF7;
        p.bgSolid = 0xFFF2F4FA;
        p.remoteBg = 0xFFEEF1F7;
        p.card = 0xCCFFFFFF;
        p.cardSolid = 0xFFFFFFFF;
        p.cardStroke = 0x99FFFFFF;
        p.ink = 0xFF1B1E26;
        p.muted = 0xFF6B7280;
        p.faint = 0xFF8A91A0;
        p.inputBg = 0xFFF1F3F8;
        p.inputStroke = 0xFFE2E6EF;
        p.accent = 0xFF5B74F0;
        p.primaryStart = 0xFF728CF8;
        p.primaryEnd = 0xFF55CEB9;
        p.onPrimary = 0xFFFFFFFF;
        p.chipBg = 0xFFFFFFFF;
        p.chipStroke = 0xFFE1E6F0;
        p.chipText = 0xFF4A5366;
        p.good = 0xFF2F9E75;
        p.danger = 0xFFC2504F;
        p.stage = 0xFF0B0E14;
        p.statsBg = 0x99000000;
        p.statsText = 0xFFFFFFFF;
        p.overlayBg = 0xCC1B2130;
        p.overlayText = 0xFFFFFFFF;
        p.dotIdle = 0xFFB6BDCB;
        return p;
    }

    private static Palette darkPalette() {
        Palette p = new Palette();
        p.bgStart = 0xFF0F1219;
        p.bgEnd = 0xFF141A27;
        p.bgSolid = 0xFF101420;
        p.remoteBg = 0xFF0B0E15;
        p.card = 0xE61A2030;
        p.cardSolid = 0xFF1B2130;
        p.cardStroke = 0x14FFFFFF;
        p.ink = 0xFFF2F4FA;
        p.muted = 0xFF9AA3B6;
        p.faint = 0xFF77808F;
        p.inputBg = 0xFF111827;
        p.inputStroke = 0xFF2A3346;
        p.accent = 0xFF8EA2FF;
        p.primaryStart = 0xFF728CF8;
        p.primaryEnd = 0xFF5AD6C4;
        p.onPrimary = 0xFFFFFFFF;
        p.chipBg = 0xFF1A2030;
        p.chipStroke = 0xFF2C3548;
        p.chipText = 0xFFB8C0D2;
        p.good = 0xFF5AD6A8;
        p.danger = 0xFFF08A88;
        p.stage = 0xFF05070B;
        p.statsBg = 0x99000000;
        p.statsText = 0xFFFFFFFF;
        p.overlayBg = 0xE61B2130;
        p.overlayText = 0xFFFFFFFF;
        p.dotIdle = 0xFF4A5468;
        return p;
    }

    private void applyPalette() {
        palette = dark ? darkPalette() : lightPalette();
        Window window = getWindow();
        window.setStatusBarColor(palette.bgSolid);
        window.setNavigationBarColor(palette.bgSolid);
        View decor = window.getDecorView();
        int flags = decor.getSystemUiVisibility();
        if (dark) {
            flags &= ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
        } else {
            flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
        }
        if (dark) {
            flags &= ~View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        } else {
            flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        }
        decor.setSystemUiVisibility(flags);

        root.setBackground(new GradientDrawable(GradientDrawable.Orientation.TL_BR,
                new int[]{palette.bgStart, palette.bgEnd}));
        heroLogo.setBackground(Ui.gradient(this, palette.primaryStart, palette.primaryEnd, 20f));
        heroLogo.setElevation(Ui.dp(this, 8));
        heroLogo.setTextColor(palette.onPrimary);
        heroEyebrow.setTextColor(palette.accent);
        heroTitle.setTextColor(palette.ink);
        heroSubtitle.setTextColor(palette.muted);

        connectCard.setBackground(Ui.roundStroke(this, palette.card, 26f, palette.cardStroke, 1f));
        connectCard.setElevation(Ui.dp(this, 10));
        connectLabel.setTextColor(palette.ink);
        hostLabel.setTextColor(palette.muted);
        pinLabel.setTextColor(palette.muted);
        for (EditText input : new EditText[]{hostInput, pinInput}) {
            input.setBackground(Ui.roundStroke(this, palette.inputBg, 14f, palette.inputStroke, 1f));
            input.setTextColor(palette.ink);
            input.setHintTextColor(palette.faint);
            int ph = Ui.dp(this, 14);
            int pv = Ui.dp(this, 13);
            input.setPadding(ph, pv, ph, pv);
        }
        connectBtn.setBackground(Ui.gradient(this, palette.primaryStart, palette.primaryEnd, 18f));
        connectBtn.setTextColor(palette.onPrimary);
        connectBtn.setElevation(Ui.dp(this, 4));
        connectHint.setTextColor(palette.muted);
        connectFoot.setTextColor(palette.faint);
        renderConnectMsg();

        styleChip(langBtn, false);
        styleChip(themeBtn, false);
        styleChip(updateBtn, false);
        styleChip(discoverBtn, false);
        lastDevice.setTextColor(palette.ink);
        lastDevice.setBackground(Ui.roundStroke(this, palette.inputBg, 14f, palette.inputStroke, 1f));
        int recentPad = Ui.dp(this, 12);
        lastDevice.setPadding(recentPad, recentPad, recentPad, recentPad);

        remotePanel.setBackgroundColor(palette.remoteBg);
        remoteTop.setBackground(null);
        bottomScroll.setBackground(null);
        remoteBottom.setBackground(null);
        stage.setBackgroundColor(palette.stage);
        for (TextView label : new TextView[]{remoteStatus, statsText, stageHint}) {
            label.setBackground(null);
            label.setTextColor(0xfff9fbff);
            label.setShadowLayer(Ui.dp(this, 3), 0, Ui.dp(this, 1), 0xfa091421);
        }
        if (remoteVisible) setFullscreenImmersive(true);
        updateStatusDot();
        updateModeUi();
    }

    private void styleChip(TextView chip, boolean active) {
        if (chip == null || palette == null) {
            return;
        }
        if (active) {
            chip.setBackground(Ui.gradient(this, palette.primaryStart, palette.primaryEnd, 14f));
            chip.setTextColor(palette.onPrimary);
        } else {
            chip.setBackground(Ui.roundStroke(this, palette.chipBg, 14f, palette.chipStroke, 1f));
            chip.setTextColor(palette.chipText);
        }
    }

    private String tr(String key) {
        return Strings.t(lang, key);
    }

    private void applyLanguage() {
        heroEyebrow.setText(tr("eyebrow"));
        heroTitle.setText(tr("title"));
        heroSubtitle.setText(tr("subtitle"));
        connectLabel.setText(tr("connect"));
        discoverBtn.setText(tr("findPc"));
        refreshLastDevice();
        hostLabel.setText(tr("hostLabel"));
        hostInput.setHint(tr("hostHint"));
        pinLabel.setText(tr("pinLabel"));
        pinInput.setHint(tr("pinHint"));
        connectBtn.setText(connecting ? tr("connecting") : tr("connectBtn"));
        connectHint.setText(tr("connectHint"));
        connectFoot.setText(tr("connectFoot"));

        settingsBtn.setText(tr("settings"));
        backBtn.setContentDescription(tr("leaveRemote"));
        menuFab.setContentDescription(tr(adaptive.tucked() ? "dockRestore" : menuOpen ? "menuHide" : "menuShow"));
        updateBtn.setText(tr("update"));
        btnLeft.setText(tr("btnLeft"));
        btnRight.setText(tr("btnRight"));
        btnFile.setText(tr("file"));
        refreshRemoteStatus();
        renderConnectMsg();
        refreshScreens();
    }

    private void updateTools() {
        langBtn.setText("en".equals(lang) ? "中" : "EN");
        themeBtn.setText(dark ? "☀" : "☾");
    }

    private void updateStatusDot() {
        if (statusDot != null && palette != null) {
            statusDot.setBackground(Ui.oval(this, connected ? palette.good : palette.dotIdle));
        }
    }

    private void refreshRemoteStatus() {
        if (remoteStatus == null) {
            return;
        }
        String text;
        if (remoteStatusRaw != null && !remoteStatusRaw.isEmpty()) {
            text = remoteStatusRaw;
        } else if (connected) {
            text = tr("connected");
        } else if (connecting) {
            text = tr("connectingStatus");
        } else {
            text = tr("disconnected");
        }
        remoteStatus.setText(text);
    }

    private void setRemoteStatus(String raw) {
        remoteStatusRaw = raw;
        refreshRemoteStatus();
    }

    // ---------------------------------------------------------------- messages

    private void setConnectMsgKey(String key, int kind) {
        msgKey = key;
        msgRaw = null;
        msgKind = kind;
        renderConnectMsg();
    }

    private void setConnectMsgRaw(String text, int kind) {
        msgKey = null;
        msgRaw = text == null ? "" : text;
        msgKind = kind;
        renderConnectMsg();
    }

    private void renderConnectMsg() {
        if (connectMsg == null || palette == null) {
            return;
        }
        String text = msgKey != null ? tr(msgKey) : (msgRaw == null ? "" : msgRaw);
        connectMsg.setText(text);
        if (msgKind == 1) {
            connectMsg.setTextColor(palette.danger);
        } else if (msgKind == 2) {
            connectMsg.setTextColor(palette.good);
        } else {
            connectMsg.setTextColor(palette.muted);
        }
    }

    // ---------------------------------------------------------------- panels

    private void showConnectPanel() {
        remoteVisible = false;
        menuOpen = false;
        setFullscreenImmersive(false);
        remotePanel.setVisibility(View.GONE);
        connectScroll.setVisibility(View.VISIBLE);
        remoteView.clearBitmap();
        glass.clear();
        main.removeCallbacks(hideHintRunnable);
        stageHint.setVisibility(View.GONE);
        screens.clear();
        selectedScreenPos = 0;
        resetScreenRequest();
        refreshScreens();
        statsText.setText("—");
        frameTimeoutReset();
        updateStatusDot();
        refreshRemoteStatus();
    }

    private void showRemotePanel() {
        remoteVisible = true;
        connectScroll.setVisibility(View.GONE);
        remotePanel.setVisibility(View.VISIBLE);
        remoteStatusRaw = null;
        refreshRemoteStatus();
        closeMenu();
        setFullscreenImmersive(true);
    }

    private void frameTimeoutReset() {
        awaitingFrame = false;
        main.removeCallbacks(frameTimeout);
        main.removeCallbacks(connectTimeout);
    }

    // ---------------------------------------------------------------- nearby PCs

    private static String endpoint(String raw) {
        String[] parsed = LanClient.parseAddress(raw);
        return parsed == null ? "" : parsed[0].toLowerCase(Locale.ROOT) + ":" + parsed[1];
    }

    private static String shortTag(String id) {
        return id.length() == 24 ? "  #" + id.substring(18).toUpperCase(Locale.ROOT) : "";
    }

    private void refreshLastDevice() {
        String previous = prefs.getHost();
        lastDevice.setVisibility(previous.isEmpty() ? View.GONE : View.VISIBLE);
        if (!previous.isEmpty()) {
            String name = prefs.lastDeviceName();
            lastDevice.setText(tr("lastDevice") + "  ·  " + (name.isEmpty() ? previous : name)
                    + shortTag(prefs.lastDeviceId()) + (name.isEmpty() ? "" : "\n" + endpoint(previous)));
        }
    }

    private void chooseAddress(String address, String id) {
        if (connecting || connected) return;
        boolean same = endpoint(address).equals(endpoint(prefs.getHost()))
                && (prefs.lastDeviceId().isEmpty() || prefs.lastDeviceId().equals(id));
        hostInput.setText(address);
        // A LAN announcement is not authentication. Never send a stored code to a new address.
        pairedAddress = same ? endpoint(address) : "";
        pinInput.setText(same ? prefs.getPin() : "");
        pinInput.setSelection(pinInput.length());
        pinInput.requestFocus();
        setConnectMsgKey(same ? "lastDevice" : "selectedHost", 0);
    }

    private void stopDiscovery() {
        if (discovery != null) discovery.stop();
        discovery = null;
    }

    private void showDiscovery() {
        if (connecting || connected || discoveryDialog != null) return;
        hideKeyboardForInputs();
        Context themed = new ContextThemeWrapper(this,
                dark ? android.R.style.Theme_Material_Dialog_Alert : android.R.style.Theme_Material_Light_Dialog_Alert);
        int pad = Ui.dp(this, 18);
        LinearLayout box = new LinearLayout(themed);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, 0, pad, pad / 2);
        TextView status = dialogLabel(themed, tr("listening"), 6);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        box.addView(status);
        LinearLayout rows = new LinearLayout(themed);
        rows.setOrientation(LinearLayout.VERTICAL);
        box.addView(rows);
        ScrollView scroll = new ScrollView(themed);
        scroll.addView(box);
        AlertDialog dialog = new AlertDialog.Builder(themed).setTitle(tr("nearby"))
                .setView(scroll).setNegativeButton(tr("close"), null)
                .setPositiveButton(tr("retryFind"), null)
                .setNeutralButton(tr("manual"), (d, which) -> hostInput.requestFocus()).create();
        discoveryDialog = dialog;
        dialog.setOnDismissListener(d -> {
            if (discoveryDialog == dialog) {
                stopDiscovery();
                discoveryDialog = null;
            }
        });
        dialog.show();
        Runnable listen = () -> {
            stopDiscovery();
            rows.removeAllViews();
            status.setText(tr("listening"));
            LanDiscovery search = new LanDiscovery(this);
            discovery = search;
            search.start(new LanDiscovery.Listener() {
                @Override public void found(LanDiscovery.Pc pc) {
                    if (search != discovery || !dialog.isShowing()) return;
                    status.setText(tr("foundHint"));
                    String remembered = prefs.lastDeviceId();
                    boolean last = !remembered.isEmpty() ? remembered.equals(pc.id)
                            : endpoint(prefs.getHost()).equals(pc.address);
                    LinearLayout row = new LinearLayout(themed);
                    row.setOrientation(LinearLayout.VERTICAL);
                    row.setPadding(pad, pad * 2 / 3, pad, pad * 2 / 3);
                    row.setFocusable(true);
                    row.setBackground(Ui.roundStroke(themed, last ? palette.chipBg : palette.inputBg,
                            14f, last ? palette.accent : palette.inputStroke, 1f));
                    TextView name = new TextView(themed);
                    name.setTextSize(16);
                    name.setTextColor(palette.ink);
                    name.setTypeface(null, android.graphics.Typeface.BOLD);
                    name.setText(pc.name + shortTag(pc.id));
                    if (last) {
                        TextView badge = dialogLabel(themed, tr("lastDevice"), 0);
                        badge.setTextColor(palette.accent);
                        row.addView(badge);
                    }
                    row.addView(name);
                    row.addView(dialogLabel(themed, pc.address, 4));
                    row.addView(dialogLabel(themed, pc.mac.isEmpty() ? tr("macPrivate") : "MAC  " + pc.mac, 2));
                    row.setOnClickListener(v -> {
                        dialog.dismiss();
                        chooseAddress(pc.address, pc.id);
                    });
                    LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
                    lp.topMargin = Ui.dp(themed, 10);
                    rows.addView(row, last ? 0 : rows.getChildCount(), lp);
                }
                @Override public void finished(boolean failed) {
                    if (search != discovery || !dialog.isShowing()) return;
                    if (rows.getChildCount() == 0) status.setText(tr(failed ? "scanFailed" : "noDevices"));
                }
            });
        };
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> listen.run());
        listen.run();
    }

    private boolean foreground;
    @Override protected void onStart() {
        super.onStart();
        foreground = true;
        if (uiStore != null) syncUi(false);
    }

    @Override protected void onStop() {
        foreground = false;
        if (main != null) main.removeCallbacks(periodicUi);
        if (discoveryDialog != null) discoveryDialog.dismiss();
        stopDiscovery();
        super.onStop();
    }

    // ---------------------------------------------------------------- connect

    private void startConnect() {
        if (connecting || connected) {
            return;
        }
        String hostText = hostInput.getText().toString().trim();
        String pinText = pinInput.getText().toString().trim();
        String[] parsed = LanClient.parseAddress(hostText);
        if (parsed == null) {
            setConnectMsgKey("badAddress", 1);
            hostInput.requestFocus();
            return;
        }
        if (!pinText.matches("\\d{6}")) {
            setConnectMsgKey("badPin", 1);
            pinInput.requestFocus();
            return;
        }
        hideKeyboardForInputs();
        final int gen = ++generation;
        connecting = true;
        awaitingFrame = false;
        remoteStatusRaw = null;
        connectBtn.setEnabled(false);
        connectBtn.setText(tr("connecting"));
        setConnectMsgKey("connecting", 0);
        pendingAddress = hostText;
        pendingPin = pinText;
        final LanClient fresh = new LanClient(parsed[0], Integer.parseInt(parsed[1]), pinText, makeListener(gen));
        client = fresh;
        fresh.connect();
        main.removeCallbacks(connectTimeout);
        main.postDelayed(connectTimeout, 9000);
    }

    private LanClient.Listener makeListener(final int gen) {
        return new LanClient.Listener() {
            @Override
            public void onPaired(final String version, final List<LanClient.ScreenInfo> list, final List<String> codecs) {
                main.post(() -> {
                    if (gen != generation) {
                        return;
                    }
                    handlePaired(version, list, codecs);
                });
            }

            @Override
            public void onVideo(final int width, final int height, final String sps, final String pps) {
                main.post(() -> {
                    if (gen == generation && connected && tryingAvc && !waitingForTexture) {
                        onH264Video(width, height, sps, pps);
                    }
                });
            }

            @Override
            public void onFrame(byte[] data) {
                if (gen != generation) {
                    return;
                }
                main.post(() -> {
                    if (gen != generation) {
                        return;
                    }
                    if (!connected || data.length < 2) return;
                    if ((data[0] & 255) == 255 && (data[1] & 255) == 216) {
                        // Both the warm-up still and compatibility stream are ordinary JPEGs.
                        if (!avcVisible) decodeFrame(gen, data);
                    } else if (tryingAvc && !waitingForTexture && h264Decoder != null) {
                        feedH264(data);
                    }
                });
            }

            @Override
            public void onError(final String code, final String message) {
                main.post(() -> {
                    if (gen != generation) {
                        return;
                    }
                    handleSocketError(code, message);
                });
            }

            @Override
            public void onClosed(final String reason) {
                main.post(() -> {
                    if (gen != generation) {
                        return;
                    }
                    handleSocketClosed(reason);
                });
            }

            @Override
            public void onSettingsAck(int fpsAck, int resolutionAck) {
                // accepted silently
            }

            @Override
            public void onScreenSelected(final int selected, final List<LanClient.ScreenInfo> list) {
                main.post(() -> {
                    if (gen != generation) {
                        return;
                    }
                    if (!connected || !remoteVisible) return;
                    resetScreenRequest();
                    int position = LanClient.ScreenInfo.positionOf(list, selected);
                    if (position < 0) {
                        showStageHint(tr("screenRetry"));
                        refreshScreens();
                        return;
                    }
                    boolean changed = selectedScreenPos >= screens.size() || screens.get(selectedScreenPos).index != selected;
                    screens.clear();
                    screens.addAll(list);
                    selectedScreenPos = position;
                    refreshScreens();
                    videoAfterSwitch(changed);
                    LanClient.ScreenInfo screen = screens.get(position);
                    if (!uploading) {
                        showStageHint(tr("screenPattern")
                                .replace("{n}", String.valueOf(position + 1))
                                .replace("{w}", String.valueOf(screen.width))
                                .replace("{h}", String.valueOf(screen.height)));
                        main.removeCallbacks(hideHintRunnable);
                        main.postDelayed(hideHintRunnable, 1300);
                    }
                });
            }
        };
    }

    private void cleanupClient() {
        resetVideoVisit();
        resetScreenRequest();
        pendingPin = "";
        LanClient old = client;
        client = null;
        if (old != null) {
            try {
                old.disconnect();
            } catch (Exception ignored) {
                // already gone
            }
        }
        jpegBusy = false;
        latestJpeg = null;
        stopKeepAliveService();
        stopH264();
    }

    private void handlePaired(String version, List<LanClient.ScreenInfo> list, List<String> codecs) {
        main.removeCallbacks(connectTimeout);
        connecting = false;
        connected = true;
        awaitingFrame = false;
        remoteStatusRaw = null;
        screens.clear();
        screens.addAll(list);
        selectedScreenPos = 0;
        prefs.rememberPaired(pendingAddress, pendingPin, client.pairedId(), client.pairedName());
        syncUi(false);
        hostInput.setText(pendingAddress);
        pairedAddress = endpoint(pendingAddress);
        pinInput.setText(pendingPin);
        pendingPin = "";
        refreshLastDevice();
        setConnectMsgKey("connecting", 0);
        hideKeyboardForInputs();
        showRemotePanel();
        updateStatusDot();
        refreshRemoteStatus();
        resetScreenRequest();
        refreshScreens();
        framesInWindow = 0;
        statsStart = 0;
        lastFps = 0;
        lastKb = 0;
        statsText.setText("—");
        sendCurrentSettings();
        updateModeUi();
        showStageHint(tr("hintTouch"));
        startKeepAliveService();
        supportsAvc = codecs != null && codecs.contains(AVC_STREAM);
        logH264("app=" + APP_VERSION_NAME + " host supports AU=" + supportsAvc);
        beginVideo();
    }

    private void handleSocketError(String code, String message) {
        String shown = message == null || message.isEmpty() ? tr("noServer") : message;
        if (!connected) {
            connecting = false;
            generation++;
            cleanupClient();
            connectBtn.setEnabled(true);
            connectBtn.setText(tr("connectBtn"));
            setConnectMsgRaw(shown, 1);
            return;
        }
        if ("CAPTURE".equals(code)) {
            if (tryingAvc) fallbackJpeg("capture: " + shown);
            else showStageHint(shown);
        } else if ("SCREEN_UNAVAILABLE".equals(code)) {
            boolean retryPrimary = screenPending && !recoveringScreen;
            resetScreenRequest();
            refreshScreens();
            showStageHint(tr(retryPrimary ? "screenGone" : "screenRetry"));
            if (retryPrimary) requestScreen(0, true);
        } else {
            showStageHint(shown);
        }
    }

    private void handleSocketClosed(String reason) {
        boolean wasActive = connected || connecting;
        if (!wasActive) {
            return;
        }
        boolean wasConnected = connected;
        generation++;
        connected = false;
        connecting = false;
        main.removeCallbacks(frameTimeout);
        main.removeCallbacks(connectTimeout);
        cleanupClient();
        hideIme();
        showConnectPanel();
        connectBtn.setEnabled(true);
        connectBtn.setText(tr("connectBtn"));
        if (!wasConnected && reason != null && reason.startsWith("refused")) {
            setConnectMsgKey("refused", 1);
        } else if (wasConnected) {
            setConnectMsgKey("disconnected", 1);
        } else {
            setConnectMsgKey("noServer", 1);
        }
    }

    private void disconnectToConnect(boolean userInitiated) {
        boolean wasActive = connected || connecting;
        generation++;
        connected = false;
        connecting = false;
        main.removeCallbacks(frameTimeout);
        main.removeCallbacks(connectTimeout);
        cleanupClient();
        hideIme();
        showConnectPanel();
        connectBtn.setEnabled(true);
        connectBtn.setText(tr("connectBtn"));
        if (wasActive) {
            setConnectMsgKey("disconnected", 0);
        }
    }

    private void requestFrameInternal(int gen) {
        LanClient c = client;
        if (gen != generation || !connected || c == null || awaitingFrame) {
            return;
        }
        awaitingFrame = true;
        c.requestFrame();
        main.removeCallbacks(frameTimeout);
        main.postDelayed(frameTimeout, 12000);
    }

    private void decodeFrame(final int gen, final byte[] jpeg) {
        if (jpegBusy) {
            latestJpeg = jpeg;
            return;
        }
        jpegBusy = true;
        int epoch = pictureEpoch;
        decodeExec.execute(() -> {
            if (gen != generation) {
                return;
            }
            Bitmap decoded;
            try {
                decoded = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.length);
            } catch (Throwable error) {
                // OOM or a malformed frame must never kill the decoder thread.
                decoded = null;
            }
            final Bitmap bitmap = decoded;
            final int kb = jpeg.length / 1024;
            main.post(() -> {
                if (gen != generation || !connected) {
                    return;
                }
                jpegBusy = false;
                if (bitmap != null && !avcVisible && epoch == pictureEpoch) {
                    main.removeCallbacks(jpegTimeout);
                    remoteView.setBitmap(bitmap);
                    onFrameShown(kb);
                }
                byte[] next = latestJpeg;
                latestJpeg = null;
                if (next != null && !avcVisible) decodeFrame(gen, next);
            });
        });
    }

    private void onFrameShown(int kb) {
        glass.sample(avcVisible && h264Decoder != null ? h264Decoder.backdropSource() : null,
                videoWidth, videoHeight, menuOpen);
        lastKb = kb;
        framesInWindow++;
        long now = android.os.SystemClock.uptimeMillis();
        if (statsStart != 0 && now - statsStart < 1000) return;
        if (statsStart == 0) {
            statsStart = now;
        } else if (now - statsStart >= 1000) {
            lastFps = (int) Math.round(framesInWindow * 1000.0 / (now - statsStart));
            framesInWindow = 0;
            statsStart = now;
        }
        if (tryingAvc && !avcVisible) {
            statsText.setText("H.264 …"); // A warm-up still isn't a JPEG fallback.
            return;
        }
        String codec = avcVisible ? "H.264" : "JPEG";
        statsText.setText(codec + " · " + lastFps + " FPS · " + lastKb + " KB");
    }

    private void sendCurrentSettings() {
        LanClient c = client;
        if (connected && c != null) {
            c.setSettings(fps, resolution, quality);
        }
    }

    private void beginVideo() {
        if (!connected || client == null) return;
        if (!supportsAvc || prefs.jpegOnly()) {
            startJpeg();
            return;
        }
        main.removeCallbacks(jpegTimeout);
        main.removeCallbacks(retryAvc);
        statsText.setText("H.264 …");
        tryingAvc = true;
        waitingForTexture = true;
        armVideoTimeout();
        videoTexture.setVisibility(View.VISIBLE);
        if (videoTexture.isAvailable() && waitingForTexture) requestVideo();
    }

    private void requestVideo() {
        if (client == null || !tryingAvc) return;
        waitingForTexture = false;
        armVideoTimeout();
        client.startStream(AVC_STREAM);
    }

    private void armVideoTimeout() {
        main.removeCallbacks(videoTimeout);
        main.postDelayed(videoTimeout, 3000);
    }

    private void startJpeg() {
        stopH264();
        if (!connected || client == null) return;
        framesInWindow = lastFps = 0;
        statsStart = 0;
        statsText.setText("JPEG …");
        client.startStream("jpeg");
        main.postDelayed(jpegTimeout, 3000);
    }

    private void fallbackJpeg(String reason) {
        if (!tryingAvc || !connected) return;
        boolean retry = recovery.scheduleRetry(supportsAvc,prefs.jpegOnly());
        logH264("fallback JPEG: " + reason + " screen=" + (selectedScreenPos+1) + " size=" + videoWidth + "x" + videoHeight
                + " received=" + h264Fed + " displayed=" + textureUpdates + " retry=" + retry);
        startJpeg();
        if (retry) main.postDelayed(retryAvc,1500);
        showStageHint(tr(retry ? "retryVideo" : "fallbackVideo"));
    }

    private void onH264Video(int width, int height, String sps, String pps) {
        SurfaceTexture texture = videoTexture.getSurfaceTexture();
        if (texture == null || width < 2 || height < 2 || width > 8192 || height > 8192) {
            fallbackJpeg("invalid texture or dimensions");
            return;
        }
        releaseDecoder();
        videoWidth = width;
        videoHeight = height;
        glass.clear();
        remoteView.setVideoSize(width, height);
        h264Fed = textureUpdates = 0;
        logH264("AVC config " + width + "x" + height);
        h264Decoder = new H264Decoder(new H264Decoder.Events() {
            @Override public void onFailure(H264Decoder decoder, String reason) {
                main.post(() -> {
                    if (decoder == h264Decoder) fallbackJpeg(reason);
                });
            }
            @Override public void onOutput(H264Decoder decoder, String name) {
                main.post(() -> {
                    if (decoder == h264Decoder) logH264("first decoder output: " + name);
                });
            }
        });
        h264Decoder.start(width, height, sps, pps, texture);
    }

    private void feedH264(byte[] data) {
        videoKb = data.length / 1024;
        h264Fed++;
        if (h264Fed == 1 || h264Fed % 600 == 0) {
            logH264("AU #" + h264Fed + " len=" + data.length + " displayed=" + textureUpdates);
        }
        h264Decoder.feed(data);
    }

    private void logH264(String msg) {
        try {
            java.io.File f = new java.io.File(getFilesDir(), "h264.log");
            if (f.length() > 256 * 1024) {
                f.delete();
            }
            java.io.FileWriter w = new java.io.FileWriter(f, true);
            w.write(System.currentTimeMillis() + " " + msg + "\n");
            w.close();
        } catch (Throwable ignored) {
        }
    }

    private void releaseDecoder() {
        H264Decoder old = h264Decoder;
        h264Decoder = null;
        if (old != null) old.stop();
        avcVisible = false;
        if (remoteView != null) remoteView.setRenderFrame(true);
    }

    private void stopH264() {
        tryingAvc = waitingForTexture = false;
        if (main != null) {
            main.removeCallbacks(videoTimeout);
            main.removeCallbacks(jpegTimeout);
        }
        releaseDecoder();
        if (videoTexture != null) videoTexture.setVisibility(View.GONE);
    }

    // ---------------------------------------------------------------- HUD

    private void showStageHint(String text) {
        if (stageHint == null) {
            return;
        }
        stageHint.setText(text == null ? "" : text);
        stageHint.setVisibility(View.VISIBLE);
        main.removeCallbacks(hideHintRunnable);
        main.postDelayed(hideHintRunnable, 3600);
    }

    // ---------------------------------------------------------------- tools

    private void updateModeUi() {
        if (remoteView == null || palette == null) {
            return;
        }
        // Left/right click always available (physical touchpad has no right button).
        btnLeft.setVisibility(View.VISIBLE);
        btnRight.setVisibility(View.VISIBLE);
        glass.style(dark, menuOpen, uploading);
    }

    // ---------------------------------------------------------------- overlay menu

    private void toggleMenu() {
        menuOpen = !menuOpen;
        applyMenuVisibility();
    }

    private void closeMenu() {
        menuOpen = false;
        applyMenuVisibility();
    }

    private void applyMenuVisibility() {
        if (remoteTop == null || bottomScroll == null || menuFab == null) {
            return;
        }
        remoteTop.setVisibility(menuOpen ? View.VISIBLE : View.GONE);
        bottomScroll.setVisibility(menuOpen ? View.VISIBLE : View.GONE);
        menuFab.setContentDescription(tr(menuOpen ? "menuHide" : "menuShow"));
        adaptive.update(prefs.leftHanded(), menuOpen);
        glass.style(dark, menuOpen, uploading);
        if (menuOpen && android.animation.ValueAnimator.areAnimatorsEnabled()) {
            for (View v : new View[]{remoteTop, bottomScroll}) {
                v.animate().cancel();
                v.setAlpha(0f);
                v.setTranslationY(Ui.dp(this, v == remoteTop ? -6 : 6));
                v.animate().alpha(1f).translationY(0).setDuration(160)
                        .setInterpolator(new android.view.animation.DecelerateInterpolator()).start();
            }
        }
        if (adaptive.tucked()) {
            menuFab.setText(prefs.leftHanded() ? "›" : "‹");
            menuFab.setContentDescription(tr("dockRestore"));
        } else {
            menuFab.setText(menuOpen ? UiBundle.current.closeIcon : UiBundle.current.menuIcon);
        }
    }

    private void setFullscreenImmersive(boolean immersive) {
        View decor = getWindow().getDecorView();
        int flags;
        if (immersive) {
            flags = View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                    | View.SYSTEM_UI_FLAG_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                    | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION;
        } else {
            flags = View.SYSTEM_UI_FLAG_LAYOUT_STABLE;
            if (!dark) {
                flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
            }
        }
        if (decor.getSystemUiVisibility() != flags) decor.setSystemUiVisibility(flags);
        getWindow().setStatusBarColor(immersive ? 0 : palette.bgSolid);
        getWindow().setNavigationBarColor(immersive ? 0 : palette.bgSolid);
        if (android.os.Build.VERSION.SDK_INT >= 29) {
            getWindow().setNavigationBarContrastEnforced(!immersive);
            getWindow().setStatusBarContrastEnforced(!immersive);
        }
        root.requestApplyInsets();
    }

    // ---------------------------------------------------------------- keep-alive

    private void startKeepAliveService() {
        try {
            startForegroundService(new Intent(this, LanloomService.class));
        } catch (Throwable ignored) {
        }
    }

    private void stopKeepAliveService() {
        try {
            stopService(new Intent(this, LanloomService.class));
        } catch (Throwable ignored) {
        }
    }

    private void hideIme() {
        if (imeCatcher != null) {
            InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
            if (imm != null) {
                imm.hideSoftInputFromWindow(imeCatcher.getWindowToken(), 0);
            }
            imeCatcher.clearFocus();
        }
        if (remoteView != null) {
            remoteView.requestFocus();
        }
    }

    private void hideKeyboardForInputs() {
        InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
        View focus = getCurrentFocus();
        if (imm != null && focus != null) {
            imm.hideSoftInputFromWindow(focus.getWindowToken(), 0);
        }
        if (focus != null) {
            focus.clearFocus();
        }
    }

    private void refreshScreens() {
        int count = screens.size();
        boolean available = connected && remoteVisible && count > 1 && !adaptive.tucked();
        switchScreenBtn.setVisibility(available ? View.VISIBLE : View.GONE);
        switchScreenBtn.setEnabled(available && !screenPending);
        if (!available) return;
        String current = String.valueOf(selectedScreenPos + 1);
        String next = String.valueOf((selectedScreenPos + 1) % count + 1);
        switchScreenBtn.setText(screenPending ? tr("screenWait") : tr("screenCycle")
                .replace("{n}", current).replace("{total}", String.valueOf(count)));
        switchScreenBtn.setContentDescription(screenPending ? tr("screenWait") : tr("screenNext")
                .replace("{n}", current).replace("{next}", next));
        switchScreenBtn.setAlpha(screenPending ? 0.74f : 1f);
    }

    private final Runnable screenTimeout = () -> {
        if (!screenPending) return;
        resetScreenRequest();
        refreshScreens();
        if (connected && remoteVisible) showStageHint(tr("screenRetry"));
    };

    private void resetScreenRequest() {
        if (main != null) main.removeCallbacks(screenTimeout);
        screenPending = false;
        recoveringScreen = false;
    }

    private void requestScreen(int index, boolean recovery) {
        if (!connected || client == null || screenPending) return;
        screenPending = true;
        recoveringScreen = recovery;
        refreshScreens();
        main.postDelayed(screenTimeout, 3500);
        client.selectScreen(index);
    }

    private void switchToNextScreen() {
        if (!remoteVisible || !connected || client == null || screenPending) return;
        int target = LanClient.ScreenInfo.nextIndex(screens, selectedScreenPos);
        if (target >= 0) requestScreen(target, false);
    }

    // ---------------------------------------------------------------- keyboard

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        if (remoteVisible && connected && client != null && event.getDeviceId() != KeyCharacterMap.VIRTUAL_KEYBOARD) {
            int action = event.getAction();
            if (action == KeyEvent.ACTION_DOWN || action == KeyEvent.ACTION_UP) {
                Boolean handled = handleHardwareKey(event);
                if (handled != null) {
                    return handled;
                }
            }
        }
        return super.dispatchKeyEvent(event);
    }

    /**
     * Returns TRUE when consumed, FALSE to let the system handle it, null when the
     * event should fall through to the default dispatch.
     */
    private Boolean handleHardwareKey(KeyEvent event) {
        LanClient c = client;
        if (c == null) {
            return null;
        }
        int keyCode = event.getKeyCode();
        boolean down = event.getAction() == KeyEvent.ACTION_DOWN;
        String special = specialKeyName(keyCode);
        if (special != null) {
            if ("Shift".equals(special) || "Control".equals(special) || "Alt".equals(special)) {
                if (down) {
                    mods.add(special);
                    if (event.getRepeatCount() == 0) {
                        c.key(special, true, modsSnapshot());
                    }
                } else {
                    mods.remove(special);
                    c.key(special, false, modsSnapshot());
                }
                return Boolean.TRUE;
            }
            c.key(special, down, modsSnapshot());
            return Boolean.TRUE;
        }
        if (!down) {
            String held = heldKeys.remove(keyCode);
            if (held != null) {
                c.key(held, false, modsSnapshot());
                return Boolean.TRUE;
            }
            return null;
        }
        int meta = event.getMetaState() & ~(KeyEvent.META_CTRL_ON | KeyEvent.META_CTRL_LEFT_ON
                | KeyEvent.META_CTRL_RIGHT_ON | KeyEvent.META_ALT_ON | KeyEvent.META_ALT_LEFT_ON
                | KeyEvent.META_ALT_RIGHT_ON | KeyEvent.META_META_ON | KeyEvent.META_META_LEFT_ON
                | KeyEvent.META_META_RIGHT_ON);
        int unicode = event.getUnicodeChar(meta);
        if (unicode <= 0) {
            return null;
        }
        String name = new String(Character.toChars(unicode));
        if (heldKeys.containsKey(keyCode)) {
            return Boolean.TRUE;
        }
        heldKeys.put(keyCode, name);
        c.key(name, true, modsSnapshot());
        return Boolean.TRUE;
    }

    private static String specialKeyName(int keyCode) {
        switch (keyCode) {
            case KeyEvent.KEYCODE_ENTER:
            case KeyEvent.KEYCODE_NUMPAD_ENTER:
                return "Enter";
            case KeyEvent.KEYCODE_DEL:
                return "Backspace";
            case KeyEvent.KEYCODE_ESCAPE:
                return "Escape";
            case KeyEvent.KEYCODE_TAB:
                return "Tab";
            case KeyEvent.KEYCODE_FORWARD_DEL:
                return "Delete";
            case KeyEvent.KEYCODE_MOVE_HOME:
                return "Home";
            case KeyEvent.KEYCODE_MOVE_END:
                return "End";
            case KeyEvent.KEYCODE_PAGE_UP:
                return "PageUp";
            case KeyEvent.KEYCODE_PAGE_DOWN:
                return "PageDown";
            case KeyEvent.KEYCODE_DPAD_UP:
                return "ArrowUp";
            case KeyEvent.KEYCODE_DPAD_DOWN:
                return "ArrowDown";
            case KeyEvent.KEYCODE_DPAD_LEFT:
                return "ArrowLeft";
            case KeyEvent.KEYCODE_DPAD_RIGHT:
                return "ArrowRight";
            case KeyEvent.KEYCODE_SPACE:
                return " ";
            case KeyEvent.KEYCODE_SHIFT_LEFT:
            case KeyEvent.KEYCODE_SHIFT_RIGHT:
                return "Shift";
            case KeyEvent.KEYCODE_CTRL_LEFT:
            case KeyEvent.KEYCODE_CTRL_RIGHT:
                return "Control";
            case KeyEvent.KEYCODE_ALT_LEFT:
            case KeyEvent.KEYCODE_ALT_RIGHT:
                return "Alt";
            default:
                return null;
        }
    }

    private List<String> modsSnapshot() {
        return new ArrayList<>(mods);
    }

    private void sendNamedKeyTap(String name) {
        LanClient c = client;
        if (!connected || c == null || name == null) {
            return;
        }
        List<String> snapshot = modsSnapshot();
        c.key(name, true, snapshot);
        c.key(name, false, snapshot);
    }

    @Override
    public void onBackPressed() {
        if (remoteVisible) {
            if (menuOpen) {
                closeMenu();
                return;
            }
            disconnectToConnect(true);
            return;
        }
        super.onBackPressed();
    }

    // ---------------------------------------------------------------- update

    private UiSync uiStore;
    private final ExecutorService uiUpdates = Executors.newSingleThreadExecutor();
    private boolean initialUi = true, uiBusy, uiRetry, manualRetry;
    private String uiAddress = "";
    private TextView syncLabel;
    private final Runnable periodicUi = () -> syncUi(false);

    private void syncUi(boolean manual) {
        if (uiStore == null || isDestroyed() || isFinishing() || uiUpdates.isShutdown()) return;
        String address = prefs.getHost();
        if (uiBusy) {
            uiRetry |= manual || !address.equals(uiAddress);
            manualRetry |= manual;
            return;
        }
        boolean restore = initialUi;
        initialUi = false;
        uiBusy = true;
        uiAddress = address;
        if (manual && syncLabel != null) syncLabel.setText(tr("checking"));
        main.removeCallbacks(periodicUi);
        uiUpdates.execute(() -> {
            String status = "uiCurrent";
            try {
                if (restore) {
                    UiBundle cached = uiStore.cached();
                    if (cached.revision > 0) main.post(() -> applyUi(cached,false));
                }
                if (!address.isEmpty()) {
                    UiBundle next = uiStore.sync(address);
                    if (next != null) {
                        main.post(() -> applyUi(next,true));
                        status = null;
                    }
                }
            } catch (UiBundle.NeedNewApp newer) { status = "uiNeedsApp"; }
            catch (Exception unavailable) { status = "uiFailed"; }
            final String message = status;
            main.post(() -> {
                if (isDestroyed() || isFinishing()) return;
                uiBusy = false;
                if (manual && message != null) uiNotice(message);
                if (uiRetry) {
                    boolean request = manualRetry;
                    uiRetry = manualRetry = false;
                    syncUi(request);
                } else if (foreground && !prefs.getHost().isEmpty()) main.postDelayed(periodicUi,60000L);
            });
        });
    }

    private void uiNotice(String key) {
        String label = tr("uiSync") + "  ·  UI " + UiBundle.current.revision;
        if (syncLabel != null) syncLabel.setText(label);
        Toast.makeText(this,tr(key) + " · UI " + UiBundle.current.revision,Toast.LENGTH_SHORT).show();
    }

    private void applyUi(UiBundle next, boolean notify) {
        if (isDestroyed() || isFinishing() || next.revision <= UiBundle.current.revision) return;
        if (adaptive.isPressed() || remoteView.interacting()) {
            main.postDelayed(() -> applyUi(next,notify),350);
            return;
        }
        UiBundle old = UiBundle.current;
        try {
            renderUi(next);
            if (notify) uiNotice("uiSynced");
        } catch (RuntimeException failed) {
            renderUi(old);
            uiUpdates.execute(() -> { try { uiStore.reject(next.revision); } catch (Exception ignored) { } });
            uiNotice("uiFailed");
        }
    }

    private void renderUi(UiBundle ui) {
        UiBundle.current = ui;
        backBtn.setText(ui.backIcon);
        statsText.setVisibility(ui.showStats ? View.VISIBLE : View.GONE);
        for (TextView v : new TextView[]{btnLeft,btnRight,btnFile,settingsBtn,switchScreenBtn}) v.setTextSize(ui.labelSp);
        for (int i=0;i<ui.order.length;i++) {
            String name = ui.order[i];
            TextView v = name.equals("left") ? btnLeft : name.equals("right") ? btnRight : btnFile;
            LinearLayout.LayoutParams p=(LinearLayout.LayoutParams)v.getLayoutParams();
            p.setMarginStart(i==0 ? 0 : Ui.dp(this,8));
            if (remoteBottom.indexOfChild(v)!=i) {
                remoteBottom.removeView(v);
                remoteBottom.addView(v,i,p);
            } else v.setLayoutParams(p);
        }
        if (!connected) quality=prefs.getQuality();
        applyLanguage();
        remoteView.setMode(prefs.displayMode());
        applyMenuVisibility();
        if (syncLabel != null) syncLabel.setText(tr("uiSync")+"  ·  UI "+ui.revision);
    }

    private void checkForUpdates() {
        if (updateDownloading) {
            return;
        }
        String address = hostInput.getText().toString().trim();
        if (LanClient.parseAddress(address) == null) {
            Toast.makeText(this, tr("badAddress"), Toast.LENGTH_SHORT).show();
            return;
        }
        Toast.makeText(this, tr("checking"), Toast.LENGTH_SHORT).show();
        Updater.check(address, (latest, error) -> main.post(() -> onUpdateChecked(latest, error)));
    }

    private void onUpdateChecked(Updater.Latest latest, String error) {
        if (latest == null || latest.versionCode <= 0) {
            Toast.makeText(this, tr("noServer"), Toast.LENGTH_SHORT).show();
            return;
        }
        if (latest.versionCode <= APP_VERSION_CODE) {
            Toast.makeText(this, tr("upToDate") + " · v" + APP_VERSION_NAME, Toast.LENGTH_SHORT).show();
            return;
        }
        String sizeText = latest.size > 0 ? (latest.size / 1024) + " KB" : "";
        Context themed = new ContextThemeWrapper(this,
                dark ? android.R.style.Theme_Material_Dialog_Alert : android.R.style.Theme_Material_Light_Dialog_Alert);
        new AlertDialog.Builder(themed)
                .setTitle(tr("updateTitle"))
                .setMessage(tr("updateFound").replace("{v}", latest.versionName).replace("{size}", sizeText))
                .setPositiveButton(tr("downloadUpdate"), (dialog, which) -> downloadUpdate())
                .setNegativeButton(tr("close"), null)
                .show();
    }

    private void downloadUpdate() {
        final String address = hostInput.getText().toString().trim();
        final File destination = new File(getCacheDir(), ApkFileProvider.FILE_NAME);
        updateDownloading = true;
        final ProgressDialog progress = new ProgressDialog(this);
        progress.setProgressStyle(ProgressDialog.STYLE_HORIZONTAL);
        progress.setMax(100);
        progress.setProgress(0);
        progress.setTitle(tr("updateTitle"));
        progress.setMessage(tr("downloading").replace("{p}", "0"));
        progress.setCancelable(false);
        progress.show();
        Updater.download(address, destination, (percent, done) -> main.post(() -> {
            if (done) {
                try {
                    progress.dismiss();
                } catch (Exception ignored) {
                }
                updateDownloading = false;
                if (percent == 100) {
                    launchInstall();
                } else {
                    Toast.makeText(this, tr("updateFailed"), Toast.LENGTH_LONG).show();
                }
            } else if (percent >= 0) {
                progress.setProgress(percent);
                progress.setMessage(tr("downloading").replace("{p}", String.valueOf(percent)));
            }
        }));
    }

    private void launchInstall() {
        try {
            if (!getPackageManager().canRequestPackageInstalls()) {
                Context themed = new ContextThemeWrapper(this,
                        dark ? android.R.style.Theme_Material_Dialog_Alert : android.R.style.Theme_Material_Light_Dialog_Alert);
                new AlertDialog.Builder(themed)
                        .setTitle(tr("unknownSourcesTitle"))
                        .setMessage(tr("unknownSourcesMsg"))
                        .setPositiveButton(tr("openSettings"), (dialog, which) -> {
                            try {
                                startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                        Uri.parse("package:" + getPackageName())));
                            } catch (Exception ignored) {
                            }
                        })
                        .setNegativeButton(tr("close"), null)
                        .show();
                return;
            }
            Uri apkUri = Uri.parse("content://" + ApkFileProvider.AUTHORITY + "/" + ApkFileProvider.FILE_NAME);
            Intent intent = new Intent(Intent.ACTION_VIEW);
            intent.setDataAndType(apkUri, "application/vnd.android.package-archive");
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(intent);
        } catch (Exception error) {
            Toast.makeText(this, tr("updateFailed") + " · " + error.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    // ---------------------------------------------------------------- settings dialog

    private void copyTouchpadLog() {
        try {
            StringBuilder sb = new StringBuilder();
            sb.append("=== touchpad.log ===\n");
            sb.append(readLogFile("touchpad.log", "（无触摸板日志）"));
            sb.append("\n\n=== h264.log ===\n");
            sb.append(readLogFile("h264.log", "（无 H.264 日志）"));
            String text = sb.toString();
            if (text.length() > 60000) {
                text = text.substring(text.length() - 60000);
            }
            ClipboardManager clipboard = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
            if (clipboard != null) {
                clipboard.setPrimaryClip(ClipData.newPlainText("Lanloom logs", text));
                Toast.makeText(this, tr("copyDone"), Toast.LENGTH_SHORT).show();
            }
        } catch (Throwable ignored) {
        }
    }

    private String readLogFile(String name, String empty) {
        try {
            java.io.File f = new java.io.File(getFilesDir(), name);
            if (f.isFile()) {
                byte[] raw = java.nio.file.Files.readAllBytes(f.toPath());
                String s = new String(raw, java.nio.charset.StandardCharsets.UTF_8);
                return s.length() > 30000 ? s.substring(s.length() - 30000) : s;
            }
        } catch (Throwable ignored) {
        }
        return empty;
    }

    private void showSettingsDialog() {
        if (settingsOpen) {
            return;
        }
        settingsOpen = true;
        Context themed = new ContextThemeWrapper(this,
                dark ? android.R.style.Theme_Material_Dialog_Alert : android.R.style.Theme_Material_Light_Dialog_Alert);
        LinearLayout box = new LinearLayout(themed);
        box.setOrientation(LinearLayout.VERTICAL);
        int side = Ui.dp(this, 22);
        box.setPadding(side, Ui.dp(this, 6), side, 0);

        box.addView(dialogLabel(themed, tr("displayMode"), 2));
        RadioGroup displayGroup = new RadioGroup(themed);
        displayGroup.setOrientation(RadioGroup.VERTICAL);
        String[] layoutKeys = {"smart", "fit", "stretch", "crop"};
        for (int i = 0; i < layoutKeys.length; i++) {
            addRadio(box, displayGroup, tr(layoutKeys[i]), i, prefs.displayMode() == i);
        }
        box.addView(displayGroup);
        TextView help = dialogLabel(themed, tr(layoutKeys[prefs.displayMode()] + "Help"), 4);
        displayGroup.setOnCheckedChangeListener((g,id) -> help.setText(tr(layoutKeys[selectedValue(g,0)] + "Help")));
        box.addView(help);
        CheckBox leftTools = new CheckBox(themed);
        leftTools.setText(tr("leftTools"));
        leftTools.setTextColor(palette.ink);
        leftTools.setMinHeight(Ui.dp(this, 48));
        leftTools.setChecked(prefs.leftHanded());
        box.addView(leftTools);
        box.addView(dialogLabel(themed, tr("dockHelp"), 0));
        TextView sync = dialogLabel(themed, tr("uiSync") + "  ·  UI " + UiBundle.current.revision, 0);
        sync.setGravity(Gravity.CENTER);
        sync.setMinHeight(Ui.dp(this,48));
        sync.setTextColor(palette.accent);
        syncLabel = sync;
        sync.setOnClickListener(v -> syncUi(true));
        box.addView(sync,new LinearLayout.LayoutParams(-1,-2));
        CheckBox compat = new CheckBox(themed);
        compat.setText(tr("compatVideo"));
        compat.setChecked(prefs.jpegOnly());
        compat.setTextColor(palette.ink);
        compat.setMinHeight(Ui.dp(this, 48));
        box.addView(compat);

        TextView quick = new TextView(themed);
        quick.setText(tr("quickLang"));
        quick.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        quick.setGravity(Gravity.CENTER);
        quick.setPadding(0, Ui.dp(this, 8), 0, Ui.dp(this, 8));
        quick.setBackground(Ui.roundStroke(themed, palette.chipBg, 12f, palette.chipStroke, 1f));
        quick.setTextColor(palette.chipText);
        quick.setOnClickListener(v -> {
            lang = "en".equals(lang) ? "zh" : "en";
            prefs.setLang(lang);
            applyLanguage();
            updateTools();
        });
        box.addView(quick, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView themeRow = new TextView(themed);
        themeRow.setText(dark ? tr("themeToLight") : tr("themeToDark"));
        themeRow.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        themeRow.setGravity(Gravity.CENTER);
        themeRow.setPadding(0, Ui.dp(this, 8), 0, Ui.dp(this, 8));
        themeRow.setBackground(Ui.roundStroke(themed, palette.chipBg, 12f, palette.chipStroke, 1f));
        themeRow.setTextColor(palette.chipText);
        LinearLayout.LayoutParams themeLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        themeLp.topMargin = Ui.dp(this, 8);
        box.addView(themeRow, themeLp);
        themeRow.setOnClickListener(v -> {
            dark = !dark;
            prefs.setDark(dark);
            applyPalette();
            applyLanguage();
            updateTools();
            themeRow.setText(dark ? tr("themeToLight") : tr("themeToDark"));
        });

        TextView advice = new TextView(themed);
        advice.setText(tr("deviceCheck"));
        advice.setTextColor(palette.ink);
        advice.setTextSize(14);
        advice.setGravity(Gravity.CENTER);
        advice.setPadding(Ui.dp(this,10),Ui.dp(this,10),Ui.dp(this,10),Ui.dp(this,10));
        advice.setMinHeight(Ui.dp(this,48));
        advice.setBackground(Ui.roundStroke(this, palette.chipBg,14,palette.chipStroke,1));
        LinearLayout.LayoutParams adviceLp = new LinearLayout.LayoutParams(-1,-2);
        adviceLp.topMargin = Ui.dp(this,14);
        box.addView(advice, adviceLp);
        box.addView(dialogLabel(themed, tr("resLabel"), 14));
        RadioGroup resGroup = new RadioGroup(themed);
        resGroup.setOrientation(RadioGroup.VERTICAL);
        addRadio(box, resGroup, tr("res1080"), 1080, resolution == 1080);
        addRadio(box, resGroup, tr("res1440"), 1440, resolution == 1440);
        addRadio(box, resGroup, tr("res2160"), 2160, resolution == 2160);
        box.addView(resGroup);

        box.addView(dialogLabel(themed, tr("fpsLabel"), 14));
        RadioGroup fpsGroup = new RadioGroup(themed);
        fpsGroup.setOrientation(RadioGroup.VERTICAL);
        addRadio(box, fpsGroup, "30 FPS", 30, fps == 30);
        addRadio(box, fpsGroup, "60 FPS", 60, fps == 60);
        addRadio(box, fpsGroup, "90 FPS", 90, fps == 90);
        addRadio(box, fpsGroup, "120 FPS", 120, fps == 120);
        box.addView(fpsGroup);

        final TextView qualityLabel = dialogLabel(themed, tr("qualityLabel") + " · " + quality + "%", 14);
        box.addView(qualityLabel);
        SeekBar qualityBar = new SeekBar(themed);
        qualityBar.setMax(90 - 35);
        qualityBar.setProgress(Math.max(0, Math.min(90 - 35, quality - 35)));
        qualityBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar seekBar, int progress, boolean fromUser) {
                qualityLabel.setText(tr("qualityLabel") + " · " + (progress + 35) + "%");
            }

            @Override
            public void onStartTrackingTouch(SeekBar seekBar) {
            }

            @Override
            public void onStopTrackingTouch(SeekBar seekBar) {
            }
        });
        box.addView(qualityBar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        ScrollView options = new ScrollView(themed);
        options.addView(box);
        AlertDialog dialog = new AlertDialog.Builder(themed)
                .setTitle(tr("settingsTitle"))
                .setView(options)
                .setPositiveButton(tr("apply"), (d, which) -> {
                    int layout = selectedValue(displayGroup, prefs.displayMode());
                    prefs.setDisplay(layout, leftTools.isChecked());
                    remoteView.setMode(layout);
                    adaptive.update(leftTools.isChecked(), menuOpen);
                    boolean changeCodec = prefs.jpegOnly() != compat.isChecked();
                    prefs.setJpegOnly(compat.isChecked());
                    resolution = selectedValue(resGroup, resolution);
                    fps = selectedValue(fpsGroup, fps);
                    quality = qualityBar.getProgress() + 35;
                    prefs.setResolution(resolution);
                    prefs.setFps(fps);
                    prefs.setQuality(quality);
                    sendCurrentSettings();
                    if (changeCodec || (!tryingAvc && supportsAvc && !prefs.jpegOnly())) {
                        resetVideoVisit();
                        beginVideo();
                    }
                    if (remoteVisible) {
                        showStageHint(tr("settingsApplied"));
                    }
                })
                .setNegativeButton(tr("cancel"), null)
                .setNeutralButton(tr("copyDiagnostics"), (d, which) -> copyTouchpadLog())
                .create();
        final int[] check = {0};
        Runnable refreshAdvice = () -> {
            int ticket = ++check[0];
            advice.setEnabled(false);
            advice.setOnClickListener(null);
            if (compat.isChecked() || !supportsAvc || selectedScreenPos >= screens.size()) {
                advice.setText(tr("deviceJpeg"));
                return;
            }
            advice.setText(tr("deviceCheck"));
            LanClient.ScreenInfo monitor = screens.get(selectedScreenPos);
            int edge = Math.max(root.getWidth(), root.getHeight());
            float hz = root.getDisplay() == null ? 60f : root.getDisplay().getRefreshRate();
            decodeExec.execute(() -> {
                StreamAdvice pick = StreamAdvice.inspect(monitor.width, monitor.height, edge, hz);
                main.post(() -> {
                    if (ticket != check[0] || !dialog.isShowing() || !connected) return;
                    if (pick == null) { advice.setText(tr("deviceNone")); return; }
                    String caption = pick.width + " × " + pick.height + "  ·  " + pick.fps + " FPS";
                    advice.setText(tr("devicePick") + "\n" + caption);
                    advice.setEnabled(true);
                    advice.setOnClickListener(v -> {
                        resGroup.check(resGroup.findViewWithTag(pick.resolution).getId());
                        fpsGroup.check(fpsGroup.findViewWithTag(pick.fps).getId());
                        advice.setText(tr("deviceApplied") + "\n" + caption);
                    });
                });
            });
        };
        View.OnLayoutChangeListener onResize = (v,x,y,x2,y2,ox,oy,ox2,oy2) -> {
            if (x2-x != ox2-ox || y2-y != oy2-oy) {
                main.removeCallbacks(refreshAdvice);
                main.postDelayed(refreshAdvice,300);
            }
        };
        dialog.setOnDismissListener(d -> {
            settingsOpen = false;
            syncLabel = null;
            check[0]++;
            main.removeCallbacks(refreshAdvice);
            root.removeOnLayoutChangeListener(onResize);
            if (remoteVisible) setFullscreenImmersive(true);
        });
        try {
            dialog.show();
            root.addOnLayoutChangeListener(onResize);
            compat.setOnCheckedChangeListener((b,checked) -> refreshAdvice.run());
            refreshAdvice.run();
        } catch (Exception error) {
            settingsOpen = false;
        }
    }

    private TextView dialogLabel(Context themed, String text, int topDp) {
        TextView label = new TextView(themed);
        label.setText(text);
        label.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
        label.setTextColor(palette.muted);
        label.setPadding(0, Ui.dp(this, topDp), 0, Ui.dp(this, 2));
        return label;
    }

    private void addRadio(LinearLayout box, RadioGroup group, String label, int value, boolean checked) {
        RadioButton button = new RadioButton(group.getContext());
        button.setId(View.generateViewId());
        button.setText(label);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f);
        button.setTextColor(palette.ink);
        button.setMinHeight(Ui.dp(this, 44));
        button.setTag(value);
        button.setChecked(checked);
        group.addView(button, new RadioGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
    }

    private int selectedValue(RadioGroup group, int fallback) {
        int id = group.getCheckedRadioButtonId();
        if (id == View.NO_ID) {
            return fallback;
        }
        View selected = group.findViewById(id);
        Object tag = selected == null ? null : selected.getTag();
        return tag instanceof Integer ? (Integer) tag : fallback;
    }

    // ---------------------------------------------------------------- file upload

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_FILE || resultCode != RESULT_OK || data == null || data.getData() == null) {
            return;
        }
        LanClient uploadClient = client;
        if (!connected || uploadClient == null || uploading) {
            return;
        }
        Uri uri = data.getData();
        String pinNow = pinInput.getText().toString().trim();
        String name = "file";
        long size = -1;
        Cursor cursor = null;
        try {
            cursor = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}, null, null, null);
            if (cursor != null && cursor.moveToFirst()) {
                int nameIndex = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                int sizeIndex = cursor.getColumnIndex(OpenableColumns.SIZE);
                if (nameIndex >= 0 && !cursor.isNull(nameIndex)) {
                    name = cursor.getString(nameIndex);
                }
                if (sizeIndex >= 0 && !cursor.isNull(sizeIndex)) {
                    size = cursor.getLong(sizeIndex);
                }
            }
        } catch (Exception ignored) {
            // fall back to defaults
        } finally {
            if (cursor != null) {
                cursor.close();
            }
        }
        InputStream stream;
        File tempFile = null;
        try {
            InputStream raw = getContentResolver().openInputStream(uri);
            if (raw == null) {
                throw new IllegalStateException("cannot open file");
            }
            if (size < 0) {
                tempFile = new File(getCacheDir(), "lanloom-upload.tmp");
                long total = 0;
                try (FileOutputStream fos = new FileOutputStream(tempFile)) {
                    byte[] buffer = new byte[64 * 1024];
                    int got;
                    while ((got = raw.read(buffer)) > 0) {
                        fos.write(buffer, 0, got);
                        total += got;
                    }
                } finally {
                    raw.close();
                }
                size = total;
                stream = new FileInputStream(tempFile);
            } else {
                stream = raw;
            }
        } catch (Exception error) {
            Toast.makeText(this, tr("uploadFailed") + " · " + error.getMessage(), Toast.LENGTH_LONG).show();
            return;
        }
        if (size > 2L * 1024 * 1024 * 1024) {
            try {
                stream.close();
            } catch (Exception ignored) {
            }
            if (tempFile != null) {
                tempFile.delete();
            }
            Toast.makeText(this, tr("fileTooBig"), Toast.LENGTH_LONG).show();
            return;
        }

        uploading = true;
        updateModeUi();
        main.removeCallbacks(hideHintRunnable);
        stageHint.setText(tr("sending") + " · " + name);
        stageHint.setVisibility(View.VISIBLE);

        final String uploadName = name;
        final long uploadSize = size;
        final File cleanup = tempFile;
        uploadClient.upload(pinNow, stream, uploadName, uploadSize, new LanClient.UploadCallback() {
            @Override
            public void onProgress(final long sent, final long totalBytes) {
                main.post(() -> {
                    if (!uploading) {
                        return;
                    }
                    int percent = totalBytes > 0 ? (int) Math.min(100, Math.round(sent * 100.0 / totalBytes)) : 0;
                    stageHint.setText(tr("uploadProgress").replace("{p}", String.valueOf(percent)) + " · " + uploadName);
                });
            }

            @Override
            public void onFinished(final boolean ok, final String message, long bytes) {
                if (cleanup != null) {
                    cleanup.delete();
                }
                main.post(() -> {
                    uploading = false;
                    updateModeUi();
                    if (ok) {
                        showStageHint(tr("sent") + " · " + message);
                        Toast.makeText(MainActivity.this, tr("sent") + " · " + message, Toast.LENGTH_LONG).show();
                    } else {
                        String detail = message == null ? "" : message;
                        if (detail.contains("Invalid pairing PIN") || detail.contains("Unauthorized")) {
                            detail = tr("refused");
                        }
                        showStageHint(tr("uploadFailed") + " · " + detail);
                        Toast.makeText(MainActivity.this, tr("uploadFailed") + " · " + detail, Toast.LENGTH_LONG).show();
                    }
                });
            }
        });
    }

    // ---------------------------------------------------------------- lifecycle & RemoteView.Host

    @Override
    public void mouse(float x, float y, String kind, String button, int dx, int dy) {
        LanClient c = client;
        if (connected && c != null) {
            c.mouse(x, y, kind, button, dx, dy);
        }
    }

    @Override
    public void mouseHere(String kind, String button) {
        LanClient c = client;
        if (connected && c != null) {
            c.mouseHere(kind, button);
        }
    }

    @Override
    public boolean isConnected() {
        return connected;
    }

    @Override
    protected void onDestroy() {
        generation++;
        connected = false;
        connecting = false;
        cleanupClient();
        uiUpdates.shutdownNow();
        if (glass != null) glass.close();
        if (decodeExec != null) {
            decodeExec.shutdownNow();
        }
        if (main != null) {
            main.removeCallbacksAndMessages(null);
        }
        if (remoteView != null) {
            remoteView.clearBitmap();
        }
        super.onDestroy();
    }

    private static final class Palette {
        int bgStart;
        int bgEnd;
        int bgSolid;
        int remoteBg;
        int card;
        int cardSolid;
        int cardStroke;
        int ink;
        int muted;
        int faint;
        int inputBg;
        int inputStroke;
        int accent;
        int primaryStart;
        int primaryEnd;
        int onPrimary;
        int chipBg;
        int chipStroke;
        int chipText;
        int good;
        int danger;
        int stage;
        int statsBg;
        int statsText;
        int overlayBg;
        int overlayText;
        int dotIdle;
    }
}
