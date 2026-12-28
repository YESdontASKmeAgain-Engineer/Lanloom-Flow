package com.lanloom.flow;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.SystemClock;
import android.util.AttributeSet;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.View;

/**
 * Remote screen surface. Uses the same viewport for JPEG and AVC and translates
 * input into host pointer events, seamlessly across two input devices with no
 * mode switch:
 *  - Touchscreen touches: absolute tap / drag directly on the remote desktop.
 *  - Physical touchpad / mouse: absolute pointer movement plus left / right /
 *    middle button clicks and wheel scroll.
 */
public class RemoteView extends View {

    public interface Host {
        void mouse(float x, float y, String kind, String button, int dx, int dy);

        void mouseHere(String kind, String button);

        boolean isConnected();
    }

    private static final long MOVE_INTERVAL_MS = 12;

    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.DITHER_FLAG);
    private final RectF dst = new RectF();

    private Bitmap bitmap;
    private Host host;
    private boolean renderFrame = true;
    private Viewport viewport = new Viewport(1, 1, 0, 0, Viewport.SMART);
    private int mode, videoW, videoH, imageW, imageH;
    private final PointerGate gate = new PointerGate();
    private View[] localControls = new View[0];
    private final android.graphics.Rect controlRect = new android.graphics.Rect();
    private final int[] origin = new int[2];

    void setLocalControls(View... controls) { localControls = controls; }

    // getGlobalVisibleRect includes ancestor scrolling/clipping and animation transforms.
    // Compare in root coordinates, not raw display pixels or the scaled desktop viewport.
    private boolean overControl(float x, float y) {
        getLocationInWindow(origin);
        return controlAtWindow(origin[0] + x, origin[1] + y);
    }

    private boolean controlAtWindow(float x, float y) {
        int px = (int)Math.floor(x), py = (int)Math.floor(y);
        for (View control : localControls) {
            if (control.isShown() && control.getGlobalVisibleRect(controlRect)
                    && controlRect.contains(px, py)) return true;
        }
        return false;
    }

    void trackTouch(MotionEvent e) {
        int action = e.getActionMasked();
        if (action == MotionEvent.ACTION_DOWN) {
            boolean local = controlAtWindow(e.getX(), e.getY());
            gate.touchStart(e.getDeviceId(), e.getDownTime(), local);
        } else if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
            gate.touchEnd(e.getDeviceId());
        }
    }

    boolean finishOverControl(MotionEvent e) {
        if (e.getActionMasked() != MotionEvent.ACTION_BUTTON_RELEASE || (gate.held() & e.getActionButton()) == 0) return false;
        if (!controlAtWindow(e.getX(),e.getY())) return false;
        // A local widget may consume the generic release before it reaches this view.
        return routeButton(e, true);
    }
    private android.view.TextureView texture;

    void bindTexture(android.view.TextureView view, int initialMode) {
        texture = view;
        texture.setOpaque(false);
        texture.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob) -> transformTexture());
        setMode(initialMode);
    }

    void setMode(int next) {
        mode = next;
        updateDst();
        invalidate();
    }

    void setVideoSize(int w, int h) {
        videoW = w;
        videoH = h;
        updateDst();
    }

    Viewport viewport() { return viewport; }

    private void transformTexture() {
        if (texture == null || texture.getWidth() < 1 || texture.getHeight() < 1) return;
        android.graphics.Matrix m = new android.graphics.Matrix();
        m.setRectToRect(new RectF(0, 0, texture.getWidth(), texture.getHeight()), dst,
                android.graphics.Matrix.ScaleToFit.FILL);
        texture.setTransform(m);
    }

    // touchscreen
    private int touchPointerId = -1;
    private float touchLastX;
    private float touchLastY;
    private long lastSendTime;

    public RemoteView(Context context) {
        this(context, null);
    }

    public RemoteView(Context context, AttributeSet attrs) {
        super(context, attrs);
        setFocusable(true);
        setFocusableInTouchMode(true);
    }

    public void setHost(Host host) {
        this.host = host;
    }

    public void setRenderFrame(boolean value) {
        renderFrame = value;
        updateDst();
        invalidate();
    }

    public void setBitmap(Bitmap next) {
        // Never recycle the previous frame here: with hardware acceleration the
        // render thread may still be rasterising a recorded draw that references
        // it, and recycling it mid-draw crashes the app with
        // "Canvas: trying to use a recycled bitmap". The GC frees dropped frames.
        bitmap = next;
        if (imageW != next.getWidth() || imageH != next.getHeight()) {
            imageW = next.getWidth();
            imageH = next.getHeight();
            updateDst();
        }
        invalidate();
    }

    void discardPreview() {
        bitmap = null;
        imageW = imageH = 0;
        invalidate();
    }

    public void clearBitmap() {
        cancelGestures();
        bitmap = null;
        videoW = videoH = imageW = imageH = 0;
        updateDst();
        invalidate();
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        updateDst();
    }

    private void updateDst() {
        int width = getWidth();
        int height = getHeight();
        int sw = renderFrame && imageW > 0 ? imageW : videoW;
        int sh = renderFrame && imageH > 0 ? imageH : videoH;
        Viewport next = new Viewport(width, height, sw, sh, mode, UiBundle.current.smartTolerance);
        if (viewport.left != next.left || viewport.top != next.top || viewport.width != next.width
                || viewport.height != next.height) cancelGestures();
        viewport = next;
        dst.set(next.left, next.top, next.left + next.width, next.top + next.height);
        transformTexture();
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        if (!renderFrame) {
            return;
        }
        Bitmap current = bitmap;
        if (current == null || current.isRecycled()) {
            return;
        }
        if (dst.width() <= 0 || dst.height() <= 0) {
            updateDst();
        }
        canvas.drawBitmap(current, null, dst, paint);
    }

    private float normX(float x) { return viewport.x(x); }
    private float normY(float y) { return viewport.y(y); }

    Bitmap previewFrame() { return renderFrame ? bitmap : null; }

    private void logTouchpad(String msg) {
        try {
            java.io.File f = new java.io.File(getContext().getFilesDir(), "touchpad.log");
            if (f.length() > 256 * 1024) {
                f.delete();
            }
            java.io.FileWriter w = new java.io.FileWriter(f, true);
            w.write(System.currentTimeMillis() + " " + msg + "\n");
            w.close();
        } catch (Throwable ignored) {
        }
    }

    boolean interacting() { return touchPointerId >= 0 || gate.held() != 0 || gate.touchingLocal(); }

    void cancelGestures() {
        int heldButtons = gate.held();
        if (host != null && host.isConnected()) {
            if (touchPointerId >= 0) host.mouse(normX(touchLastX), normY(touchLastY), "up", "left", 0, 0);
            if ((heldButtons & MotionEvent.BUTTON_PRIMARY) != 0) host.mouseHere("up", "left");
            if ((heldButtons & MotionEvent.BUTTON_SECONDARY) != 0) host.mouseHere("up", "right");
            if ((heldButtons & MotionEvent.BUTTON_TERTIARY) != 0) host.mouseHere("up", "middle");
        }
        touchPointerId = -1;
        gate.reset();
    }

    @Override
    public boolean onTouchEvent(MotionEvent event) {
        if (host == null || !host.isConnected()) {
            return false;
        }
        if (event.getActionMasked() == MotionEvent.ACTION_DOWN &&
                (overControl(event.getX(),event.getY()) || gate.localGesture(event.getDeviceId(),event.getDownTime())
                 || !viewport.contains(event.getX(),event.getY()))) return false;
        int source = event.getSource();
        // A hardware touchpad/mouse tap also emits touch events (T DOWN/UP)
        // alongside the GenericMotionEvent BUTTON_PRESS/RELEASE. Route those to a
        // dedicated handler; single-finger taps are dropped (the button events
        // already handle clicks) while moves forward so a long-press drag tracks
        // in real time.
        if ((source & InputDevice.SOURCE_TOUCHPAD) == InputDevice.SOURCE_TOUCHPAD
                || (source & InputDevice.SOURCE_MOUSE) == InputDevice.SOURCE_MOUSE) {
            return handleTouchpadTouch(event);
        }
        int action = event.getActionMasked();
        if (action != MotionEvent.ACTION_MOVE) logTouchpad("T " + MotionEvent.actionToString(action)
                + " src=" + source
                + " x=" + event.getX()
                + " y=" + event.getY()
                + " tool=" + event.getToolType(0));
        handleTouchMode(event, action);
        return true;
    }

    private boolean handleTouchpadTouch(MotionEvent event) {
        int action = event.getActionMasked();
        if (action != MotionEvent.ACTION_MOVE) logTouchpad("TP " + MotionEvent.actionToString(action)
                + " pc=" + event.getPointerCount()
                + " x=" + event.getX() + " y=" + event.getY());

        // Single finger: a long-press drag reports its live position here (if the
        // touchpad emits touch moves while held); forward them so the drag tracks
        // in real time instead of teleporting on release. Single taps are dropped
        // (the GenericMotionEvent button events already handle clicks).
        if (action == MotionEvent.ACTION_CANCEL) cancelGestures();
        if (action == MotionEvent.ACTION_MOVE && !gate.localGesture(event.getDeviceId(),event.getDownTime())
                && !overControl(event.getX(), event.getY())
                && (gate.held() != 0 || viewport.contains(event.getX(),event.getY()))) {
            host.mouse(normX(event.getX()), normY(event.getY()), "move", null, 0, 0);
        }
        return true;
    }

    /**
     * Physical touchpad / external mouse passthrough: a hardware touchpad sends
     * relative pointer motion and scroll as {@link GenericMotionEvent}s, not
     * touch events, so handle them here and forward pointer movement, wheel
     * scroll and button clicks to the host.
     */
    @Override
    public boolean onGenericMotionEvent(MotionEvent event) {
        if (host == null || !host.isConnected()) {
            return super.onGenericMotionEvent(event);
        }
        int source = event.getSource();
        int action = event.getActionMasked();
        boolean over = overControl(event.getX(),event.getY());
        if (action == MotionEvent.ACTION_BUTTON_PRESS || action == MotionEvent.ACTION_BUTTON_RELEASE) {
            if (!event.isFromSource(InputDevice.SOURCE_MOUSE) && !event.isFromSource(InputDevice.SOURCE_TOUCHPAD)) {
                return super.onGenericMotionEvent(event);
            }
            return routeButton(event, over);
        }
        if (over || gate.draggingControl(event.getDeviceId()) || !viewport.contains(event.getX(),event.getY())) return true;
        if (action != MotionEvent.ACTION_HOVER_MOVE) logTouchpad("GALL " + MotionEvent.actionToString(action)
                + " src=" + source
                + " vscroll=" + event.getAxisValue(MotionEvent.AXIS_VSCROLL)
                + " hscroll=" + event.getAxisValue(MotionEvent.AXIS_HSCROLL)
                + " ax=" + event.getAxisValue(MotionEvent.AXIS_X)
                + " ay=" + event.getAxisValue(MotionEvent.AXIS_Y)
                + " x=" + event.getX()
                + " y=" + event.getY());
        // Handle wheel scroll first, regardless of source: a two-finger swipe may
        // arrive as ACTION_SCROLL with a source that is not a plain touchpad/mouse.
        if (action == MotionEvent.ACTION_SCROLL) {
            float v = event.getAxisValue(MotionEvent.AXIS_VSCROLL);
            float h = event.getAxisValue(MotionEvent.AXIS_HSCROLL);
            if (v != 0f || h != 0f) {
                host.mouse(0f, 0f, "scroll", null, Math.round(h), Math.round(v));
                return true;
            }
        }
        boolean isPad = (source & InputDevice.SOURCE_TOUCHPAD) == InputDevice.SOURCE_TOUCHPAD;
        boolean isMouse = (source & InputDevice.SOURCE_MOUSE) == InputDevice.SOURCE_MOUSE;
        if (!isPad && !isMouse) {
            return super.onGenericMotionEvent(event);
        }
        if (action == MotionEvent.ACTION_HOVER_MOVE) {
            // The floating keyboard's touchpad is absolute: the pointer position maps
            // 1:1 onto the remote desktop. Forward the pointer's absolute position so
            // the host cursor stays aligned with the floating keyboard cursor.
            host.mouse(normX(event.getX()), normY(event.getY()), "move", null, 0, 0);
            return true;
        } else if (action == MotionEvent.ACTION_HOVER_ENTER || action == MotionEvent.ACTION_HOVER_EXIT) {
            return true;
        }
        return super.onGenericMotionEvent(event);
    }

    private boolean routeButton(MotionEvent event, boolean over) {
        boolean down = event.getActionMasked() == MotionEvent.ACTION_BUTTON_PRESS;
        int button = event.getActionButton();
        PointerGate.Route route = gate.button(button,down,over,viewport.contains(event.getX(),event.getY()),
                event.getDeviceId(),event.getDownTime());
        if (route == PointerGate.Route.LOCAL) return true;
        if (route == PointerGate.Route.DESKTOP) {
            // Keep the final position for touchpads which only report it on release.
            host.mouse(normX(event.getX()), normY(event.getY()), "move", null, 0, 0);
        }
        String key = button == MotionEvent.BUTTON_PRIMARY ? "left" :
                button == MotionEvent.BUTTON_SECONDARY ? "right" : "middle";
        host.mouseHere(down ? "down" : "up", key);
        return true;
    }

    private void finishTouch(float x, float y) {
        touchPointerId = -1;
        if (overControl(x,y)) host.mouseHere("up", "left");
        else host.mouse(normX(x), normY(y), "up", "left", 0, 0);
    }

    private void handleTouchMode(MotionEvent event, int action) {
        switch (action) {
            case MotionEvent.ACTION_DOWN: {
                touchPointerId = event.getPointerId(0);
                touchLastX = event.getX(0);
                touchLastY = event.getY(0);
                lastSendTime = 0;
                host.mouse(normX(touchLastX), normY(touchLastY), "down", "left", 0, 0);
                break;
            }
            case MotionEvent.ACTION_MOVE: {
                if (touchPointerId < 0) {
                    break;
                }
                int index = event.findPointerIndex(touchPointerId);
                if (index < 0) {
                    break;
                }
                if (overControl(event.getX(index), event.getY(index))) break;
                touchLastX = event.getX(index);
                touchLastY = event.getY(index);
                long now = SystemClock.uptimeMillis();
                if (now - lastSendTime >= MOVE_INTERVAL_MS) {
                    lastSendTime = now;
                    host.mouse(normX(touchLastX), normY(touchLastY), "move", null, 0, 0);
                }
                break;
            }
            case MotionEvent.ACTION_POINTER_UP: {
                // The finger that started the gesture lifted while another finger
                // stays down: finish the button press cleanly instead of tracking
                // the remaining finger with stale coordinates.
                if (touchPointerId >= 0 && event.getPointerId(event.getActionIndex()) == touchPointerId) {
                    int index = event.getActionIndex();
                    finishTouch(event.getX(index), event.getY(index));
                }
                break;
            }
            case MotionEvent.ACTION_UP: {
                if (touchPointerId < 0) {
                    break;
                }
                int index = event.findPointerIndex(touchPointerId);
                float x = index >= 0 ? event.getX(index) : touchLastX;
                float y = index >= 0 ? event.getY(index) : touchLastY;
                finishTouch(x, y);
                break;
            }
            case MotionEvent.ACTION_CANCEL: {
                if (touchPointerId >= 0) {
                    touchPointerId = -1;
                    host.mouse(normX(touchLastX), normY(touchLastY), "up", "left", 0, 0);
                }
                break;
            }
            default:
                break;
        }
    }

    @Override
    protected void onDetachedFromWindow() {
        cancelGestures();
        super.onDetachedFromWindow();
    }
}
