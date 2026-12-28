package com.lanloom.flow;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * One-click update: asks the host which APK version it serves, downloads it and
 * lets the system installer apply it. No third-party libraries; plain HTTP.
 */
public final class Updater {

    public static class Latest {
        public String versionName = "";
        public int versionCode = 0;
        public long size = 0;
        public String apkPath = "/install/app.apk";
    }

    public interface LatestCallback {
        void onResult(Latest latest, String error);
    }

    public interface ProgressCallback {
        /** percent is -1 on failure; done=true marks the end of the transfer. */
        void onProgress(int percent, boolean done);
    }

    private Updater() {
    }

    public static void check(final String address, final LatestCallback callback) {
        Thread thread = new Thread(() -> {
            Latest latest = new Latest();
            String error = "";
            try {
                String[] parsed = LanClient.parseAddress(address);
                if (parsed == null) {
                    error = "bad-address";
                } else {
                    HttpURLConnection connection = open("http://" + parsed[0] + ":" + parsed[1] + "/android-latest");
                    int code = connection.getResponseCode();
                    if (code != 200) {
                        error = "HTTP " + code;
                    } else {
                        String body = readAll(connection.getInputStream());
                        JSONObject json = new JSONObject(body);
                        latest.versionName = json.optString("version_name", "");
                        latest.versionCode = json.optInt("version_code", 0);
                        latest.size = json.optLong("size", 0);
                        latest.apkPath = json.optString("apk_path", "/install/app.apk");
                    }
                    connection.disconnect();
                }
            } catch (Exception e) {
                error = e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
            }
            callback.onResult(latest, error);
        }, "lanloom-update-check");
        thread.setDaemon(true);
        thread.start();
    }

    public static void download(final String address, final File destination, final ProgressCallback progress) {
        Thread thread = new Thread(() -> {
            try {
                String[] parsed = LanClient.parseAddress(address);
                if (parsed == null) {
                    progress.onProgress(-1, true);
                    return;
                }
                HttpURLConnection connection = open("http://" + parsed[0] + ":" + parsed[1] + "/install/app.apk");
                int code = connection.getResponseCode();
                if (code != 200) {
                    progress.onProgress(-1, true);
                    connection.disconnect();
                    return;
                }
                long total = connection.getContentLengthLong();
                try (InputStream in = connection.getInputStream();
                     FileOutputStream out = new FileOutputStream(destination)) {
                    byte[] buffer = new byte[64 * 1024];
                    long sent = 0;
                    long last = 0;
                    int read;
                    while ((read = in.read(buffer)) > 0) {
                        out.write(buffer, 0, read);
                        sent += read;
                        long now = System.currentTimeMillis();
                        if (now - last > 120 || sent >= total) {
                            last = now;
                            int percent = total > 0 ? (int) Math.min(100, Math.round(sent * 100.0 / total)) : 0;
                            progress.onProgress(percent, false);
                        }
                    }
                }
                progress.onProgress(100, true);
            } catch (Exception e) {
                progress.onProgress(-1, true);
            }
        }, "lanloom-update-download");
        thread.setDaemon(true);
        thread.start();
    }

    private static HttpURLConnection open(String url) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(5000);
        connection.setReadTimeout(20000);
        connection.setUseCaches(false);
        return connection;
    }

    private static String readAll(InputStream in) throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buffer = new byte[4096];
        int read;
        while ((read = in.read(buffer)) > 0) {
            out.write(buffer, 0, read);
        }
        return new String(out.toByteArray(), StandardCharsets.UTF_8);
    }
}
