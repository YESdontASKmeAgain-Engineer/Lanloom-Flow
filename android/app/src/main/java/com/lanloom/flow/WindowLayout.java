package com.lanloom.flow;

import android.app.Activity;
import android.os.Build;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.TextView;

/** Reflow only the controls; insets never shrink the desktop or its input layer. */
final class WindowLayout {
    private final Activity activity;
    private final View root, connect, content, card, top, actions, tools, bottom, stats, hint;
    private final TextView menu, cycle, hero, subtitle;
    private int l, t, r, b, pageL, pageT, pageR, pageB;
    private boolean left, expanded, posted, dragging, tucked;
    private float fraction = 1f;
    private int low, high, minX, maxX;
    private final Prefs prefs;
    private final Runnable dockChanged;
    private final Runnable idle = () -> fade();
    private boolean pressed;
    private void fade() {
        if (!expanded && !pressed && tools.isShown()) tools.animate().alpha(tucked ? .62f : UiBundle.current.idleAlpha / 100f).setDuration(260).start();
    }
    void wake() {
        tools.removeCallbacks(idle);
        tools.animate().cancel();
        tools.setAlpha(1f);
        if (!expanded && !pressed) tools.postDelayed(idle,UiBundle.current.idleSeconds * 1000L);
    }
    boolean tucked() { return tucked; }
    boolean isPressed() { return pressed; }
    void cancelDrag() {
        if (!pressed) return;
        pressed = dragging = false;
        for (View v : new View[]{menu,cycle}) {
            v.animate().cancel(); v.setPressed(false); v.setScaleX(1f); v.setScaleY(1f);
        }
        wake(); schedule();
    }
    void restore() {
        tucked = false;
        prefs.saveDock(left,fraction,false);
        dockChanged.run();
    }
    private void dragTarget(TextView target) {
        target.setOnTouchListener(new View.OnTouchListener() {
            float firstX,firstY,initialX,initialY;
            final int slop = android.view.ViewConfiguration.get(activity).getScaledTouchSlop();
            boolean cancelled;
            @Override public boolean onTouch(View v, android.view.MotionEvent e) {
                int action = e.getActionMasked();
                if (action == android.view.MotionEvent.ACTION_DOWN) {
                    if (pressed) return true;
                    if (e.isFromSource(android.view.InputDevice.SOURCE_MOUSE)
                            && (e.getButtonState() & (android.view.MotionEvent.BUTTON_SECONDARY | android.view.MotionEvent.BUTTON_TERTIARY)) != 0) return true;
                    pressed = true; cancelled = false; dragging = false; wake();
                    firstX = e.getRawX(); firstY = e.getRawY();
                    initialX = tools.getX(); initialY = tools.getY();
                    v.setPressed(true); v.animate().scaleX(.96f).scaleY(.96f).setDuration(80).start();
                    v.getParent().requestDisallowInterceptTouchEvent(true);
                    return true;
                }
                if (!pressed) return true;
                if (action == android.view.MotionEvent.ACTION_POINTER_DOWN || action == android.view.MotionEvent.ACTION_CANCEL) cancelled = true;
                float dx = e.getRawX()-firstX, dy = e.getRawY()-firstY;
                if (!cancelled && (action == android.view.MotionEvent.ACTION_MOVE || action == android.view.MotionEvent.ACTION_UP)) {
                    if (!dragging && DockPosition.moved(dx,dy,slop)) dragging = true;
                    if (dragging) {
                        tools.setX(DockPosition.limit(initialX+dx,minX,maxX-tools.getWidth()));
                        tools.setY(DockPosition.limit(initialY+dy,low,high));
                    }
                }
                if (action == android.view.MotionEvent.ACTION_UP || action == android.view.MotionEvent.ACTION_CANCEL) {
                    boolean tap = !dragging && !cancelled;
                    if (dragging && !cancelled) {
                        int[] location = new int[2]; root.getLocationOnScreen(location);
                        DockPosition p = new DockPosition(tools.getX()+tools.getWidth()/2f,e.getRawX()-location[0],
                                tools.getY(),minX,maxX,low,high,dp(10));
                        left = p.left; fraction = p.fraction; tucked = p.tucked;
                        prefs.saveDock(left,fraction,tucked);
                    }
                    boolean wasDrag = dragging;
                    pressed = dragging = false;
                    v.setPressed(false); v.animate().scaleX(1f).scaleY(1f).setDuration(130).start();
                    v.getParent().requestDisallowInterceptTouchEvent(false);
                    if (tap) v.performClick();
                    else if (wasDrag) { dockChanged.run(); schedule(); }
                    wake();
                }
                return true;
            }
        });
    }
    private int dp(float n) { return Ui.dp(activity, n); }
    WindowLayout(Activity a, Prefs prefs, Runnable changed) {
        activity = a;
        this.prefs = prefs;
        dockChanged = changed;
        left = prefs.leftHanded();
        fraction = prefs.dockY();
        tucked = prefs.tucked();
        root = a.findViewById(R.id.root);
        connect = a.findViewById(R.id.connectScroll);
        content = a.findViewById(R.id.connectContent);
        card = a.findViewById(R.id.connectCard);
        top = a.findViewById(R.id.remoteTop);
        bottom = a.findViewById(R.id.bottomScroll);
        actions = a.findViewById(R.id.remoteBottom);
        tools = a.findViewById(R.id.floatingTools);
        menu = a.findViewById(R.id.menuFab);
        cycle = a.findViewById(R.id.switchScreenBtn);
        ((android.view.ViewGroup)tools).setMotionEventSplittingEnabled(false);
        dragTarget(menu);
        dragTarget(cycle);
        bottom.setOnScrollChangeListener((v,x,y,ox,oy) -> {
            for (int id : new int[]{R.id.btnLeft,R.id.btnRight,R.id.btnFile}) a.findViewById(id).invalidate();
        });
        stats = a.findViewById(R.id.statsText);
        hint = a.findViewById(R.id.stageHint);
        hero = a.findViewById(R.id.heroTitle);
        subtitle = a.findViewById(R.id.heroSubtitle);
        if (Build.VERSION.SDK_INT >= 28) {
            WindowManager.LayoutParams attrs = a.getWindow().getAttributes();
            attrs.layoutInDisplayCutoutMode = Build.VERSION.SDK_INT >= 30
                    ? WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
                    : WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            a.getWindow().setAttributes(attrs);
        }
        root.setOnApplyWindowInsetsListener((v, in) -> { readInsets(in); schedule(); return in; });
        for (View v : new View[]{root, tools, top, actions, bottom, connect}) {
            v.addOnLayoutChangeListener((view,x,y,x2,y2,ox,oy,ox2,oy2) -> schedule());
        }
        root.requestApplyInsets();
        schedule();
    }

    private void readInsets(WindowInsets in) {
        l = r = b = t = 0;
        if (Build.VERSION.SDK_INT >= 28 && in.getDisplayCutout() != null) {
            android.view.DisplayCutout cut = in.getDisplayCutout();
            l = cut.getSafeInsetLeft(); t = cut.getSafeInsetTop();
            r = cut.getSafeInsetRight(); b = cut.getSafeInsetBottom();
        }
        if (Build.VERSION.SDK_INT >= 29) {
            android.graphics.Insets g = in.getSystemGestureInsets();
            l = Math.max(l, g.left); r = Math.max(r, g.right);
            b = Math.max(b, g.bottom); t = Math.max(t, g.top);
        }
        if (Build.VERSION.SDK_INT >= 30) {
            android.graphics.Insets bars = in.getInsets(WindowInsets.Type.systemBars());
            l = Math.max(l, bars.left); t = Math.max(t, bars.top);
            r = Math.max(r, bars.right); b = Math.max(b, bars.bottom);
        }
        // Account for decor fitting on older systems; never use keyboard height as bottom padding.
        pageL = Math.max(l, in.getStableInsetLeft()); pageT = Math.max(t, in.getStableInsetTop());
        pageR = Math.max(r, in.getStableInsetRight()); pageB = Math.max(b, in.getStableInsetBottom());
    }

    void update(boolean onLeft, boolean open) {
        left = onLeft; expanded = open;
        wake();
        schedule();
    }
    void schedule() {
        if (posted) return;
        posted = true;
        root.post(() -> { posted = false; reflow(); });
    }
    private static void place(View v, int gravity, int l, int t, int r, int b) {
        FrameLayout.LayoutParams p = (FrameLayout.LayoutParams)v.getLayoutParams();
        if (p.gravity == gravity && p.leftMargin == l && p.topMargin == t && p.rightMargin == r && p.bottomMargin == b) return;
        p.gravity = gravity;
        p.setMargins(l,t,r,b);
        v.setLayoutParams(p);
    }
    private void reflow() {
        int width = root.getWidth(), height = root.getHeight();
        if (width <= 0 || height <= 0) return;
        int[] pos = new int[2];
        root.getLocationInWindow(pos);
        int pl = Math.max(0, pageL-pos[0]), pt = Math.max(0, pageT-pos[1]);
        int pr = Math.max(0, pageR - Math.max(0, root.getRootView().getWidth()-pos[0]-width));
        int pb = Math.max(0, pageB - Math.max(0, root.getRootView().getHeight()-pos[1]-height));
        connect.setPadding(pl,pt,pr,pb);
        int usable = Math.max(1,width-pl-pr);
        FrameLayout.LayoutParams cp = (FrameLayout.LayoutParams)content.getLayoutParams();
        int cap = Math.min(usable, dp(640));
        if (cp.width != cap || cp.gravity != Gravity.CENTER_HORIZONTAL) {
            cp.width = cap; cp.gravity = Gravity.CENTER_HORIZONTAL; content.setLayoutParams(cp);
        }
        boolean wide = usable >= dp(600), tiny = usable < dp(370), shortView = height < dp(480);
        int outer = dp(tiny ? 12 : wide ? 30 : 18), inner = dp(tiny ? 14 : wide ? 26 : 18);
        content.setPadding(outer, dp(shortView ? 8 : wide ? 24 : 14), outer, dp(24));
        card.setPadding(inner,inner,inner,inner);
        hero.setTextSize(shortView ? 24 : wide ? 34 : tiny ? 24 : 28);
        subtitle.setTextSize(wide ? 15 : 13);
        View logo = activity.findViewById(R.id.heroLogo);
        int logoSize = dp(shortView ? 44 : wide ? 76 : 60);
        if (logo.getLayoutParams().width != logoSize) {
            logo.getLayoutParams().width = logo.getLayoutParams().height = logoSize;
            logo.requestLayout();
        }
        int space = Math.max(1, width-l-r);
        boolean tablet = Math.min(space,height-t-b) >= dp(570);
        UiBundle ui = UiBundle.current;
        int gap = dp(ui.gapDp + (tablet ? 6 : 0)), size = dp(tablet ? ui.tabletDp : ui.phoneDp);
        int menuWidth = tucked ? dp(28) : size;
        if (menu.getLayoutParams().height != size || menu.getLayoutParams().width != menuWidth) {
            menu.getLayoutParams().height = size; menu.getLayoutParams().width = menuWidth;
            menu.setPadding(0,0,0,0); menu.setMinWidth(menuWidth); menu.setMinHeight(size); menu.requestLayout();
        }
        int pad = dp(tablet ? 18 : 12);
        for (int id : new int[]{R.id.backBtn,R.id.settingsBtn,R.id.btnLeft,R.id.btnRight,R.id.btnFile,R.id.switchScreenBtn}) {
            TextView v = activity.findViewById(id);
            if (v.getMinHeight() != size) v.setMinHeight(size);
            if (id != R.id.switchScreenBtn && v.getMinWidth() != size) v.setMinWidth(size);
            if (v.getGravity() != Gravity.CENTER) v.setGravity(Gravity.CENTER);
            v.setPadding(pad,dp(6),pad,dp(6));
        }
        int limit = Math.max(dp(86),space-size-2*gap-dp(8));
        if (cycle.getMaxWidth() != limit) cycle.setMaxWidth(limit);
        int start = left ? Gravity.LEFT : Gravity.RIGHT;
        int opposite = left ? Gravity.RIGHT : Gravity.LEFT;
        minX = l; maxX = width-r;
        int toolH = Math.max(size,tools.getHeight());
        int minDock = t+gap+(expanded ? Math.max(size,top.getHeight())+dp(8) : 0);
        int maxDock = height-b-gap-toolH;
        boolean narrow = Viewport.stackTools(space,tools.getWidth(),actions.getWidth(),3*gap);
        boolean tight = expanded && narrow && maxDock-minDock < Math.max(size,bottom.getHeight())+dp(8);
        if (expanded && narrow && !tight) maxDock -= Math.max(size,bottom.getHeight())+dp(8);
        low = Math.max(t,Math.min(minDock,maxDock)); high = Math.max(low,maxDock);
        if (!pressed) {
            tools.setTranslationX(0); tools.setTranslationY(0);
            int inset = tucked ? 0 : gap;
            int targetY = low + Math.round((high-low)*fraction);
            place(tools,Gravity.TOP|start,l+inset,targetY,r+inset,0);
        }
        place(top, Gravity.TOP, l+gap,t+gap,r+gap,0);
        top.setPadding(0,0,0,0);
        actions.setPadding(0,0,0,0);
        int rowBottom = b+gap;
        if (tight) rowBottom += toolH+dp(8);
        place(bottom,Gravity.BOTTOM|opposite,l+gap,0,r+gap,rowBottom);
        place(stats,Gravity.TOP|Gravity.RIGHT,l+gap,t+gap+(expanded ? top.getHeight()+dp(6) : 0),r+gap,0);
        int reserved = Math.max(b+gap+tools.getHeight(),expanded ? rowBottom+bottom.getHeight() : 0);
        place(hint,Gravity.BOTTOM|Gravity.CENTER_HORIZONTAL,l+gap,0,r+gap,reserved+dp(8));
    }
}
