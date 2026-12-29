package com.lanloom.flow;

import android.graphics.SurfaceTexture;
import android.media.MediaCodec;
import android.media.MediaFormat;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;
import android.view.Surface;

import java.nio.ByteBuffer;
import java.util.ArrayDeque;
import java.util.Base64;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/** One decoder per stream. Buffer callbacks, configuration and release are serialized off the UI thread. */
public final class H264Decoder {
    public interface Events {
        void onFailure(H264Decoder decoder, String reason);
        void onOutput(H264Decoder decoder, String name);
    }

    // One serial queue for this process. A replacement cannot configure the same
    // SurfaceTexture until the previous codec and its Surface have been released.
    private static final Handler work = startWorker();
    private static Handler startWorker() {
        HandlerThread thread = new HandlerThread("lanloom-avc");
        thread.start();
        return new Handler(thread.getLooper());
    }
    private final Events events;
    private final AtomicBoolean closed = new AtomicBoolean();
    private final AtomicInteger outstanding = new AtomicInteger();
    private final AtomicInteger queuedBytes = new AtomicInteger();
    // A 120 Hz sender can produce 16 frames in 133 ms while the old codec is
    // still shutting down. Only allow extra headroom during a bounded startup.
    private volatile long startingUntil;
    private final ArrayDeque<byte[]> packets = new ArrayDeque<>();
    private final ArrayDeque<Integer> available = new ArrayDeque<>();
    private MediaCodec codec;
    private volatile Surface surface;

    // Borrow, never own: PixelCopy reads the codec surface without the HUD.
    Surface backdropSource() { return closed.get() ? null : surface; }
    private long lastPts;
    private volatile int outputs;
    boolean hasRenderedOutput() { return !closed.get() && outputs > 0; }

    public H264Decoder(Events events) {
        this.events = events;
    }

    private static ByteBuffer csd(String encoded, int expected) {
        byte[] bytes = Base64.getDecoder().decode(encoded);
        if (bytes.length < 6 || bytes[0] != 0 || bytes[1] != 0 || bytes[2] != 0
                || bytes[3] != 1 || (bytes[4] & 31) != expected) {
            throw new IllegalArgumentException("Invalid SPS/PPS");
        }
        return ByteBuffer.wrap(bytes);
    }

    static String hardwareHevc(int width,int height) {
        try {
            for(android.media.MediaCodecInfo info:new android.media.MediaCodecList(android.media.MediaCodecList.REGULAR_CODECS).getCodecInfos()){
                if(info.isEncoder())continue;
                String name=info.getName().toLowerCase(java.util.Locale.ROOT);
                if(android.os.Build.VERSION.SDK_INT>=29 ? !info.isHardwareAccelerated() :
                    name.startsWith("omx.google.")||name.startsWith("c2.android.")||name.startsWith("c2.google."))continue;
                for(String mime:info.getSupportedTypes())if("video/hevc".equalsIgnoreCase(mime)){
                    android.media.MediaCodecInfo.VideoCapabilities caps=info.getCapabilitiesForType(mime).getVideoCapabilities();
                    if(caps!=null&&caps.isSizeSupported(width,height))return info.getName();
                }
            }
        }catch(RuntimeException ignored) { }
        return null;
    }

    public void start(int width, int height, String sps, String pps, SurfaceTexture texture) {
        startingUntil = SystemClock.uptimeMillis() + 600;
        work.post(() -> {
            if (closed.get()) return;
            try {
                surface = new Surface(texture);
                boolean hevc="hevc".equals(pps);
                MediaFormat format = MediaFormat.createVideoFormat(hevc?"video/hevc":"video/avc", width, height);
                if(hevc){
                    byte[] config=Base64.getDecoder().decode(sps);
                    if(config.length<18 || config.length>65536 || ByteBuffer.wrap(config).getInt()!=1 || ((config[4]>>1)&63)!=32)
                        throw new IllegalArgumentException("Invalid HEVC config");
                    format.setByteBuffer("csd-0",ByteBuffer.wrap(config));
                    String name=hardwareHevc(width,height);
                    if(name==null)throw new IllegalStateException("HEVC hardware unavailable");
                    codec=MediaCodec.createByCodecName(name);
                }else{
                    format.setByteBuffer("csd-0", csd(sps, 7));
                    format.setByteBuffer("csd-1", csd(pps, 8));
                    codec = MediaCodec.createDecoderByType("video/avc");
                }
                format.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, Math.max(2 * 1024 * 1024, width * height));
                codec.setCallback(callback, work);
                codec.configure(format, surface, null, 0);
                codec.start();
            } catch (Exception error) {
                fail("configure: " + error);
            }
        });
    }

    public void feed(byte[] accessUnit) {
        if (closed.get()) return;
        int pending = outstanding.incrementAndGet();
        int bytes = queuedBytes.addAndGet(accessUnit.length);
        if (pending > (SystemClock.uptimeMillis() < startingUntil ? 48 : 16) || bytes > 12 * 1024 * 1024) {
            fail("input backlog: frames=" + pending + " bytes=" + bytes);
            return;
        }
        work.post(() -> {
            if (closed.get()) return;
            packets.addLast(accessUnit);
            pump();
        });
    }

    private void pump() {
        try {
            while (!closed.get() && !available.isEmpty() && !packets.isEmpty()) {
                int index = available.removeFirst();
                ByteBuffer buffer = codec.getInputBuffer(index);
                byte[] frame = packets.removeFirst();
                if (buffer == null || buffer.capacity() < frame.length) {
                    fail("insufficient input buffer: " + frame.length);
                    return;
                }
                buffer.clear();
                buffer.put(frame);
                lastPts = Math.max(lastPts + 1, SystemClock.elapsedRealtimeNanos() / 1000L);
                codec.queueInputBuffer(index, 0, frame.length, lastPts, 0);
                queuedBytes.addAndGet(-frame.length);
                outstanding.decrementAndGet();
            }
        } catch (Exception error) {
            fail("input: " + error);
        }
    }

    private final MediaCodec.Callback callback = new MediaCodec.Callback() {
        @Override public void onInputBufferAvailable(MediaCodec c, int index) {
            if (closed.get()) return;
            available.addLast(index);
            pump();
        }

        @Override public void onOutputBufferAvailable(MediaCodec c, int index, MediaCodec.BufferInfo info) {
            if (closed.get()) return;
            try {
                boolean render = (info.flags & (MediaCodec.BUFFER_FLAG_CODEC_CONFIG | MediaCodec.BUFFER_FLAG_END_OF_STREAM)) == 0;
                c.releaseOutputBuffer(index, render);
                if (render && ++outputs == 1) events.onOutput(H264Decoder.this, c.getName());
            } catch (Exception error) {
                fail("output: " + error);
            }
        }

        @Override public void onOutputFormatChanged(MediaCodec c, MediaFormat format) { }
        @Override public void onError(MediaCodec c, MediaCodec.CodecException error) {
            fail(error.getDiagnosticInfo());
        }
    };

    private void fail(String reason) {
        if (closeOnce()) events.onFailure(this, reason);
    }

    private synchronized boolean closeOnce() {
        if (!closed.compareAndSet(false,true)) return false;
        work.post(this::release);
        return true;
    }

    public void stop() { closeOnce(); }

    private void release() {
        packets.clear();
        available.clear();
        if (codec != null) {
            try { codec.stop(); } catch (RuntimeException ignored) { }
            try { codec.release(); } catch (RuntimeException ignored) { }
        }
        if (surface != null) {
            try { surface.release(); } catch (RuntimeException ignored) { }
            surface = null;
        }
        codec = null;
    }
}
