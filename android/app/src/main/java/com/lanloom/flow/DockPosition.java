package com.lanloom.flow;

/** Store a fraction, not display pixels, so position survives rotation and folding. */
final class DockPosition {
    final boolean left, tucked;
    final float fraction;
    DockPosition(float center, float finger, float top, float minX, float maxX,
                 float minY, float maxY, float edge) {
        boolean atLeft = finger <= minX + edge;
        boolean atRight = finger >= maxX - edge;
        tucked = atLeft || atRight;
        left = tucked ? atLeft : center < (minX + maxX) / 2f;
        fraction = maxY <= minY ? .5f : Math.max(0f,Math.min(1f,(top-minY)/(maxY-minY)));
    }
    static boolean moved(float dx,float dy,int slop) { return dx*dx+dy*dy > slop*slop; }
    static float limit(float value,float min,float max) { return Math.max(min,Math.min(value,max)); }
}
