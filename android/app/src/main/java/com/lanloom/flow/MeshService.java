package com.lanloom.flow;

import android.app.Service;
import android.content.Intent;
import android.os.*;
import java.nio.charset.StandardCharsets;

/** Private :mesh process. Only control messages cross Binder; media never does. */
public final class MeshService extends Service {
    static final int REQUEST=1, STAGE=2, RESULT=3, ERROR=4;
    private HandlerThread thread;
    private Messenger endpoint;
    private volatile boolean loaded;
    private Handler work;
    private static void reply(Message req,int kind,int stage,byte[] bytes) throws RemoteException {
        Message m=Message.obtain(null,kind,req.arg1,stage);
        Bundle b=new Bundle();b.putInt("pid",android.os.Process.myPid());
        if(bytes!=null)b.putByteArray("data",bytes);m.setData(b);
        req.replyTo.send(m);
    }
    @Override public void onCreate(){
        super.onCreate();
        thread=new HandlerThread("mesh-control");thread.start();
        work=new Handler(thread.getLooper(),m->{
            if(m.what!=REQUEST||m.sendingUid!=android.os.Process.myUid()||m.replyTo==null)return true;
            int stage=1;
            try{
                byte[] body=m.getData().getByteArray("data");
                if(body==null||body.length==0||body.length>131072){reply(m,ERROR,1,null);return true;}
                if(!loaded){
                    reply(m,STAGE,stage=2,null);
                    System.loadLibrary("lanloom");
                    reply(m,STAGE,stage=3,null);
                    byte[] check=Mesh.invoke("{\"Op\":\"version\"}".getBytes(StandardCharsets.UTF_8));
                    if(check==null||new org.json.JSONObject(new String(check,StandardCharsets.UTF_8)).optInt("protocol")!=1){reply(m,ERROR,3,null);return true;}
                    loaded=true;
                }
                reply(m,STAGE,stage=4,null);
                byte[] out=Mesh.invoke(body);
                if(out==null||out.length>262144)reply(m,ERROR,5,null);
                else reply(m,RESULT,stage,out);
            }catch(RemoteException gone){ /* Host unbound. */ }
            catch(LinkageError|Exception|AssertionError ex){
                try{reply(m,ERROR,stage,null);}catch(RemoteException ignored){}
            }
            return true;
        });
        endpoint=new Messenger(work);
    }
    @Override public IBinder onBind(Intent i){return endpoint.getBinder();}
    @Override public void onDestroy(){
        work.post(()->{
            if(loaded)try{Mesh.invoke("{\"Op\":\"stop\"}".getBytes(StandardCharsets.UTF_8));}catch(LinkageError|RuntimeException ignored){}
        });
        thread.quitSafely();super.onDestroy();
    }
}
