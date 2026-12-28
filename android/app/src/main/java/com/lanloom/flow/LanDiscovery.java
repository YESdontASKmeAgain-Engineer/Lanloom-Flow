package com.lanloom.flow;

import android.content.Context;
import android.net.wifi.WifiManager;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import org.json.JSONObject;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.Inet4Address;
import java.net.InetSocketAddress;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

/** Passive listener for Lanloom announcements. No probes, pairing or automatic connections. */
final class LanDiscovery {
    private static final int PORT = 48765;
    private static final long LISTEN_MS = 6500;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final Context app;
    private volatile boolean cancelled;
    private volatile DatagramSocket socket;

    interface Listener {
        void found(Pc pc);
        void finished(boolean failed);
    }

    static final class Pc {
        final String id, name, address, mac;
        Pc(String id, String name, String address, String mac) {
            this.id = id;
            this.name = name;
            this.address = address;
            this.mac = mac;
        }
    }

    LanDiscovery(Context context) { app = context.getApplicationContext(); }

    static String cleanId(String value) {
        return value != null && value.matches("[a-f0-9]{24}") ? value : "";
    }

    static String cleanName(String value) {
        if (value == null) return "";
        String name = value.replaceAll("[\\p{Cc}\\p{Cf}]", "").trim();
        return name.length() <= 64 ? name : name.substring(0, 64);
    }

    static Pc parse(DatagramPacket packet) {
        if (!(packet.getAddress() instanceof Inet4Address) || !packet.getAddress().isSiteLocalAddress()
                || packet.getLength() > 512) return null;
        try {
            JSONObject json = new JSONObject(new String(packet.getData(), packet.getOffset(),
                    packet.getLength(), StandardCharsets.UTF_8));
            if (!"lanloom-flow/1".equals(json.optString("service"))) return null;
            String id = cleanId(json.optString("id"));
            String name = cleanName(json.optString("name"));
            int port = json.optInt("port", 0);
            if (id.isEmpty() || name.isEmpty() || port <= 0 || port > 65535) return null;
            String mac = json.optString("mac", "").toUpperCase(Locale.ROOT);
            if (!mac.matches("(?:[A-F0-9]{2}:){5}[A-F0-9]{2}")) mac = "";
            // Never follow an address, hostname or URL supplied inside an announcement.
            return new Pc(id, name, packet.getAddress().getHostAddress() + ":" + port, mac);
        } catch (Exception ignored) {
            return null;
        }
    }

    void start(Listener listener) {
        Thread worker = new Thread(() -> listen(listener), "lanloom-nearby");
        worker.setDaemon(true);
        worker.start();
    }

    void stop() {
        cancelled = true;
        DatagramSocket active = socket;
        if (active != null) active.close();
        ui.removeCallbacksAndMessages(null);
    }

    private void listen(Listener listener) {
        WifiManager.MulticastLock lock = null;
        boolean failed = false;
        try (DatagramSocket active = new DatagramSocket(null)) {
            socket = active;
            if (cancelled) return;
            active.setReuseAddress(true);
            active.bind(new InetSocketAddress(PORT));
            active.setSoTimeout(350);
            try {
                WifiManager wifi = (WifiManager) app.getSystemService(Context.WIFI_SERVICE);
                if (wifi != null) {
                    lock = wifi.createMulticastLock("lanloom:nearby");
                    lock.setReferenceCounted(false);
                    lock.acquire();
                }
            } catch (RuntimeException ignored) { /* Broadcast may work without the lock. */ }
            byte[] data = new byte[513];
            DatagramPacket packet = new DatagramPacket(data, data.length);
            long end = SystemClock.elapsedRealtime() + LISTEN_MS;
            java.util.HashSet<String> seen = new java.util.HashSet<>();
            while (!cancelled && SystemClock.elapsedRealtime() < end && seen.size() < 32) {
                packet.setLength(data.length);
                try { active.receive(packet); } catch (SocketTimeoutException e) { continue; }
                Pc pc = parse(packet);
                if (pc != null && seen.add(pc.id + "@" + pc.address)) {
                    ui.post(() -> { if (!cancelled) listener.found(pc); });
                }
            }
        } catch (Exception error) {
            failed = !cancelled;
        } finally {
            socket = null;
            try { if (lock != null && lock.isHeld()) lock.release(); } catch (RuntimeException ignored) { }
            final boolean result = failed;
            if (!cancelled) ui.post(() -> { if (!cancelled) listener.finished(result); });
        }
    }
}
