package com.lanloom.flow;

/** Main-thread policy. A failure is local to a display visit, never a preference. */
final class VideoRecovery {
    enum Action { KEEP_JPEG, REQUEST_AVC, WAIT_FOR_CONFIG, UNCHANGED }
    private boolean retryAvailable;
    void reset() { retryAvailable = false; }
    Action selected(boolean changed, boolean supported, boolean jpegOnly, boolean trying) {
        if (!supported || jpegOnly) { reset(); return Action.KEEP_JPEG; }
        if (!changed && trying) return Action.UNCHANGED;
        retryAvailable = true;
        // The PC automatically restarts an active AVC stream after its screen ack.
        return trying ? Action.WAIT_FOR_CONFIG : Action.REQUEST_AVC;
    }
    boolean scheduleRetry(boolean supported, boolean jpegOnly) {
        boolean retry = retryAvailable && supported && !jpegOnly;
        reset();
        return retry;
    }
    static boolean canRetry(boolean connected, boolean foreground, boolean switching,
                            boolean supported, boolean jpegOnly, boolean trying) {
        return connected && foreground && !switching && supported && !jpegOnly && !trying;
    }
}
