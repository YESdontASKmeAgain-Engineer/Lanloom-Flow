package com.lanloom.flow;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Minimal RFC 6455 WebSocket client for the Lanloom host protocol, plus the raw
 * HTTP upload used for file transfer. Implemented on plain sockets so the app
 * needs no third-party networking libraries.
 */
public class LanClient {

    public interface Listener {
        void onPaired(String version, List<ScreenInfo> screens, List<String> codecs);

        void onVideo(int width, int height, String sps, String pps);

        void onFrame(byte[] data);

        void onError(String code, String message);

        void onClosed(String reason);

        void onSettingsAck(int fps, int resolution);

        void onScreenSelected(int selected, List<ScreenInfo> screens);
        default void onNetworkTest(JSONObject event) {}
    }

    public interface UploadCallback {
        void onProgress(long sent, long total);

        void onFinished(boolean ok, String message, long bytes);
    }

    public static class ScreenInfo {
        public int index;
        public int width;
        public int height;
        public String name;

        static int positionOf(List<ScreenInfo> monitors, int index) {
            for (int pos = 0; pos < monitors.size(); pos++) {
                if (monitors.get(pos).index == index) return pos;
            }
            return -1;
        }

        static int nextIndex(List<ScreenInfo> monitors, int position) {
            if (monitors.size() < 2 || position < 0 || position >= monitors.size()) return -1;
            return monitors.get((position + 1) % monitors.size()).index;
        }
    }

    private static final String WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final int MAX_FRAME = 96 * 1024 * 1024;

    private final String host;
    private final int port;
    private final String pin;
    private final Listener listener;
    // Frames are serialised here and written by a dedicated thread so no socket
    // write ever runs on the Android main thread (that throws
    // NetworkOnMainThreadException and crashes the app right after pairing).
    private final LinkedBlockingQueue<byte[]> outgoing = new LinkedBlockingQueue<>();
    private final AtomicBoolean closedNotified = new AtomicBoolean(false);

    private volatile Socket socket;
    private volatile InputStream in;
    private volatile OutputStream out;
    private volatile boolean closing = false;
    private volatile String pairedId = "";
    private volatile String pairedName = "";
    private volatile String pathType = "";
    private volatile long sentAt, roundTrip = -1;
    public String remoteStats(boolean english) {
        if (!tailAddress(host)) return "";
        long now = System.nanoTime() / 1000000L;
        if (now - sentAt > 3500) {
            sentAt = now;
            sendJson("{\"t\":\"rtt\",\"n\":" + now + "}");
        }
        String label = "direct".equals(pathType) ? (english ? "Direct" : "直连") :
                "relay".equals(pathType) ? (english ? "Relay" : "中继") : "TS";
        return label + (roundTrip >= 0 ? " " + roundTrip + " ms" : "");
    }

    private volatile boolean canTest,preferHevc,disableHevc,hevcRequested,displayUdp;
    private volatile UdpVideo video;
    private volatile boolean allowDatagrams;
    boolean videoRoute(){return tailAddress(host);}
    public boolean udpActive(){return displayUdp;}
    public void preferHevc(boolean enabled){preferHevc=enabled;}
    public boolean retryH264(){
        if(disableHevc || !hevcRequested)return false;
        disableHevc=true;hevcRequested=false;stopStream();startStream("h264-au1");return true;
    }
    private void closeVideo(){
        UdpVideo old=video;video=null;displayUdp=false;if(old!=null)old.close();
    }
    private void offerVideo(JSONObject m)throws IOException {
        if(!allowDatagrams||closing||socket==null)return;
        closeVideo();
        UdpVideo path=new UdpVideo(java.net.InetAddress.getByName(connectedIp()),m.optInt("port"),m.optString("ticket"),this::videoFrame);
        video=path;
        if(closing||!allowDatagrams){path.close();return;}
        new Thread(path,"lanloom-video-udp").start();
    }
    private volatile boolean wanRate;
    private long rxSince,rxBytes;
    private int rxPictures;
    private synchronized void videoFrame(byte[] bytes){
        if(wanRate && !closing){
            long now=System.nanoTime();
            if(rxSince==0 || now-rxSince>3000000000L){rxSince=now;rxBytes=0;rxPictures=0;}
            else{
                rxBytes+=bytes.length;rxPictures++;
                if(now-rxSince>=1000000000L){
                    sendJson("{\"t\":\"rxVideo\",\"bytes\":"+rxBytes+",\"frames\":"+rxPictures+",\"ms\":"+((now-rxSince)/1000000)+",\"udp\":"+displayUdp+"}");
                    rxSince=now;rxBytes=0;rxPictures=0;
                }
            }
        }
        listener.onFrame(bytes);
    }
    private synchronized void resetRx(){rxSince=0;rxBytes=0;rxPictures=0;}
    public boolean supportsWanRate(){return wanRate;}
    public boolean supportsTest() { return canTest; }
    String connectedIp() throws IOException {
        Socket s=socket;
        if(s==null || s.isClosed()) throw new IOException("Disconnected");
        return Mesh.routes(host)?host:s.getInetAddress().getHostAddress();
    }
    public void testEvent(String action, int id, JSONObject result) {
        if (!canTest || closing) return;
        try {
            JSONObject packet=new JSONObject().put("t","net").put("op",action).put("id",id);
            if (result!=null) packet.put("result",result);
            sendJson(packet.toString());
        } catch (JSONException ignored) { }
    }
    public String pairedId() { return pairedId; }
    public String pairedName() { return pairedName; }

    public LanClient(String host, int port, String pin, Listener listener) {
        this.host = host;
        this.port = port;
        this.pin = pin;
        this.listener = listener;
    }

    /**
     * Accepts "192.168.0.3", "192.168.0.3:8765" or "http://192.168.0.3:8765".
     * Returns {host, port} or null when the text is not a usable address.
     */
    public static String[] parseAddress(String input) {
        String text = input == null ? "" : input.trim();
        if (text.isEmpty()) {
            return null;
        }
        if (!text.contains("://")) {
            text = "http://" + text;
        }
        try {
            URI uri = URI.create(text);
            String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
            if (!scheme.equals("http") && !scheme.equals("https") && !scheme.equals("ws") && !scheme.equals("wss")) {
                return null;
            }
            String hostPart = uri.getHost();
            if (hostPart == null || hostPart.isEmpty()) {
                return null;
            }
            int portPart = uri.getPort();
            if (portPart <= 0) {
                portPart = 8765;
            }
            return new String[]{hostPart, String.valueOf(portPart)};
        } catch (Exception error) {
            return null;
        }
    }

    interface VpnCheck { boolean accepts(String destination, String source); }
    static volatile VpnCheck vpnCheck;
    static boolean tailAddress(String address) {
        if (address == null || !address.startsWith("100.")) return false;
        String[] parts = address.split("\\.", -1);
        if (parts.length != 4) return false;
        try {
            for (String p : parts) {
                int octet = Integer.parseInt(p);
                if (octet < 0 || octet > 255 || !p.equals(Integer.toString(octet))) return false;
            }
            int second = Integer.parseInt(parts[1]);
            return second >= 64 && second <= 127;
        } catch (NumberFormatException e) { return false; }
    }
    static void requirePrivateRoute(String address) throws IOException {
        if (!tailAddress(address)) return;
        VpnCheck check = vpnCheck;
        if (check == null || !check.accepts(address, null)) throw new IOException("TAIL_OFFLINE");
    }
    private String connectSocket(Socket s) throws IOException {
        java.net.InetAddress dest = java.net.InetAddress.getByName(host);
        String ip = dest.getHostAddress();
        String local=Mesh.connect(s,ip,port);
        if(local!=null)return local;
        requirePrivateRoute(ip);
        s.connect(new InetSocketAddress(dest, port), tailAddress(ip) ? 11000 : 5000);
        if (tailAddress(ip)) {
            String source = s.getLocalAddress().getHostAddress();
            VpnCheck check = vpnCheck;
            if (!tailAddress(source) || check == null || !check.accepts(ip, source)) throw new IOException("TAIL_OFFLINE");
        }
        return "";
    }
    public String getHost() {
        return host;
    }

    public int getPort() {
        return port;
    }

    public void connect() {
        Thread thread = new Thread(this::run, "lanloom-ws");
        thread.setDaemon(true);
        thread.start();
    }

    private void run() {
        String reason = "";
        try {
            Socket s = new Socket();
            s.setTcpNoDelay(true);
            s.setReceiveBufferSize(1 << 20);
            socket = s;
            if (closing) return;
            String meshHeader=connectSocket(s);
            if (closing) return;
            in = s.getInputStream();
            out = s.getOutputStream();
            handshake(meshHeader);
            Thread writer = new Thread(this::writeLoop, "lanloom-ws-writer");
            writer.setDaemon(true);
            writer.start();
            sendFrame(0x1, pairPayload());
            readLoop();
        } catch (Exception error) {
            if (!closing) {
                String message = error.getMessage();
                reason = message == null || message.isEmpty() ? error.getClass().getSimpleName() : message;
            }
        } finally {
            closeSocket();
            if (!closing && closedNotified.compareAndSet(false, true)) {
                listener.onClosed(reason);
            }
        }
    }

    private byte[] pairPayload() throws IOException {
        try {
            JSONObject body = new JSONObject();
            body.put("t", "pair");
            body.put("pin", pin);
            body.put("netTest", 1);
            if(videoRoute())body.put("videoPath",1);
            return body.toString().getBytes(StandardCharsets.UTF_8);
        } catch (JSONException error) {
            throw new IOException("invalid pairing payload");
        }
    }

    private void handshake(String meshHeader) throws Exception {
        byte[] nonce = new byte[16];
        RANDOM.nextBytes(nonce);
        String key = Base64.getEncoder().encodeToString(nonce);
        String request = "GET /ws HTTP/1.1\r\n" + meshHeader
                + "Host: " + host + ":" + port + "\r\n"
                + "Upgrade: websocket\r\n"
                + "Connection: Upgrade\r\n"
                + "Sec-WebSocket-Key: " + key + "\r\n"
                + "Sec-WebSocket-Version: 13\r\n"
                + "User-Agent: LanloomFlow-Android/1.0\r\n\r\n";
        out.write(request.getBytes(StandardCharsets.ISO_8859_1));
        out.flush();
        ByteArrayOutputStream head = new ByteArrayOutputStream();
        byte[] tail = new byte[4];
        int count = 0;
        InputStream source = in;
        while (true) {
            int b = source.read();
            if (b < 0) {
                throw new EOFException("handshake closed");
            }
            head.write(b);
            if (head.size() > 16384) {
                throw new IOException("handshake too large");
            }
            tail[count++ & 3] = (byte) b;
            if (head.size() >= 4
                    && tail[(count - 4) & 3] == '\r'
                    && tail[(count - 3) & 3] == '\n'
                    && tail[(count - 2) & 3] == '\r'
                    && tail[(count - 1) & 3] == '\n') {
                break;
            }
        }
        String response = new String(head.toByteArray(), StandardCharsets.ISO_8859_1);
        int lineEnd = response.indexOf("\r\n");
        String status = lineEnd >= 0 ? response.substring(0, lineEnd) : response;
        if (!status.startsWith("HTTP/1.1 101") && !status.startsWith("HTTP/1.0 101")) {
            throw new IOException("refused: " + status.trim());
        }
        String expected = Base64.getEncoder().encodeToString(
                MessageDigest.getInstance("SHA-1").digest((key + WS_GUID).getBytes(StandardCharsets.ISO_8859_1)));
        if (!response.contains(expected)) {
            throw new IOException("invalid websocket accept");
        }
    }

    private void readLoop() throws Exception {
        ByteArrayOutputStream fragment = null;
        int fragmentOpcode = 0;
        byte[] mask = null;
        byte[] payload = null;
        byte[] chunk = new byte[16 * 1024];
        while (true) {
            int b0 = readByte();
            int b1 = readByte();
            boolean fin = (b0 & 0x80) != 0;
            int opcode = b0 & 0x0F;
            boolean masked = (b1 & 0x80) != 0;
            long length = b1 & 0x7F;
            if (length == 126) {
                length = ((long) readByte() << 8) | readByte();
            } else if (length == 127) {
                length = 0;
                for (int i = 0; i < 8; i++) {
                    length = (length << 8) | readByte();
                }
            }
            if (length < 0 || length > MAX_FRAME) {
                throw new IOException("frame too large");
            }
            if (masked) {
                mask = new byte[4];
                readExact(mask, 4);
            } else {
                mask = null;
            }
            // Avoid two full copies of each large, unfragmented video message.
            if (fin && opcode == 0x2 && !masked && fragment == null) {
                byte[] binary = new byte[(int) length];
                readExact(binary, binary.length);
                videoFrame(binary);
                continue;
            }
            payload = null;
            int size = (int) length;
            if (size > 0) {
                if (opcode == 0x9 || opcode == 0xA || opcode == 0x8) {
                    payload = new byte[size];
                    readExact(payload, size);
                } else {
                    payload = new byte[size];
                    int offset = 0;
                    InputStream source = in;
                    while (offset < size) {
                        int got = source.read(chunk, 0, Math.min(chunk.length, size - offset));
                        if (got < 0) {
                            throw new EOFException("connection closed");
                        }
                        System.arraycopy(chunk, 0, payload, offset, got);
                        offset += got;
                    }
                }
                if (mask != null) {
                    for (int i = 0; i < size; i++) {
                        payload[i] = (byte) (payload[i] ^ mask[i & 3]);
                    }
                }
            }
            if (opcode == 0x8) {
                sendFrame(0x8, new byte[]{0x03, (byte) 0xE8});
                throw new EOFException("closed by host");
            } else if (opcode == 0x9) {
                sendFrame(0xA, payload == null ? new byte[0] : payload);
            } else if (opcode == 0xA) {
                // pong: nothing to do
            } else if (opcode == 0x0 || opcode == 0x1 || opcode == 0x2) {
                if (opcode != 0x0) {
                    fragmentOpcode = opcode;
                    fragment = new ByteArrayOutputStream(payload == null ? 256 : Math.max(256, payload.length));
                }
                if (fragment == null) {
                    continue;
                }
                if (payload != null) {
                    fragment.write(payload, 0, payload.length);
                }
                if (fragment.size() > MAX_FRAME) {
                    throw new IOException("message too large");
                }
                if (fin) {
                    byte[] full = fragment.toByteArray();
                    int finalOpcode = fragmentOpcode;
                    fragment = null;
                    fragmentOpcode = 0;
                    if (finalOpcode == 0x1) {
                        handleText(new String(full, StandardCharsets.UTF_8));
                    } else if (finalOpcode == 0x2) {
                        videoFrame(full);
                    }
                }
            }
        }
    }

    private int readByte() throws IOException {
        int value = in.read();
        if (value < 0) {
            throw new EOFException("connection closed");
        }
        return value;
    }

    private void readExact(byte[] target, int length) throws IOException {
        int offset = 0;
        while (offset < length) {
            int got = in.read(target, offset, length - offset);
            if (got < 0) {
                throw new EOFException("connection closed");
            }
            offset += got;
        }
    }

    private void handleText(String json) {
        try {
            JSONObject message = new JSONObject(json);
            String type = message.optString("t", "");
            if ("net".equals(type) && canTest) {
                listener.onNetworkTest(message);
            } else if ("paired".equals(type)) {
                canTest = message.optInt("netTest",0)==1;
                wanRate=videoRoute()&&message.optBoolean("wanRate",false);
                pairedId = LanDiscovery.cleanId(message.optString("device_id", ""));
                pairedName = LanDiscovery.cleanName(message.optString("device_name", ""));
                listener.onPaired(message.optString("version", ""), parseScreens(message.optJSONArray("screens")),
                        parseCodecs(message.optJSONArray("codecs")));
            } else if ("rtt".equals(type)) {
                long id = message.optLong("n", -1);
                if (id == sentAt) {
                    roundTrip = Math.max(0, System.nanoTime() / 1000000L - id);
                    pathType = message.optString("route", "");
                }
            } else if ("videoOffer".equals(type)) {
                offerVideo(message);
            } else if ("video".equals(type)) {
                resetRx();
                UdpVideo path=video;int epoch=message.optInt("udpEpoch",0);
                displayUdp=epoch>0 && path!=null;
                if(epoch==0)closeVideo();
                boolean hevc="hevc-au1".equals(message.optString("codec"));
                hevcRequested=hevc;
                Runnable notify=()->listener.onVideo(message.optInt("width", 0), message.optInt("height", 0),
                        message.optString("sps", ""), hevc?"hevc":message.optString("pps", ""));
                if(epoch==0)notify.run();else if(path!=null)path.config(epoch,notify);
            } else if ("error".equals(type)) {
                listener.onError(message.optString("code", ""), message.optString("message", ""));
            } else if ("settings".equals(type)) {
                listener.onSettingsAck(message.optInt("fps", 60), message.optInt("resolution", 1080));
            } else if ("screen".equals(type)) {
                listener.onScreenSelected(message.optInt("selected", 0), parseScreens(message.optJSONArray("screens")));
            }
        } catch (Exception ignored) {
            // malformed server message: ignore and keep the stream alive
        }
    }

    private static List<ScreenInfo> parseScreens(JSONArray array) {
        List<ScreenInfo> list = new ArrayList<>();
        if (array == null) {
            return list;
        }
        for (int i = 0; i < array.length(); i++) {
            JSONObject item = array.optJSONObject(i);
            if (item == null) {
                continue;
            }
            ScreenInfo screen = new ScreenInfo();
            screen.index = item.optInt("index", i);
            screen.width = item.optInt("width", 1920);
            screen.height = item.optInt("height", 1080);
            screen.name = item.optString("name", "Display " + (i + 1));
            list.add(screen);
        }
        return list;
    }

    private static List<String> parseCodecs(JSONArray array) {
        List<String> list = new ArrayList<>();
        if (array == null) {
            return list;
        }
        for (int i = 0; i < array.length(); i++) {
            String item = array.optString(i, "");
            if (!item.isEmpty()) {
                list.add(item);
            }
        }
        return list;
    }

    private void sendFrame(int opcode, byte[] payload) {
        if (payload == null) {
            payload = new byte[0];
        }
        int length = payload.length;
        ByteArrayOutputStream frame = new ByteArrayOutputStream(length + 14);
        frame.write(0x80 | (opcode & 0x0F));
        if (length < 126) {
            frame.write(0x80 | length);
        } else if (length <= 0xFFFF) {
            frame.write(0x80 | 126);
            frame.write((length >> 8) & 0xFF);
            frame.write(length & 0xFF);
        } else {
            frame.write(0x80 | 127);
            for (int i = 7; i >= 0; i--) {
                frame.write((int) (((long) length >> (8 * i)) & 0xFF));
            }
        }
        byte[] mask = new byte[4];
        RANDOM.nextBytes(mask);
        frame.write(mask, 0, 4);
        byte[] masked = new byte[length];
        for (int i = 0; i < length; i++) {
            masked[i] = (byte) (payload[i] ^ mask[i & 3]);
        }
        frame.write(masked, 0, length);
        outgoing.offer(frame.toByteArray());
    }

    private void writeLoop() {
        try {
            while (true) {
                byte[] frame = outgoing.take();
                OutputStream target = out;
                if (target == null) {
                    return;
                }
                try {
                    target.write(frame);
                    target.flush();
                } catch (IOException error) {
                    closeSocket();
                    return;
                }
            }
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
        }
    }

    private void sendJson(String json) {
        sendFrame(0x1, json.getBytes(StandardCharsets.UTF_8));
    }

    private static double round4(double value) {
        return Math.round(value * 10000.0) / 10000.0;
    }

    public void setSettings(int fps, int resolution, int quality) {setSettings(fps,resolution,quality,0,15);}
    public void setSettings(int fps,int resolution,int quality,int mode,int mbps){
        try {
            JSONObject body = new JSONObject();
            body.put("t", "settings");
            body.put("fps", fps);
            body.put("resolution", resolution);
            body.put("quality", quality);
            if(videoRoute())body.put("wanMode",mode).put("wanMbps",mbps);
            sendJson(body.toString());
        } catch (JSONException ignored) {
            // cannot happen with primitive values
        }
    }

    public void requestFrame() {
        sendJson("{\"t\":\"next\"}");
    }

    public void startStream() {
        startStream("jpeg");
    }

    public void startStream(String codec) {
        try {
            JSONObject body = new JSONObject();
            body.put("t", "stream");
            body.put("on", true);
            body.put("codec", codec == null || codec.isEmpty() ? "jpeg" : codec);
            allowDatagrams="h264-au1".equals(codec) && videoRoute();
            if(allowDatagrams){
                hevcRequested=preferHevc&&!disableHevc;
                body.put("udpVideo",1);body.put("hevc",hevcRequested);
            }else {hevcRequested=false;closeVideo();}
            sendJson(body.toString());
        } catch (JSONException ignored) {
        }
    }

    public void stopStream() {
        allowDatagrams=false;closeVideo();
        sendJson("{\"t\":\"stream\",\"on\":false}");
    }

    public void selectScreen(int index) {
        try {
            JSONObject body = new JSONObject();
            body.put("t", "screen");
            body.put("index", index);
            sendJson(body.toString());
        } catch (JSONException ignored) {
            // cannot happen with primitive values
        }
    }

    public void mouse(float x, float y, String kind, String button, int dx, int dy) {
        try {
            JSONObject body = new JSONObject();
            body.put("t", "mouse");
            body.put("x", round4(x));
            body.put("y", round4(y));
            body.put("kind", kind);
            if (button != null && !button.isEmpty()) {
                body.put("button", button);
            }
            if ("scroll".equals(kind) || "move_rel".equals(kind)) {
                body.put("dx", dx);
                body.put("dy", dy);
            }
            sendJson(body.toString());
        } catch (JSONException ignored) {
            // cannot happen with primitive values
        }
    }

    /**
     * Click/press at the pointer's current position (physical touchpad taps).
     * "here" tells the host not to reposition the cursor before acting.
     */
    public void mouseHere(String kind, String button) {
        try {
            JSONObject body = new JSONObject();
            body.put("t", "mouse");
            body.put("x", 0);
            body.put("y", 0);
            body.put("kind", kind);
            body.put("here", true);
            if (button != null && !button.isEmpty()) {
                body.put("button", button);
            }
            sendJson(body.toString());
        } catch (JSONException ignored) {
            // cannot happen with primitive values
        }
    }

    public void key(String keyName, boolean down, List<String> mods) {
        try {
            JSONObject body = new JSONObject();
            body.put("t", "key");
            body.put("key", keyName);
            body.put("down", down);
            JSONArray array = new JSONArray();
            if (mods != null) {
                for (String mod : mods) {
                    array.put(mod);
                }
            }
            body.put("mods", array);
            sendJson(body.toString());
        } catch (JSONException ignored) {
            // cannot happen with primitive values
        }
    }

    /**
     * Types text on the host (IME commits, paste, CJK characters). Newlines are
     * sent as the Enter key because the host types literal characters otherwise.
     */
    public void typeText(String text) {
        if (text == null || text.isEmpty()) {
            return;
        }
        int i = 0;
        int length = text.length();
        while (i < length) {
            char c = text.charAt(i);
            if (c == '\n') {
                key("Enter", true, null);
                key("Enter", false, null);
                i++;
                continue;
            }
            if (c == '\r') {
                i++;
                continue;
            }
            int end = i;
            int count = 0;
            while (end < length && count < 12) {
                char next = text.charAt(end);
                if (next == '\n' || next == '\r') {
                    break;
                }
                int cp = text.codePointAt(end);
                end += Character.charCount(cp);
                count++;
            }
            String chunk = text.substring(i, end);
            try {
                JSONObject body = new JSONObject();
                body.put("t", "key");
                body.put("key", "");
                body.put("down", false);
                body.put("mods", new JSONArray());
                body.put("repeat_text", chunk);
                sendJson(body.toString());
            } catch (JSONException ignored) {
                // cannot happen with a string value
            }
            i = end;
        }
    }

    public void disconnect() {
        closing = true;
        sendFrame(0x8, new byte[]{0x03, (byte) 0xE8});
        closeSocket();
    }

    private void closeSocket() {
        allowDatagrams=false;closeVideo();
        Socket s = socket;
        socket = null;
        if (s != null) {
            try {
                s.close();
            } catch (IOException ignored) {
                // nothing to do
            }
        }
    }

    /**
     * Uploads one file to the host's /file endpoint using the paired PIN.
     * Runs on its own thread; callbacks arrive on that thread.
     */
    public void upload(final String uploadPin, final InputStream stream, final String name,
                       final long size, final UploadCallback callback) {
        Thread thread = new Thread(() -> {
            long sent = 0;
            boolean ok = false;
            String message = "";
            try (InputStream body = stream; Socket s = new Socket()) {
                String meshHeader=connectSocket(s);
                s.setSoTimeout(60000);
                OutputStream o = s.getOutputStream();
                String encoded = URLEncoder.encode(name == null || name.isEmpty() ? "file" : name, "UTF-8")
                        .replace("+", "%20");
                String head = "POST /file HTTP/1.1\r\n" + meshHeader
                        + "Host: " + host + ":" + port + "\r\n"
                        + "X-Lanloom-Pin: " + uploadPin + "\r\n"
                        + "X-Filename: " + encoded + "\r\n"
                        + "Content-Type: application/octet-stream\r\n"
                        + "Content-Length: " + size + "\r\n"
                        + "Connection: close\r\n\r\n";
                o.write(head.getBytes(StandardCharsets.ISO_8859_1));
                o.flush();
                byte[] buffer = new byte[64 * 1024];
                long lastReport = 0;
                int read;
                while ((read = body.read(buffer)) > 0) {
                    o.write(buffer, 0, read);
                    sent += read;
                    long now = System.currentTimeMillis();
                    if (now - lastReport > 150) {
                        lastReport = now;
                        callback.onProgress(sent, size);
                    }
                }
                o.flush();
                callback.onProgress(sent, size);
                BufferedInputStream response = new BufferedInputStream(s.getInputStream());
                String statusLine = readLine(response);
                String status = statusLine == null ? "" : statusLine;
                int code = 0;
                String[] parts = status.split(" ");
                if (parts.length >= 2) {
                    try {
                        code = Integer.parseInt(parts[1].trim());
                    } catch (NumberFormatException ignored) {
                        code = 0;
                    }
                }
                // Skip response headers, then read the body.
                String line;
                while ((line = readLine(response)) != null && !line.isEmpty()) {
                    // skip
                }
                ByteArrayOutputStream rest = new ByteArrayOutputStream();
                byte[] chunk = new byte[8 * 1024];
                int got;
                while ((got = response.read(chunk)) > 0) {
                    rest.write(chunk, 0, got);
                }
                String text = new String(rest.toByteArray(), StandardCharsets.UTF_8);
                if (code == 200) {
                    ok = true;
                    try {
                        JSONObject saved = new JSONObject(text);
                        message = saved.optString("name", name);
                    } catch (Exception error) {
                        message = name == null ? "" : name;
                    }
                } else {
                    message = text.trim().isEmpty() ? ("HTTP " + code) : text.trim();
                }
            } catch (Exception error) {
                String detail = error.getMessage();
                message = detail == null || detail.isEmpty() ? error.getClass().getSimpleName() : detail;
            }
            callback.onFinished(ok, message, sent);
        }, "lanloom-upload");
        thread.setDaemon(true);
        thread.start();
    }

    private static String readLine(InputStream input) throws IOException {
        ByteArrayOutputStream line = new ByteArrayOutputStream();
        int value;
        boolean any = false;
        while ((value = input.read()) >= 0) {
            any = true;
            if (value == '\n') {
                break;
            }
            if (value != '\r') {
                line.write(value);
            }
        }
        if (!any) {
            return null;
        }
        return new String(line.toByteArray(), StandardCharsets.ISO_8859_1);
    }
}
