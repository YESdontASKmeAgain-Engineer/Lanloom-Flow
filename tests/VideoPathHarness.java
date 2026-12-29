package com.lanloom.flow;
import java.util.*;
import java.util.concurrent.*;
import java.io.*;
public class VideoPathHarness implements LanClient.Listener {
    LanClient client;
    final CountDownLatch done=new CountDownLatch(1);
    volatile String error="";
    boolean second, tcp, fallback,retry;
    int udpFrames,tcpFrames,configs;
    File dir;
    public void onPaired(String version,List<LanClient.ScreenInfo> screens,List<String> codecs){
        if(!client.supportsWanRate()){error="No rate negotiation";done.countDown();return;}
        client.preferHevc(true);client.setSettings(fallback?60:90,1440,85,3,17);client.startStream("h264-au1");
    }
    public synchronized void onVideo(int w,int h,String csd,String pps){
        if(!"hevc".equals(pps)){error="missing HEVC";done.countDown();return;}
        tcp=!client.udpActive();configs++;
        append(Base64.getDecoder().decode(csd));
    }
    void append(byte[] bytes){
        try(FileOutputStream f=new FileOutputStream(new File(dir,configs+".hevc"),true)){f.write(bytes);}
        catch(IOException e){error=e.toString();done.countDown();}
    }
    public synchronized void onFrame(byte[] frame){
        append(frame);
        if(tcp){if(++tcpFrames==20&&!retry)done.countDown();}
        else {udpFrames++;
            if(retry&&tcpFrames>=20&&configs>=3&&udpFrames>=40)done.countDown();
            if(!fallback&&udpFrames==35)client.selectScreen(1);
            if(!fallback&&second&&udpFrames>=160)done.countDown();}
    }
    public void onScreenSelected(int i,List<LanClient.ScreenInfo> s){second=i==1;}
    public void onError(String c,String msg){error=c+msg;done.countDown();}
    public void onClosed(String msg){if(done.getCount()>0){error=msg;done.countDown();}}
    public void onSettingsAck(int f,int r){if(f!=(fallback?60:90)){error="fps negotiation";done.countDown();}}
    public static void main(String[] args)throws Exception{
        VideoPathHarness t=new VideoPathHarness();t.dir=new File(args[1]);t.retry=args[2].equals("retry");t.fallback=t.retry||args[2].equals("stall");
        t.client=new LanClient("127.0.0.1",Integer.parseInt(args[0]),"501922",t){@Override boolean videoRoute(){return true;}};
        t.client.connect();boolean finished=t.done.await(15,TimeUnit.SECONDS);t.client.disconnect();
        System.out.println("UDP="+t.udpFrames+" TCP="+t.tcpFrames+" configs="+t.configs+" switched="+t.second+" error="+t.error);
        if(!finished||!t.error.isEmpty()||t.configs<2||t.udpFrames<10||(t.fallback?t.tcpFrames<20:!t.second||t.tcpFrames!=0))System.exit(1);
    }
}
