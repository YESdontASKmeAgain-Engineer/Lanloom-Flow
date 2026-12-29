package com.lanloom.flow;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONObject;

/** One bounded, paired, address-pinned measurement. No external speed-test service. */
final class LinkMeter implements Runnable {
    private static final int COUNT=40, LIMIT=16*1024*1024;
    private final LanClient client;
    private final int id, port;
    private final String token;
    private final AtomicBoolean cancelled=new AtomicBoolean();
    private volatile DatagramSocket udp;
    private volatile HttpURLConnection connection;
    private String ip;
    private final boolean extended,ladder;
    private final java.util.Set<HttpURLConnection> lanes=java.util.Collections.newSetFromMap(new java.util.concurrent.ConcurrentHashMap<HttpURLConnection,Boolean>());
    LinkMeter(LanClient client, JSONObject event) {
        this.client=client;
        extended=event.optBoolean("extended");ladder=event.optInt("ladder")==1;
        id=event.optInt("id"); port=event.optInt("port"); token=event.optString("token");
    }
    void cancel() {
        if(cancelled.getAndSet(true))return;
        DatagramSocket s=udp; if(s!=null)s.close();
        HttpURLConnection c=connection;
        new Thread(()->{if(c!=null)c.disconnect();for(HttpURLConnection lane:lanes)lane.disconnect();},"lanloom-test-close").start();
    }
    private void check() throws IOException {
        if(cancelled.get() || !ip.equals(client.connectedIp()))throw new IOException("Cancelled");
    }
    @Override public void run() {
        JSONObject report=new JSONObject();
        try {
            ip=client.connectedIp();
            InetAddress target=InetAddress.getByName(ip);
            if(!(target instanceof Inet4Address) || !(target.isLoopbackAddress() || target.isLinkLocalAddress()
                    || target.isSiteLocalAddress() || LanClient.tailAddress(ip)) || !token.matches("[0-9a-f]{32}"))
                throw new IOException("Not a private peer");
            if(!Mesh.routes(ip))LanClient.requirePrivateRoute(ip);
            if(port==client.getPort()) {
                try { probe(target,report,false); } catch(IOException unavailable) { /* no UDP result */ }
            }
            check();
            try { download(report); } catch(IOException unavailable) { /* preserve partial results */ }
            check();
            if(extended){
                parallel(report);check();
                if(port==client.getPort() && report.optInt("received")>0){
                    try { burst(target,report); }catch(IOException unavailable) { /* independent UDP test */ }
                }
                check();
            }
            try { upload(); } catch(IOException unavailable) { /* host measures received bytes */ }
        } catch(Exception ignored) { }
        finally { if(!cancelled.get())client.testEvent("result",id,report); }
    }
    private volatile boolean downloading;
    private void probe(InetAddress addr,JSONObject report,boolean loaded) throws Exception {
        byte[] buf=new byte[96], prefix=token.getBytes(StandardCharsets.US_ASCII);
        System.arraycopy(prefix,0,buf,0,prefix.length);
        long[] sent=new long[COUNT]; double[] times=new double[COUNT];
        Arrays.fill(times,-1);
        int mapped=0;
        try(DatagramSocket s=new DatagramSocket()) {
            udp=s;check();if(Mesh.datagram(s,addr,port))mapped=s.getLocalPort();else s.connect(addr,port);
            if(mapped==0 && LanClient.tailAddress(ip) && !LanClient.tailAddress(s.getLocalAddress().getHostAddress()))return;
            byte[] reply=new byte[97]; DatagramPacket packet=new DatagramPacket(reply,reply.length);
            long start=System.nanoTime(), end=start+3200000000L;
            int n=0,got=0,offset=loaded?COUNT:0;
            long interval=loaded?45000000L:50000000L;
            while(got<COUNT && System.nanoTime()<end) {
                check();long now=System.nanoTime();
                boolean sending=n<COUNT && (!loaded || downloading);
                if(!sending && got==n)break;
                if(sending && now>=start+n*interval) {
                    buf[32]=(byte)(offset+n);sent[n++]=now;s.send(new DatagramPacket(buf,buf.length));
                }
                long next=n==COUNT||!sending?end:start+n*interval;
                s.setSoTimeout((int)Math.max(1,Math.min(100,(next-System.nanoTime())/1000000L)));
                packet.setLength(reply.length);
                try {s.receive(packet);}catch(SocketTimeoutException ignored){continue;}
                int seq=(reply[32]&255)-offset;
                if(packet.getLength()!=96 || seq<0 || seq>=n || times[seq]>=0 || !Arrays.equals(prefix,Arrays.copyOf(reply,32)))continue;
                times[seq]=(System.nanoTime()-sent[seq])/1e6;got++;
            }
            if(loaded && got>=3) {
                double sum=0;for(double t:times)if(t>=0)sum+=t;
                report.put("loaded",sum/got);
            } else if(!loaded && n==COUNT) summarize(times,report);
        }finally{udp=null;Mesh.release(mapped);}
    }
    static void summarize(double[] times,JSONObject report) throws Exception {
        double total=0,variation=0,previous=-1; int received=0;
        for(double t:times)if(t>=0) {
            if(previous>=0)variation+=Math.abs(t-previous);
            total+=t;received++;previous=t;
        }
        report.put("received",received);
        if(received>0)report.put("rtt",total/received);
        if(received>1)report.put("jitter",variation/(received-1));
    }
    private HttpURLConnection open(String part) throws IOException {
        check();
        HttpURLConnection c=Mesh.open(new URL("http://"+ip+":"+client.getPort()+"/net/"+part));
        connection=c;c.setConnectTimeout(4000);c.setReadTimeout(8500);c.setUseCaches(false);
        c.setInstanceFollowRedirects(false);c.setRequestProperty("Accept-Encoding","identity");
        c.setRequestProperty("X-Lanloom-Test",token);c.setRequestProperty("Connection","close");
        return c;
    }
    private static String metric(JSONObject r,String key,String unit) {
        return r.isNull(key)?"—":String.format(java.util.Locale.US,"%.1f %s",r.optDouble(key),unit);
    }
    static String describe(JSONObject r, boolean en) {
        String route=r.optString("route");
        String label="lan".equals(route)?(en?"LAN":"局域网"):"direct".equals(route)?(en?"Direct":"直连"):
            "relay".equals(route)?(en?"Relay":"中继"):(en?"Unknown route":"路径未知");
        int got=r.optInt("received");
        String udp=got==0?(en?"No UDP replies. Loss unknown.":"UDP 无有效回包，不能判定丢包率。"):
            (en?"Round trip  ":"往返延迟  ")+metric(r,"rtt","ms")+"\n"+(en?"Jitter  ":"抖动  ")+metric(r,"jitter","ms")+"\n"+
            (en?"Round-trip loss  ":"往返丢包  ")+metric(r,"loss","%")+"  ("+got+"/"+r.optInt("total")+")";
        if(got>0)udp+="\n"+(en?"Under load  ":"传输中延迟  ")+metric(r,"loaded","ms");
        if(r.optBoolean("extended"))udp+="\n"+(en?"PC → mobile · 4 TCP streams  ":"电脑 → 本机 · 四路 TCP  ")+metric(r,"multi","Mbps")+"\nUDP  "+metric(r,"udpRate","Mbps")+(en?" / sent ":" / 实发 ")+metric(r,"offered","Mbps")+(r.isNull("burstLoss")?"":"\n"+(en?"Late or missing  ":"迟到或未收到  ")+metric(r,"burstLoss","%"));
        boolean useUdp="UDP".equals(r.optString("videoTransport"))&&!r.isNull("udpRate");
        String primary=useUdp?"udpRate":"down";
        if(useUdp)udp+="\n"+(en?"Single TCP  ":"单路 TCP  ")+metric(r,"down","Mbps");
        org.json.JSONArray stages=r.optJSONArray("trials");
        if(stages!=null&&stages.length()>0){
            udp+=en?"\nUDP tiers tried: ":"\n已测 UDP 档位：";
            for(int i=0;i<stages.length();i++)udp+=(i==0?"":" / ")+stages.optJSONObject(i).optInt("tier");
            udp+=" Mbps";
        }
        if(!r.isNull("target"))udp+="\n"+(en?"Video target  ":"编码目标  ")+metric(r,"target","Mbps");
        String advice=!route.equals(r.optString("initial"))?(en?"Route changed. Run again.":"测速期间路径变化，建议复测。"):
            !useUdp&&r.optDouble("loaded")-r.optDouble("rtt")>100?(en?"RTT rose by over 100 ms under load. Check upload queues.":"传输时延迟增加超过 100 ms，请检查上行拥堵。"):
            r.isNull(primary)?(en?"Video direction unavailable. Retry.":"视频方向未测得，请重试。"):
            (useUdp&&r.optDouble("burstLoss")>3)||r.optDouble("loss")>=5||r.optDouble("jitter")>30||r.optDouble("rtt")>150?(en?"Unstable link. Compare with another network.":"链路波动较大，建议更换网络对比。"):
            r.optDouble(primary)<20?(en?"Limited headroom. Try 1080p / 60 FPS.":"视频方向余量较小，建议先对照 1080P / 60 FPS。"):
            got==0?(en?"Partial result.":"仅测得部分指标。"):(en?"Try 2K / 60 FPS. Not a guaranteed frame rate.":"可试 2K / 60 FPS，实际帧率取决于网络波动。");
        return label+"  ·  "+r.optString("at")+"\n\n"+(en?"PC → mobile  ":"电脑 → 本机  ")+(useUdp?"UDP  ":"TCP  ")+metric(r,primary,"Mbps")+"\n"+
            (en?"Mobile → PC  ":"本机 → 电脑  ")+metric(r,"up","Mbps")+"\n\n"+udp+"\n\n"+advice;
    }
    private void parallel(JSONObject report) throws Exception {
        final long[] counts=new long[4],starts=new long[4],ends=new long[4];
        final long limit=System.nanoTime()+4600000000L;
        java.util.concurrent.CountDownLatch done=new java.util.concurrent.CountDownLatch(4);
        for(int i=0;i<4;i++){
            final int index=i;
            new Thread(()->{
                HttpURLConnection c=null;
                try {
                    c=open("down");lanes.add(c);check();c.setRequestProperty("X-Lanloom-Lane",String.valueOf(index));
                    c.setReadTimeout(2500);
                    if(c.getResponseCode()!=200)return;
                    byte[] buf=new byte[32768];
                    try(InputStream in=c.getInputStream()){
                        while(System.nanoTime()<limit){check();int n=in.read(buf);if(n<0)break;
                            long now=System.nanoTime();if(starts[index]==0)starts[index]=now;
                            else counts[index]+=n;ends[index]=now;
                        }
                    }
                }catch(Exception partial){counts[index]=0;}
                finally {if(c!=null){lanes.remove(c);c.disconnect();}done.countDown();}
            },"lanloom-lane-"+i).start();
        }
        if(!done.await(5500,java.util.concurrent.TimeUnit.MILLISECONDS)){
            for(HttpURLConnection c:lanes)c.disconnect();return;
        }
        long first=Long.MAX_VALUE,last=0,total=0;
        for(int i=0;i<4;i++){if(counts[i]==0)return;first=Math.min(first,starts[i]);last=Math.max(last,ends[i]);total+=counts[i];}
        if(last>first)report.put("multi",total*8000.0/(last-first));
    }
    private void burst(InetAddress addr,JSONObject report) throws Exception {
        if(!Mesh.routes(ip))LanClient.requirePrivateRoute(ip);
        int mapped=0;
        try(DatagramSocket s=new DatagramSocket()){
            udp=s;check();s.setReceiveBufferSize(1024*1024);
            if(Mesh.datagram(s,addr,port))mapped=s.getLocalPort();else s.connect(addr,port);
            if(mapped==0&&LanClient.tailAddress(ip)&&!LanClient.tailAddress(s.getLocalAddress().getHostAddress()))return;
            byte[] prefix=token.getBytes(StandardCharsets.US_ASCII),hello=Arrays.copyOf(prefix,48);
            s.setSoTimeout(900);s.send(new DatagramPacket(hello,48));
            byte[] bytes=new byte[1101];DatagramPacket p=new DatagramPacket(bytes,bytes.length);s.receive(p);
            if(p.getLength()!=48||!Arrays.equals(prefix,Arrays.copyOf(bytes,32)))return;
            if(ladder){
                byte[] request=Arrays.copyOf(bytes,49);s.setSoTimeout(65);
                org.json.JSONArray counts=new org.json.JSONArray();report.put("trials",counts);
                int[] rates={12,24,50,100};
                for(int stage=0;stage<rates.length;stage++){
                    check();request[48]=(byte)stage;s.send(new DatagramPacket(request,49));
                    java.util.BitSet bits=new java.util.BitSet(14000);
                    long firstAt=0,deadline=System.nanoTime()+2300000000L;int sent=0;
                    while(System.nanoTime()<deadline){
                        check();p.setLength(bytes.length);try{s.receive(p);}catch(SocketTimeoutException e){continue;}
                        int len=p.getLength();if(len!=1100&&len!=36)continue;
                        int k=0;while(k<32&&prefix[k]==bytes[k])k++;if(k!=32)continue;
                        int value=java.nio.ByteBuffer.wrap(bytes).getInt(32);
                        if((value>>>24)!=stage+1)continue;
                        int seq=value&0xffffff;if(seq>14000)continue;
                        if(len==36){sent=seq;continue;}
                        long now=System.nanoTime();if(firstAt==0){firstAt=now;deadline=now+1350000000L;}
                        if(now-firstAt<1200000000L)bits.set(seq);
                    }
                    int got=bits.cardinality();counts.put(got);
                    if(sent==0||got<sent*.97||sent*8800.0/1200000<rates[stage]*.85)break;
                }
                return;
            }
            s.send(new DatagramPacket(bytes,48));s.setSoTimeout(80);
            java.util.BitSet received=new java.util.BitSet(4364);long first=0,end=System.nanoTime()+2700000000L;
            while(System.nanoTime()<end){
                check();p.setLength(bytes.length);try{s.receive(p);}catch(SocketTimeoutException e){continue;}
                if(p.getLength()!=1100||!Arrays.equals(prefix,Arrays.copyOf(bytes,32)))continue;
                int seq=java.nio.ByteBuffer.wrap(bytes).getInt(32);if(seq<0||seq>=4364)continue;
                long now=System.nanoTime();if(first==0){first=now;end=first+1600000000L;}
                if(now<end)received.set(seq);
            }
            if(first!=0)report.put("burstCount",received.cardinality());
        }finally{udp=null;Mesh.release(mapped);}
    }
    private void download(JSONObject report) throws Exception {
        HttpURLConnection c=open("down");
        try {
            if(c.getResponseCode()!=200)throw new IOException("Download unavailable");
            byte[] block=new byte[32768];int count=0,first=0;long start=0,last=0;
            JSONObject loaded=new JSONObject();
            Thread sampler=new Thread(()->{
                try { probe(InetAddress.getByName(ip),loaded,true); } catch(Exception ignored) { }
            },"lanloom-loaded-rtt");
            try(InputStream in=c.getInputStream()) {
                while(count<LIMIT) {
                    check();int n=in.read(block,0,Math.min(block.length,LIMIT-count));if(n<0)break;
                    count+=n;last=System.nanoTime();
                    if(start==0){start=last;first=count;
                        if(report.optInt("received")>0) {downloading=true;sampler.start();}
                    }
                    if(last-start>=3500000000L)break;
                }
            }finally{downloading=false;sampler.join(3400);}
            if(loaded.has("loaded"))report.put("loaded",loaded.getDouble("loaded"));
            if(last>start && count>first)report.put("down",(count-first)*8000.0/(last-start));
        } finally {c.disconnect();connection=null;}
    }
    private void upload() throws Exception {
        HttpURLConnection c=open("up");
        try {
            c.setDoOutput(true);c.setRequestMethod("POST");c.setChunkedStreamingMode(32768);
            c.setRequestProperty("Content-Type","application/octet-stream");
            byte[] block=new byte[32768];new java.security.SecureRandom().nextBytes(block);
            try(OutputStream out=c.getOutputStream()) {
                long deadline=System.nanoTime()+3000000000L;
                for(int n=0;n<LIMIT && System.nanoTime()<deadline;n+=block.length){check();out.write(block);}
            }
            if(c.getResponseCode()!=200)throw new IOException("Upload unavailable");
        } finally {c.disconnect();connection=null;}
    }
}
