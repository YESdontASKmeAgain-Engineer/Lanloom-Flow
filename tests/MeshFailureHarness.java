package com.lanloom.flow;

import java.io.IOException;
import java.lang.reflect.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

// Test-double substituted only on the host JVM test classpath. No native loader.
final class MeshBridge {
    boolean closed;
    String failure;
    String response="{\"ok\":true}";
    MeshBridge(android.content.Context c){}
    byte[] exchange(byte[] data)throws IOException {
        if(failure!=null)throw new IOException(failure);
        return response.getBytes(StandardCharsets.UTF_8);
    }
    void close(){closed=true;}
}
public class MeshFailureHarness {
    static void check(boolean condition){if(!condition)throw new AssertionError();}
    public static void main(String[] args)throws Exception {
        Field field=Mesh.class.getDeclaredField("bridge");field.setAccessible(true);
        Method call=Mesh.class.getDeclaredMethod("call",JSONObject.class);call.setAccessible(true);
        String ip="100.66.4.2";
        for(String mode:new String[]{"M02-exit-R5-S6","M03-timeout","M04-exit","M06"}){
            MeshBridge b=new MeshBridge(null);field.set(null,b);Mesh.enabled=true;
            b.response="{\"port\":23001,\"key\":\""+"a".repeat(64)+"\"}";
            Mesh.select(ip,"peer");check(Mesh.routes(ip));
            if(mode.equals("M06"))b.response="{\"error\":\"panic\",\"origin\":\"main.command\"}";else b.failure=mode;
            try{call.invoke(null,new JSONObject().put("Op","status"));throw new AssertionError();}
            catch(InvocationTargetException e){check(Mesh.diagnostic(e.getCause()).startsWith(mode));}
            check(Mesh.interrupted&&!Mesh.enabled&&!Mesh.routes(ip)&&field.get(null)==null&&b.closed);
            try(Socket s=new Socket()){check(Mesh.connect(s,"192.168.0.8",8765)==null);}
            LanClient.requirePrivateRoute("192.168.0.8");
            try{LanClient.requirePrivateRoute(ip);throw new AssertionError();}catch(IOException expected){}
            MeshBridge retry=new MeshBridge(null);field.set(null,retry);
            check(((JSONObject)call.invoke(null,new JSONObject().put("Op","start"))).getBoolean("ok"));
            Mesh.stop(false);check(retry.closed&&!Mesh.enabled&&!Mesh.interrupted);
        }
        check(!Mesh.diagnostic(new IOException("https://login.tailscale.com/a/private")).contains("private"));
        System.out.println("JVM simulated load failure, timeout, engine exit, panic: reset, retry and LAN isolation OK");
    }
}
