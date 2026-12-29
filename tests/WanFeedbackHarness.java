package com.lanloom.flow;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Exercise the installed 1.0.34 network implementation, not a substitute pong client. */
public class WanFeedbackHarness implements LanClient.Listener {
    final CountDownLatch finished = new CountDownLatch(1);
    LanClient client;
    int count, configs;
    volatile String error = "";
    public void onPaired(String v, List<LanClient.ScreenInfo> screens, List<String> codecs) {
        client.setSettings(60,1440,75);
        client.startStream("h264-au1");
    }
    public void onVideo(int w,int h,String sps,String pps) { configs++; }
    public void onFrame(byte[] data) {
        if (++count == 75) finished.countDown();
    }
    public void onError(String code,String msg) {error=code;finished.countDown();}
    public void onClosed(String reason) {error=reason;finished.countDown();}
    public void onSettingsAck(int fps,int res) {}
    public void onScreenSelected(int index,List<LanClient.ScreenInfo> screens) {}
    public static void main(String[] args) throws Exception {
        WanFeedbackHarness t = new WanFeedbackHarness();
        t.client = new LanClient("127.0.0.1",Integer.parseInt(args[0]),"501922",t);
        t.client.connect();
        boolean ok=t.finished.await(12,TimeUnit.SECONDS);
        t.client.disconnect();
        System.out.println("existing Android client: frames="+t.count+" configs="+t.configs+" error="+t.error);
        if (!ok || t.count < 75 || t.configs < 1 || !t.error.isEmpty()) System.exit(1);
    }
}
