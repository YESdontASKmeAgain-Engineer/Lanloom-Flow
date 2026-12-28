package com.lanloom.flow;

/** Two separable triangular passes, on a maximum 160 x 160 RGB backdrop. */
final class Frost {
    static void blur(int[] pixels, int[] tmp, int w, int h) {
        blur(pixels, tmp, w, h, 2);
    }
    static void blur(int[] pixels, int[] tmp, int w, int h, int passes) {
        for (int pass = 0; pass < passes; pass++) {
            for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
                int i = y*w+x;
                tmp[i] = mix(pixels[x == 0 ? i : i-1],pixels[i],pixels[x == w-1 ? i : i+1]);
            }
            for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
                int i = y*w+x;
                pixels[i] = mix(tmp[y == 0 ? i : i-w],tmp[i],tmp[y == h-1 ? i : i+w]);
            }
        }
    }
    private static int mix(int a, int b, int c) {
        int rb = ((a&0xff00ff)+2*(b&0xff00ff)+(c&0xff00ff)+0x020002) >>> 2;
        int g = ((a&0xff00)+2*(b&0xff00)+(c&0xff00)+0x0200) >>> 2;
        return 0xff000000 | (rb&0xff00ff) | (g&0xff00);
    }
}
