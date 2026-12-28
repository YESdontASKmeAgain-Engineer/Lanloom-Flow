package com.lanloom.flow;

import android.content.res.ColorStateList;
import android.graphics.*;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.SystemClock;
import android.view.PixelCopy;
import android.view.Surface;
import android.view.View;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.concurrent.atomic.AtomicBoolean;

/** Sample only the video layer (never the window). No readback on the UI thread.
 * A single small blurred frame supplies all capsules. Text and desktop stay sharp. */
final class GlassControls {
    private final RemoteView desktop;
    private final ArrayList<Capsule> buttons = new ArrayList<>();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final HandlerThread thread = new HandlerThread("lanloom-frost", android.os.Process.THREAD_PRIORITY_BACKGROUND);
    private final Handler worker;
    private final AtomicBoolean busy = new AtomicBoolean();
    private volatile int epoch;
    private boolean dark, stopped;
    private long next;
    private Bitmap backdrop;
    private final Paint sample = new Paint(Paint.FILTER_BITMAP_FLAG);

    GlassControls(RemoteView desktop, TextView... controls) {
        this.desktop = desktop;
        desktop.setLocalControls(controls);
        thread.start();
        worker = new Handler(thread.getLooper());
        for (TextView view : controls) {
            Capsule glass = new Capsule(view);
            buttons.add(glass);
            int x = view.getPaddingLeft(), y = view.getPaddingTop();
            view.setBackground(new RippleDrawable(ColorStateList.valueOf(0x3386ABEC), glass,
                    Ui.round(view.getContext(), 0xffffffff, 100f)));
            view.setPadding(x,y,x,y);
            view.setSingleLine(true);
            view.setEllipsize(android.text.TextUtils.TruncateAt.END);
            view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
            if (view.getId() == R.id.menuFab || view.getId() == R.id.switchScreenBtn) continue;
            view.setOnTouchListener((v,e) -> {
                int action = e.getActionMasked();
                boolean press = action == android.view.MotionEvent.ACTION_DOWN;
                if (press || action == android.view.MotionEvent.ACTION_UP || action == android.view.MotionEvent.ACTION_CANCEL) {
                    float scale = press ? .96f : 1f;
                    v.animate().scaleX(scale).scaleY(scale).setDuration(press ? 85 : 145).start();
                }
                return false;
            });
        }
    }

    void style(boolean night, boolean open, boolean uploading) {
        dark = night;
        for (Capsule g : buttons) {
            int id = g.button.getId();
            g.accent = (id == R.id.menuFab && open) || (id == R.id.btnFile && uploading);
            g.button.setTextColor(g.accent || night ? 0xfff7faff : 0xff13253d);
            g.invalidateSelf();
        }
        next = 0;
    }

    void clear() {
        epoch++;
        next = 0;
        backdrop = null;
        for (Capsule g : buttons) g.invalidateSelf();
    }

    void close() { stopped = true; clear(); thread.quitSafely(); }

    void sample(Surface surface, int w, int h, boolean expanded) {
        long now = SystemClock.uptimeMillis();
        if (stopped || now < next || busy.get() || !desktop.isShown() || !desktop.hasWindowFocus()) return;
        Bitmap jpeg = surface == null ? desktop.previewFrame() : null;
        if (jpeg != null) { w = jpeg.getWidth(); h = jpeg.getHeight(); }
        if ((surface == null && jpeg == null) || w < 2 || h < 2) return;
        next = now + (expanded ? 240 : 650);
        int ticket = epoch;
        float ratio = 160f / Math.max(w,h);
        int sw = Math.max(2, Math.round(w*ratio)), sh = Math.max(2, Math.round(h*ratio));
        if (!busy.compareAndSet(false,true)) return;
        worker.post(() -> {
            try {
                if (epoch != ticket) { busy.set(false); return; }
                Bitmap tiny = Bitmap.createBitmap(sw,sh,Bitmap.Config.ARGB_8888);
                if (jpeg != null && !jpeg.isRecycled()) {
                    new Canvas(tiny).drawBitmap(jpeg, null, new Rect(0,0,sw,sh), sample);
                    finish(tiny,ticket);
                } else if (surface != null && surface.isValid()) {
                    PixelCopy.request(surface,tiny,result -> {
                        if (result == PixelCopy.SUCCESS) finish(tiny,ticket);
                        else failed(ticket);
                    },worker);
                } else failed(ticket);
            } catch (RuntimeException | OutOfMemoryError unavailable) { failed(ticket); }
        });
    }

    private void failed(int ticket) {
        main.post(() -> {
            busy.set(false);
            if (ticket == epoch) { clear(); next = SystemClock.uptimeMillis()+3000; }
        });
    }

    private void finish(Bitmap tiny, int ticket) {
        if (ticket != epoch) { busy.set(false); return; }
        try {
            int w = tiny.getWidth(), h = tiny.getHeight();
            int[] pixels = new int[w*h], temp = new int[w*h];
            tiny.getPixels(pixels,0,w,0,0,w,h);
            Frost.blur(pixels,temp,w,h,UiBundle.current.blur);
            tiny.setPixels(pixels,0,w,0,0,w,h);
            main.post(() -> {
                busy.set(false);
                if (epoch != ticket || stopped) return;
                backdrop = tiny;
                for (Capsule g : buttons) if (g.button.isShown()) g.invalidateSelf();
            });
        } catch (RuntimeException | OutOfMemoryError unavailable) { failed(ticket); }
    }

    private final class Capsule extends Drawable {
        final TextView button;
        final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
        final RectF rect = new RectF();
        final RectF window = new RectF();
        final Path clip = new Path();
        final int[] origin = new int[2], pos = new int[2];
        boolean accent;
        int opacity = 255;
        Capsule(TextView view) { button = view; }
        @Override public void draw(Canvas canvas) {
            rect.set(getBounds());
            if (rect.isEmpty()) return;
            float radius = Math.min(rect.height()/2f, Ui.dp(button.getContext(), UiBundle.current.radius));
            paint.setStyle(Paint.Style.FILL);
            paint.setShader(null);
            if (backdrop != null) {
                button.getLocationInWindow(pos); desktop.getLocationInWindow(origin);
                Viewport v = desktop.viewport();
                float x = v.left + origin[0] - pos[0], y = v.top + origin[1] - pos[1];
                window.set(x,y,x+v.width,y+v.height);
                clip.rewind(); clip.addRoundRect(rect,radius,radius,Path.Direction.CW);
                int save = canvas.save(); canvas.clipPath(clip);
                paint.setColor(0xff101724); paint.setAlpha(opacity);
                canvas.drawRect(rect,paint); canvas.drawBitmap(backdrop,null,window,paint);
                canvas.restoreToCount(save);
            }
            UiBundle ui = UiBundle.current;
            int alpha = ui.glassAlpha * 255 / 100;
            int top = accent ? (0xe5000000 | ui.accent) : ((alpha+8)<<24) | (dark ? 0x223043 : 0xf8fbff);
            int bottom = accent ? (0xf0000000 | ui.accent) : ((alpha-7)<<24) | (dark ? 0x141d2d : 0xe2ebf5);
            paint.setShader(new LinearGradient(0,0,0,rect.height(),top,bottom,Shader.TileMode.CLAMP));
            paint.setAlpha(opacity);
            canvas.drawRoundRect(rect,radius,radius,paint);
            paint.setShader(null);
            if (button.isHovered() || button.isPressed()) {
                paint.setColor(0x267daefa); canvas.drawRoundRect(rect,radius,radius,paint);
            }
            float edge = Math.max(1f,button.getResources().getDisplayMetrics().density * (button.isFocused() ? 2f : .75f));
            paint.setStyle(Paint.Style.STROKE); paint.setStrokeWidth(edge);
            rect.inset(edge/2,edge/2);
            paint.setColor(button.isFocused() ? 0xff548fe9 : dark ? 0x60eef6ff : 0xc9ffffff);
            canvas.drawRoundRect(rect,radius,radius,paint);
        }
        @Override public void setAlpha(int alpha) { opacity = alpha; invalidateSelf(); }
        @Override public void setColorFilter(ColorFilter filter) { paint.setColorFilter(filter); }
        @Override public int getOpacity() { return PixelFormat.TRANSLUCENT; }
        @Override public boolean isStateful() { return true; }
        @Override protected boolean onStateChange(int[] state) { invalidateSelf(); return true; }
    }
}
