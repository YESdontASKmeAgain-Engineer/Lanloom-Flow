package com.lanloom.flow;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.json.JSONObject;

public final class LinkMeterHarness implements LanClient.Listener {
    LanClient client;
    boolean fromDesktop;
    String error="";
    int got; LinkMeter meter;
    final CountDownLatch done=new CountDownLatch(1);
    public void onPaired(String v,List<LanClient.ScreenInfo> s,List<String> c) {
        if(!client.supportsTest()){error="missing capability";done.countDown();return;}
        if(!fromDesktop)client.testEvent("start",0,null);
    }
    public void onNetworkTest(JSONObject e) {
        String phase=e.optString("phase");
        System.out.println(phase);
        if("prepare".equals(phase)){client.stopStream();client.testEvent("ready",e.optInt("id"),null);}
        else if("udp".equals(phase)){meter=new LinkMeter(client,e);new Thread(meter).start();}
        else if("done".equals(phase)||"partial".equals(phase)){
            JSONObject r=e.optJSONObject("result");got=r.optInt("received");
            System.out.println(LinkMeter.describe(r,true));
            if(!(r.optDouble("down")>0&&r.optDouble("up")>0))error="missing throughput";
            done.countDown();
        }else if("cancelled".equals(phase)||"timeout".equals(phase)){error=phase;done.countDown();}
    }
    public void onVideo(int w,int h,String a,String b){}
    public void onFrame(byte[] data){}
    public void onError(String code,String msg){error=code;done.countDown();}
    public void onClosed(String msg){error=msg;done.countDown();}
    public void onSettingsAck(int fps,int res){}
    public void onScreenSelected(int i,List<LanClient.ScreenInfo>s){}
    public static void main(String[]args)throws Exception {
        JSONObject sample=new JSONObject();LinkMeter.summarize(new double[]{10,15,-1,20},sample);
        if(sample.getDouble("rtt")!=15||sample.getDouble("jitter")!=5||sample.getInt("received")!=3)throw new AssertionError("metrics");
        LinkMeterHarness h=new LinkMeterHarness();h.fromDesktop=args[1].equals("pc");
        h.client=new LanClient("127.0.0.1",Integer.parseInt(args[0]),"501922",h);h.client.connect();
        boolean ok=h.done.await(24,TimeUnit.SECONDS);h.client.disconnect();
        if(!ok || !h.error.isEmpty() || (args[1].equals("blocked")?h.got!=0:h.got<35)) throw new AssertionError(h.error+" received="+h.got);
    }
}
