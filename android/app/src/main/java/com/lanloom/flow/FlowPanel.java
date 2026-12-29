package com.lanloom.flow;

import android.app.Activity;
import android.app.Dialog;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.*;
import android.graphics.drawable.*;
import android.view.*;
import android.widget.*;

/** Modal shell shared by pairing and preferences. Only the content area scrolls. */
final class FlowPanel extends Dialog {
    final Activity owner;
    final LinearLayout head,body,foot;
    final ScrollView scroll;
    final boolean night;
    private final UiBundle ui=UiBundle.current;
    final int ink,sub,accent,surface,line,tile,highlight,red;
    private final int maxWidth;
    private final LinearLayout panel;
    private final View anchor;
    private final View.OnLayoutChangeListener resize=(v,l,t,r,b,ol,ot,or,ob)->{
        if(r-l!=or-ol||b-t!=ob-ot)fit();
    };
    int dp(int n){return Ui.dp(owner,n);}
    FlowPanel(Activity a,boolean dark,int width,String title,boolean network){
        super(a,dark?android.R.style.Theme_Material_Dialog_NoActionBar:android.R.style.Theme_Material_Light_Dialog_NoActionBar);
        owner=a;night=dark;maxWidth=width==840?ui.settingsWidth:width==468?ui.meshWidth:width;anchor=a.getWindow().getDecorView();
        ink=dark?0xFFF1F4FD:0xFF16223A;sub=dark?0xFFACB9CF:0xFF526179;
        accent=dark?ui.panelDark:ui.panelLight;surface=dark?0xFF191F2D:0xFFFBFCFF;
        line=dark?0xFF343F54:0xFFDCE3F0;tile=dark?0xFF242D40:0xFFF0F3FA;
        highlight=dark?0xFF334672:0xFFDFE8FF;red=dark?0xFFFFA3A5:0xFFB32638;
        requestWindowFeature(Window.FEATURE_NO_TITLE);setTitle(title);
        Window w=getWindow();w.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
        w.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);w.setDimAmount(dark?.46f:.34f);
        w.setGravity(Gravity.CENTER);w.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        panel=new LinearLayout(a){
            @Override protected void onMeasure(int x,int y){
                int h=anchor.getHeight();if(h<1)h=getResources().getDisplayMetrics().heightPixels;
                int available=Math.max(1,h-Ui.dp(a,h<Ui.dp(a,440)?16:56));
                if(MeasureSpec.getMode(y)!=MeasureSpec.UNSPECIFIED)available=Math.min(available,MeasureSpec.getSize(y));
                super.onMeasure(x,MeasureSpec.makeMeasureSpec(available,MeasureSpec.AT_MOST));
            }
        };
        panel.setOrientation(LinearLayout.VERTICAL);panel.setBackground(Ui.roundStroke(a,surface,ui.panelRadius,line,1));panel.setClipToOutline(true);
        panel.setBaselineAligned(false);
        head=row();body=column();foot=row();int pad=dp(ui.panelPadding);
        head.setBaselineAligned(false);foot.setBaselineAligned(false);
        head.setPadding(pad,dp(13),dp(14),dp(11));body.setPadding(pad,dp(4),pad,dp(16));foot.setPadding(pad,dp(12),pad,dp(14));
        panel.addView(head,full());
        Mark mark=new Mark(a,network?4:5,accent);head.addView(mark,new LinearLayout.LayoutParams(dp(28),dp(28)));
        TextView name=text(title,21,ink,true);name.setPadding(dp(10),dp(6),dp(6),dp(6));head.addView(name,flex());
        if(android.os.Build.VERSION.SDK_INT>=28)name.setAccessibilityHeading(true);
        scroll=new ScrollView(a);scroll.setOverScrollMode(View.OVER_SCROLL_IF_CONTENT_SCROLLS);scroll.setClipToPadding(false);
        scroll.addView(body,new FrameLayout.LayoutParams(-1,-2));
        panel.addView(scroll,new LinearLayout.LayoutParams(-1,-2,1));
        View rule=new View(a);rule.setBackgroundColor(line);panel.addView(rule,new LinearLayout.LayoutParams(-1,1));
        panel.addView(foot,full());setContentView(panel);setCanceledOnTouchOutside(true);
    }
    private int widthPx(){int w=anchor.getWidth();if(w<=0)w=owner.getResources().getDisplayMetrics().widthPixels;
        return Math.max(1,Math.min(dp(maxWidth),w-dp(w<dp(440)?24:56)));}
    private void fit(){getWindow().setLayout(widthPx(),WindowManager.LayoutParams.WRAP_CONTENT);panel.requestLayout();}
    @Override protected void onStart(){super.onStart();anchor.addOnLayoutChangeListener(resize);fit();}
    @Override protected void onStop(){anchor.removeOnLayoutChangeListener(resize);super.onStop();}
    LinearLayout row(){LinearLayout v=new LinearLayout(owner);v.setGravity(Gravity.CENTER_VERTICAL);v.setOrientation(LinearLayout.HORIZONTAL);return v;}
    LinearLayout column(){LinearLayout v=new LinearLayout(owner);v.setOrientation(LinearLayout.VERTICAL);return v;}
    LinearLayout.LayoutParams full(){return new LinearLayout.LayoutParams(-1,-2);}
    LinearLayout.LayoutParams flex(){return new LinearLayout.LayoutParams(0,-2,1);}
    void add(LinearLayout v,View child,int gap){LinearLayout.LayoutParams lp=full();lp.topMargin=dp(gap);v.addView(child,lp);}
    void beside(LinearLayout v,View child,int gap){LinearLayout.LayoutParams lp=flex();lp.leftMargin=dp(gap);v.addView(child,lp);}
    TextView text(String s,int size,int color,boolean medium){
        TextView v=new TextView(owner);v.setText(s);v.setTextColor(color);v.setTextSize(size+ui.panelText-15);v.setIncludeFontPadding(false);
        v.setLineSpacing(dp(2),1f);v.setGravity(Gravity.START|Gravity.CENTER_VERTICAL);
        if(medium)v.setTypeface(Typeface.create("sans-serif-medium",Typeface.NORMAL));return v;
    }
    Drawable feedback(int fill,int edge,int radius,boolean main){
        StateListDrawable states=new StateListDrawable();
        states.addState(new int[]{android.R.attr.state_focused},Ui.roundStroke(owner,fill,radius,accent,2));
        states.addState(new int[]{android.R.attr.state_hovered},Ui.roundStroke(owner,fill,radius,accent,1));
        states.addState(new int[]{},main?Ui.gradient(owner,0xFF8DA8FF,0xFF65DDC9,radius):Ui.roundStroke(owner,fill,radius,edge,1));
        return new RippleDrawable(ColorStateList.valueOf(night?0x26FFFFFF:0x1A25469A),states,Ui.round(owner,0xFFFFFFFF,radius));
    }
    void press(View v){
        v.setFocusable(true);v.setClickable(true);v.setMinimumHeight(Math.max(v.getMinimumHeight(),dp(48)));
        if(v instanceof TextView)((TextView)v).setMinHeight(Math.max(((TextView)v).getMinHeight(),dp(48)));
        android.animation.StateListAnimator anim=new android.animation.StateListAnimator();
        for(boolean down:new boolean[]{true,false}){
            float val=down?.975f:1f;
            android.animation.ObjectAnimator a=android.animation.ObjectAnimator.ofPropertyValuesHolder(v,
                android.animation.PropertyValuesHolder.ofFloat(View.SCALE_X,val),android.animation.PropertyValuesHolder.ofFloat(View.SCALE_Y,val));
            a.setDuration(down?80:145);anim.addState(down?new int[]{android.R.attr.state_pressed}:new int[]{},a);
        }
        v.setStateListAnimator(anim);
    }
    TextView button(String name,boolean main,Runnable action){
        TextView v=text(name,15,main?0xFF0E2039:ink,true);v.setGravity(Gravity.CENTER);v.setPadding(dp(10),dp(9),dp(10),dp(9));
        v.setBackground(feedback(main?0xFF91BBFC:tile,main?0xFF91BBFC:line,14,main));press(v);
        v.setOnClickListener(view->action.run());v.setAccessibilityDelegate(new View.AccessibilityDelegate(){
            @Override public void onInitializeAccessibilityNodeInfo(View host,android.view.accessibility.AccessibilityNodeInfo info){
                super.onInitializeAccessibilityNodeInfo(host,info);info.setClassName(Button.class.getName());
            }});return v;
    }
    void actions(String cancel,String yes,Runnable callback){
        beside(foot,button(cancel,false,this::dismiss),0);
        beside(foot,button(yes,true,()->{if(!isShowing())return;dismiss();callback.run();}),12);
    }
    void detail(String label,String note,int symbol){
        LinearLayout r=row(),copy=column();r.setGravity(Gravity.TOP);
        r.addView(new Mark(owner,symbol,accent),new LinearLayout.LayoutParams(dp(26),dp(26)));
        add(copy,text(label,16,ink,true),0);add(copy,text(note,14,sub,false),4);beside(r,copy,12);add(body,r,16);
    }
    void columns(LinearLayout left,LinearLayout right){
        LinearLayout pair=new LinearLayout(owner){
            boolean init,wide;
            @Override protected void onMeasure(int x,int y){
                boolean now=MeasureSpec.getSize(x)>=dp(ui.panelColumns)*Math.max(1f,getResources().getConfiguration().fontScale);
                if(!init||wide!=now){init=true;wide=now;setOrientation(wide?HORIZONTAL:VERTICAL);
                    for(int i=0;i<2;i++){
                        LinearLayout.LayoutParams lp=(LinearLayout.LayoutParams)getChildAt(i).getLayoutParams();
                        lp.width=wide?0:-1;lp.weight=wide?1:0;lp.leftMargin=wide&&i==1?dp(ui.panelGap):0;lp.topMargin=!wide&&i==1?dp(18):0;
                    }
                }
                super.onMeasure(x,y);
            }
        };
        pair.setBaselineAligned(false);pair.addView(left,full());pair.addView(right,full());add(body,pair,0);
    }
    TextView heading(LinearLayout v,String title,int top){
        TextView label=text(title,16,ink,true);add(v,label,top);return label;
    }
    SeekBar slider(int min,int max,int value,String name){
        SeekBar s=new SeekBar(owner);s.setMax(max-min);s.setProgress(Math.max(0,Math.min(max-min,value-min)));
        s.setContentDescription(name);s.setMinimumHeight(dp(48));s.setProgressTintList(ColorStateList.valueOf(accent));
        s.setThumbTintList(ColorStateList.valueOf(accent));s.setProgressBackgroundTintList(ColorStateList.valueOf(line));return s;
    }
    android.widget.Switch toggle(String name,boolean initial){
        android.widget.Switch v=new android.widget.Switch(owner);v.setText(name);v.setTextSize(ui.panelText);v.setTextColor(ink);
        v.setChecked(initial);v.setSwitchPadding(dp(12));v.setSwitchMinWidth(dp(46));v.setMinHeight(dp(48));v.setGravity(Gravity.CENTER_VERTICAL);
        int[][] states={{android.R.attr.state_checked},{}};
        v.setThumbTintList(new ColorStateList(states,new int[]{night?0xFF7EE4D4:0xFF137565,night?0xFFB5BFD3:0xFF7C889E}));
        v.setTrackTintList(new ColorStateList(states,new int[]{night?0xFF315C60:0xFFB4DED5,night?0xFF424E64:0xFFDBE2EE}));return v;
    }
    RadioGroup segments(String[] labels,int[] values,int selected){
        RadioGroup g=new RadioGroup(owner);g.setOrientation(LinearLayout.HORIZONTAL);g.setBaselineAligned(false);
        g.setBackground(Ui.round(owner,night?0xFF101624:0xFFE9EEF7,14));g.setPadding(dp(3),dp(3),dp(3),dp(3));
        for(int i=0;i<values.length;i++){
            RadioButton b=new RadioButton(owner);b.setId(View.generateViewId());b.setButtonDrawable((Drawable)null);b.setTag(values[i]);
            b.setText(labels[i]);b.setTextSize(ui.panelText-1);b.setTypeface(Typeface.create("sans-serif-medium",Typeface.NORMAL));b.setGravity(Gravity.CENTER);
            b.setMinWidth(0);b.setPadding(dp(2),dp(6),dp(2),dp(6));b.setMinHeight(dp(48));b.setIncludeFontPadding(false);
            b.setTextColor(new ColorStateList(new int[][]{{android.R.attr.state_checked},{}},new int[]{night?0xFFF5F8FF:0xFF284598,sub}));
            StateListDrawable states=new StateListDrawable();states.addState(new int[]{android.R.attr.state_checked},feedback(night?0xFF364972:surface,night?0xFF728CCC:0xFFAABDEC,11,false));
            states.addState(new int[]{},feedback(0,0,11,false));b.setBackground(states);press(b);
            g.addView(b,new RadioGroup.LayoutParams(0,-1,1));if(values[i]==selected)g.check(b.getId());
        }
        return g;
    }
    /** A two-by-two, mutually exclusive group with a scale preview per layout. */
    final class LayoutChooser {
        int value;
        final RadioButton[] cells=new RadioButton[4];
        final TextView hint;
        final String[] hints;
        LayoutChooser(LinearLayout parent,String[] labels,String[] help,int current){
            hints=help;hint=text("",14,sub,false);
            for(int row=0;row<2;row++){
                LinearLayout lineView=row();lineView.setBaselineAligned(false);add(parent,lineView,8);
                for(int j=0;j<2;j++){
                    final int index=row*2+j;RadioButton cell=new RadioButton(owner);cells[index]=cell;
                    cell.setButtonDrawable((Drawable)null);cell.setMinWidth(0);cell.setTextSize(ui.panelText-1);cell.setText(labels[index]);
                    cell.setPadding(dp(8),dp(9),dp(7),dp(9));cell.setGravity(Gravity.CENTER_VERTICAL|Gravity.START);
                    cell.setCompoundDrawablePadding(dp(7));cell.setMinimumHeight(dp(52));
                    Bitmap bm=Bitmap.createBitmap(dp(26),dp(26),Bitmap.Config.ARGB_8888);
                    Mark mark=new Mark(owner,index,accent);mark.layout(0,0,dp(26),dp(26));mark.draw(new Canvas(bm));
                    cell.setCompoundDrawablesRelativeWithIntrinsicBounds(new BitmapDrawable(owner.getResources(),bm),null,null,null);
                    press(cell);cell.setOnClickListener(v->choose(index));
                    LinearLayout.LayoutParams lp=flex();lp.height=-1;if(j>0)lp.leftMargin=dp(8);lineView.addView(cell,lp);
                }
            }
            add(parent,hint,9);choose(current);
        }
        void choose(int at){value=at;for(int i=0;i<cells.length;i++){
            boolean on=i==at;RadioButton cell=cells[i];cell.setChecked(on);cell.setTextColor(on?accent:ink);
            cell.setBackground(feedback(on?highlight:tile,on?accent:line,13,false));
        }hint.setText(hints[at]);}
    }
    static final class Mark extends View {
        private final Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);private final int kind;
        Mark(Context c,int type,int color){super(c);kind=type;p.setColor(color);p.setStyle(Paint.Style.STROKE);p.setStrokeCap(Paint.Cap.ROUND);p.setStrokeWidth(1.7f);setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);}
        @Override protected void onDraw(Canvas c){
            float s=Math.min(getWidth(),getHeight())/28f;c.save();c.translate((getWidth()-28*s)/2,(getHeight()-28*s)/2);c.scale(s,s);
            switch(kind){
                case 4:c.drawLine(12,7,6,18,p);c.drawLine(16,7,22,18,p);c.drawLine(9,21,19,21,p);c.drawCircle(14,5,3,p);c.drawCircle(5,21,3,p);c.drawCircle(23,21,3,p);break;
                case 5:for(int i=0;i<3;i++){int x=i==1?19:9,y=6+8*i;c.drawLine(3,y,x-3,y,p);c.drawLine(x+3,y,25,y,p);c.drawCircle(x,y,2.8f,p);}break;
                case 6:c.drawRoundRect(3,4,25,23,4,4,p);c.drawLine(3,10,25,10,p);c.drawPoint(8,7,p);c.drawPoint(11,7,p);break;
                case 7:Path path=new Path();path.moveTo(14,2);path.lineTo(24,6);path.quadTo(24,21,14,26);path.quadTo(4,21,4,6);path.close();c.drawPath(path,p);c.drawLine(9,13,13,17,p);c.drawLine(13,17,19,10,p);break;
                default:c.drawRoundRect(2,5,26,23,3,3,p);p.setStyle(Paint.Style.FILL);p.setAlpha(85);
                    if(kind==0)c.drawRoundRect(5,8,23,20,1,1,p);else if(kind==1)c.drawRect(8,7,20,21,p);else if(kind==2)c.drawRect(4,7,24,21,p);else c.drawRect(7,2,21,26,p);
                    p.setStyle(Paint.Style.STROKE);p.setAlpha(255);break;
            }c.restore();
        }
    }
}
