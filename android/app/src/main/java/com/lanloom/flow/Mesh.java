package com.lanloom.flow;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

/** Application-scoped tsnet, never registers a system VPN. */
final class Mesh {
    static native byte[] invoke(byte[] input); // Called only in the private :mesh service.
    private static volatile MeshBridge bridge;
    static volatile Runnable onLoss;
    static volatile boolean interrupted;
    static void lost(MeshBridge which){
        worker.execute(()->{synchronized(Mesh.class){
            if(bridge!=which)return;
            reset(true);Runnable notify=onLoss;if(notify!=null)notify.run();
        }});
    }
    private static void notifyLoss(JSONObject request){
        String op=request.optString("Op");Runnable notify=onLoss;
        if(notify!=null&&("udp".equals(op)||"unmap".equals(op)||"bind".equals(op)))notify.run();
    }
    private static void reset(boolean failed){
        MeshBridge old=bridge;bridge=null;route=null;state=new JSONObject();enabled=false;interrupted=failed;
        if(old!=null)old.close();
    }
    static final ExecutorService worker=Executors.newSingleThreadExecutor();
    static volatile boolean enabled;
    static volatile JSONObject state=new JSONObject();
    private static volatile Route route;
    private static final class Route {
        final String host,id,key;final int port;
        Route(String ip,String id,JSONObject r)throws Exception{this.host=ip;this.id=id;key=r.getString("key");port=r.getInt("port");
            if(port<1024||port>65535||!key.matches("[a-f0-9]{64}"))throw new IOException("Invalid bridge");}
    }
    private static synchronized JSONObject call(JSONObject request)throws IOException {
        MeshBridge b=bridge;if(b==null)throw new IOException("M01-off");
        byte[] reply;
        try{reply=b.exchange(request.toString().getBytes(StandardCharsets.UTF_8));}
        catch(IOException e){reset(true);notifyLoss(request);throw e;}
        try{
            JSONObject out=new JSONObject(new String(reply,StandardCharsets.UTF_8));
            if(out.has("error")){
                String code=out.optString("error");
                if("panic".equals(code)){
                    reset(true);
                    String fn=out.optString("origin","").replaceAll("[^A-Za-z0-9_./()*-]","");
                    throw new IOException("M06-"+fn.substring(0,Math.min(100,fn.length())));
                }
                throw new IOException("M07-"+(code.matches("[a-z_]{1,24}")?code:"engine"));
            }
            return out;
        }catch(JSONException e){throw new IOException("M05-invalid",e);}
    }
    static synchronized JSONObject refresh(Context ctx,boolean start)throws Exception {
        JSONObject q=new JSONObject().put("Op",start?"start":"status");
        if(start){
            File dir=ctx.getNoBackupFilesDir();if(dir==null)throw new IOException("M07-storage");
            q.put("Dir",new File(dir,"mesh-v1").getAbsolutePath());
        }
        JSONArray list=new JSONArray();
        // Prefer the framework's active network; a restricted/transient secondary
        // interface must never abort the whole startup on vendor Android builds.
        ConnectivityManager cm=(ConnectivityManager)ctx.getSystemService(Context.CONNECTIVITY_SERVICE);
        android.net.Network active=cm==null?null:cm.getActiveNetwork();
        LinkProperties link=active==null?null:cm.getLinkProperties(active);
        String main=link==null?null:link.getInterfaceName();
        if(main!=null)q.put("Default",main);
        boolean found=false;
        try{
            Enumeration<NetworkInterface> all=NetworkInterface.getNetworkInterfaces();
            while(all!=null&&all.hasMoreElements()){
                NetworkInterface ni=all.nextElement();
                try{
                    if(ni==null||ni.getName()==null||ni.getIndex()<=0||!ni.isUp())continue;
                    JSONArray ips=new JSONArray();for(InterfaceAddress a:ni.getInterfaceAddresses()){
                        if(a==null||a.getAddress()==null||a.getNetworkPrefixLength()<0)continue;
                        String ip=a.getAddress().getHostAddress().split("%",2)[0];ips.put(ip+"/"+a.getNetworkPrefixLength());}
                    if(ips.length()==0)continue;
                    int mtu=1500;try{int value=ni.getMTU();if(value>0)mtu=value;}catch(SocketException|RuntimeException ignored){}
                    list.put(new JSONObject().put("Name",ni.getName()).put("Index",ni.getIndex()).put("MTU",mtu).put("Addresses",ips));
                    if(ni.getName().equals(main))found=true;
                }catch(SocketException|RuntimeException ignored){}
            }
        }catch(SocketException|RuntimeException ignored){}
        if(!found&&main!=null){
            JSONArray ips=new JSONArray();for(android.net.LinkAddress a:link.getLinkAddresses()){
                if(a!=null&&a.getAddress()!=null)ips.put(a.getAddress().getHostAddress().split("%",2)[0]+"/"+a.getPrefixLength());}
            if(ips.length()>0)list.put(new JSONObject().put("Name",main).put("Index",65535).put("MTU",1500).put("Addresses",ips));
        }
        if(start&&(active==null||list.length()==0))throw new IOException("M09-network");
        q.put("Interfaces",list);
        if(start&&bridge==null)bridge=new MeshBridge(ctx);
        JSONObject response;
        try{response=call(q);}catch(IOException e){if(start)reset(true);throw e;}
        state=response;enabled=true;interrupted=false;
        Route r=route;JSONObject peers=response.optJSONObject("Peer");JSONObject p=r==null||peers==null?null:peers.optJSONObject(r.host);
        if(r!=null&&(p==null||!r.id.equals(p.optString("ID"))))route=null;
        return response;
    }
    static synchronized void select(String ip,String id)throws Exception {
        if(!enabled||!LanClient.tailAddress(ip)||id.isEmpty())throw new IOException("Mesh offline");
        route=null;JSONObject r=call(new JSONObject().put("Op","bind").put("Peer",ip).put("ID",id).put("Port",8765));
        route=new Route(ip,id,r);
    }
    static synchronized void stop(boolean logout)throws Exception{
        route=null;call(new JSONObject().put("Op",logout?"logout":"stop"));reset(false);
    }
    static String diagnostic(Throwable e){
        String s=e.getMessage();
        if(e instanceof IOException&&s!=null&&s.matches("M0[1-9]-[A-Za-z0-9_./()*-]{1,110}"))return s;
        return "M09-"+e.getClass().getSimpleName();
    }
    static boolean routes(String ip){Route r=route;return enabled&&r!=null&&r.host.equals(ip);}
    private static Route target(String ip,int port)throws IOException{
        if(!enabled||!LanClient.tailAddress(ip))return null;
        Route r=route;if(r==null||!r.host.equals(ip)||port!=8765)throw new IOException("Select the paired PC in Lanloom");return r;
    }
    static String connect(Socket s,String ip,int port)throws IOException{
        Route r=target(ip,port);if(r==null)return null;
        s.connect(new InetSocketAddress("127.0.0.1",r.port),3000);
        return "X-Lanloom-Local: "+r.key+"\r\n";
    }
    static HttpURLConnection open(URL url)throws IOException {
        Route r=target(url.getHost(),url.getPort());
        if(r==null){LanClient.requirePrivateRoute(url.getHost());return (HttpURLConnection)url.openConnection(Proxy.NO_PROXY);}
        URL dest=new URL("http","127.0.0.1",r.port,url.getFile());
        HttpURLConnection c=(HttpURLConnection)dest.openConnection(Proxy.NO_PROXY);
        c.setInstanceFollowRedirects(false);c.setRequestProperty("X-Lanloom-Local",r.key);return c;
    }
    static boolean datagram(DatagramSocket s,InetAddress ip,int port)throws IOException {
        Route r=target(ip.getHostAddress(),8765);if(r==null)return false;
        try{
            int destination=call(new JSONObject().put("Op","udp").put("Peer",r.host).put("Local",s.getLocalPort()).put("Port",port)).getInt("port");
            s.connect(InetAddress.getByName("127.0.0.1"),destination);return true;
        }catch(JSONException ex){throw new IOException(ex);}
    }
    static void release(int local){if(local>0)worker.execute(()->{try{call(new JSONObject().put("Op","unmap").put("Local",local));}catch(Exception ignored){}});}
    private Mesh(){}
}
