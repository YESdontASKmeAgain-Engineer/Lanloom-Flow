package com.lanloom.flow;

/** Only a press accepted by the desktop may produce a remote release. */
final class PointerGate {
    enum Route { LOCAL, DESKTOP, RELEASE_HERE }
    private int held;
    private int controlDevice = -1;
    private long controlDown = -1;
    private boolean controlTouch;

    void touchStart(int device, long downTime, boolean local) {
        controlTouch = local;
        controlDevice = local ? device : -1;
        controlDown = local ? downTime : -1;
    }

    void touchEnd(int device) {
        // Keep the gesture ID for a matching late BUTTON_PRESS, not a time-based cooldown.
        if (controlDevice == device) controlTouch = false;
    }

    boolean localGesture(int device, long downTime) {
        return device == controlDevice && (controlTouch || (downTime > 0 && controlDown == downTime));
    }

    Route button(int mask, boolean down, boolean overControl, boolean inPicture, int device, long downTime) {
        if (mask != 1 && mask != 2 && mask != 4) return Route.LOCAL;
        if (down) {
            if (overControl || !inPicture || localGesture(device,downTime) || (held & mask) != 0) return Route.LOCAL;
            held |= mask;
            return Route.DESKTOP;
        }
        if ((held & mask) == 0) return Route.LOCAL;
        held &= ~mask;
        return overControl ? Route.RELEASE_HERE : Route.DESKTOP;
    }

    boolean draggingControl(int device) { return controlTouch && controlDevice == device; }
    boolean touchingLocal() { return controlTouch; }
    int held() { return held; }
    void reset() {
        held = 0;
        controlDevice = -1;
        controlDown = -1;
        controlTouch = false;
    }
}
