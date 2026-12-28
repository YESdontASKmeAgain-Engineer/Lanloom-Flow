package com.lanloom.flow;

/** One transform for the video, preview, button backdrops and pointer coordinates. */
final class Viewport {
    static final int SMART = 0, FIT = 1, STRETCH = 2, CROP = 3;
    final float left, top, width, height;

    Viewport(int vw, int vh, int sw, int sh, int mode) {
        this(vw,vh,sw,sh,mode,8);
    }
    Viewport(int vw, int vh, int sw, int sh, int mode, int tolerance) {
        float w = Math.max(1, vw), h = Math.max(1, vh);
        if (sw > 0 && sh > 0) {
            float sx = w / sw, sy = h / sh;
            if (mode == SMART) mode = Math.max(sx, sy) <= Math.min(sx, sy) * (1f + tolerance / 100f) ? STRETCH : FIT;
            if (mode != STRETCH) {
                float scale = mode == CROP ? Math.max(sx, sy) : Math.min(sx, sy);
                w = Math.round(sw * scale);
                h = Math.round(sh * scale);
            }
        }
        width = Math.max(1, w);
        height = Math.max(1, h);
        left = (vw - width) * 0.5f;
        top = (vh - height) * 0.5f;
    }

    boolean contains(float x, float y) {
        return x >= left && y >= top && x < left + width && y < top + height;
    }
    float x(float px) { return Math.max(0f, Math.min(1f, (px - left) / width)); }
    float y(float py) { return Math.max(0f, Math.min(1f, (py - top) / height)); }

    static boolean stackTools(int space, int tools, int actions, int gap) {
        return space < tools + actions + gap;
    }
}
