package com.lanloom.flow;

import android.app.ActivityManager;
import android.app.ApplicationExitInfo;
import android.content.*;
import android.os.*;
import java.io.IOException;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/** Bounded cold start and single-flight RPC. Never hold a lock needed by UI callbacks. */
final class MeshBridge implements ServiceConnection {
    private static final AtomicInteger serial=new AtomicInteger();
    private final Context app;
    private final CountDownLatch bound=new CountDownLatch(1);
    private volatile Messenger remote;
    private volatile boolean closed;
    private volatile Pending pending;
    private volatile int pid;
    private final Messenger callback=new Messenger(new Handler(Looper.getMainLooper(),m->{
        Pending p=pending;
        if(closed||p==null||p.id!=m.arg1||m.sendingUid!=android.os.Process.myUid())return true;
        p.stage=m.arg2;
        pid=m.getData().getInt("pid",pid);
        if(m.what==MeshService.STAGE)return true;
        if(m.what==MeshService.RESULT)p.bytes=m.getData().getByteArray("data");
        p.done.countDown();return true;
    }));
    private static final class Pending {
        final int id=serial.incrementAndGet();
        final CountDownLatch done=new CountDownLatch(1);
        volatile int stage=1;
        volatile byte[] bytes;
    }
    MeshBridge(Context context)throws IOException {
        app=context.getApplicationContext();
        try{
            if(!app.bindService(new Intent(app,MeshService.class),this,Context.BIND_AUTO_CREATE))throw new IOException("M01-bind");
        }catch(RuntimeException e){throw new IOException("M01-bind",e);}
    }
    public void onServiceConnected(ComponentName name,IBinder binder){
        if(!closed)remote=new Messenger(binder);bound.countDown();
    }
    public void onServiceDisconnected(ComponentName name){lost();}
    public void onBindingDied(ComponentName name){lost();}
    public void onNullBinding(ComponentName name){lost();}
    private void lost(){
        if(closed)return;
        close();Mesh.lost(this);
    }
    void close(){
        synchronized(this){if(closed)return;closed=true;}
        remote=null;bound.countDown();Pending p=pending;if(p!=null)p.done.countDown();
        try{app.unbindService(this);}catch(RuntimeException ignored){}
    }
    byte[] exchange(byte[] body)throws IOException {
        if(Looper.myLooper()==Looper.getMainLooper())throw new IOException("M01-ui");
        Pending p=new Pending();pending=p;
        try{
            if(!bound.await(6,TimeUnit.SECONDS))throw new IOException("M01-timeout");
            Messenger dest=remote;if(closed||dest==null)throw new IOException("M01-unavailable");
            Message m=Message.obtain(null,MeshService.REQUEST,p.id,0);m.replyTo=callback;
            Bundle b=new Bundle();b.putByteArray("data",body);m.setData(b);dest.send(m);
            if(!p.done.await(16,TimeUnit.SECONDS))throw new IOException("M0"+p.stage+"-timeout");
            if(p.bytes==null||closed)throw new IOException("M0"+p.stage+(closed?"-exit":"-error")+exitInfo());
            return p.bytes;
        }catch(InterruptedException e){Thread.currentThread().interrupt();throw new IOException("M01-cancel",e);}
        catch(RemoteException|RuntimeException e){throw new IOException("M0"+p.stage+"-ipc",e);}
        finally{pending=null;}
    }
    private String exitInfo(){
        if(Build.VERSION.SDK_INT<30||pid<=0||!closed)return "";
        try{
            ActivityManager am=app.getSystemService(ActivityManager.class);
            for(ApplicationExitInfo info:am.getHistoricalProcessExitReasons(app.getPackageName(),pid,2)){
                if((app.getPackageName()+":mesh").equals(info.getProcessName()) && Math.abs(System.currentTimeMillis()-info.getTimestamp())<30000)
                    return "-R"+info.getReason()+"-S"+info.getStatus();
            }
        }catch(RuntimeException ignored){}
        return "";
    }
}
