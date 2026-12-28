package com.lanloom.flow;

import android.media.MediaCodecInfo;
import android.media.MediaCodecList;
import android.os.Build;
import java.util.ArrayList;
import java.util.Locale;

/** Rate ceilings are recommendations based on advertised support, not measured FPS. */
final class StreamAdvice {
    final int resolution, fps, width, height;
    StreamAdvice(int res, int hz, int w, int h) {
        resolution = res; fps = hz; width = w; height = h;
    }
    interface Support { boolean allows(int w, int h, int rate); }
    static StreamAdvice choose(int screenW, int screenH, int longEdge, float hz, Support support) {
        if (screenW < 2 || screenH < 2 || longEdge < 2) return null;
        int source = Math.max(screenW, screenH);
        int goal = Math.min(source, longEdge);
        int best = goal > 2688 ? 2160 : goal > 1920 ? 1440 : 1080;
        // Prefer sharp 60+ over 30 fps at a higher resolution. Never upscale a source.
        for (int floor : new int[]{60, 30}) {
            for (int res : new int[]{2160, 1440, 1080}) {
                if (res > best) continue;
                int limit = res == 2160 ? 3840 : res == 1440 ? 2560 : 1920;
                double scale = Math.min(1.0, (double)limit / source);
                int w = Math.max(2, (int)(screenW*scale) & ~1);
                int h = Math.max(2, (int)(screenH*scale) & ~1);
                for (int rate : new int[]{120,90,60,30}) {
                    if (rate < floor || (floor == 30 && rate != 30) || rate > hz+1) continue;
                    if (support.allows(w,h,rate)) return new StreamAdvice(res,rate,w,h);
                }
            }
        }
        return null;
    }
    static StreamAdvice inspect(int sw, int sh, int edge, float hz) {
        ArrayList<MediaCodecInfo.VideoCapabilities> decoders = new ArrayList<>();
        try {
            for (MediaCodecInfo info : new MediaCodecList(MediaCodecList.REGULAR_CODECS).getCodecInfos()) {
                if (info.isEncoder()) continue;
                String name = info.getName().toLowerCase(Locale.ROOT);
                if (Build.VERSION.SDK_INT >= 29 ? !info.isHardwareAccelerated()
                        : name.startsWith("omx.google.") || name.startsWith("c2.android.") || name.contains(".sw.")) continue;
                try {
                    MediaCodecInfo.CodecCapabilities caps = info.getCapabilitiesForType("video/avc");
                    if (caps.isFeatureRequired(MediaCodecInfo.CodecCapabilities.FEATURE_SecurePlayback)
                            || caps.isFeatureRequired(MediaCodecInfo.CodecCapabilities.FEATURE_TunneledPlayback)) continue;
                    for (MediaCodecInfo.CodecProfileLevel profile : caps.profileLevels) {
                        if (profile.profile == MediaCodecInfo.CodecProfileLevel.AVCProfileHigh) {
                            decoders.add(caps.getVideoCapabilities()); break;
                        }
                    }
                } catch (RuntimeException ignored) { }
            }
        } catch (RuntimeException ignored) { return null; }
        return choose(sw,sh,edge,hz,(w,h,rate) -> {
            for (MediaCodecInfo.VideoCapabilities caps : decoders) {
                try {
                    if (!caps.areSizeAndRateSupported(w,h,rate)) continue;
                    android.util.Range<Double> measured = caps.getAchievableFrameRatesFor(w,h);
                    if (measured == null || measured.getUpper()+1 >= rate) return true;
                } catch (RuntimeException ignored) { }
            }
            return false;
        });
    }
}
