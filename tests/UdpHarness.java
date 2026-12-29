package com.lanloom.flow;
import java.net.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
public class UdpHarness {
    public static void main(String[] args)throws Exception{
        CountDownLatch done=new CountDownLatch(1);AtomicInteger shown=new AtomicInteger();
        UdpVideo path=new UdpVideo(InetAddress.getByName("127.0.0.1"),Integer.parseInt(args[0]),args[1],data->{
            int id=shown.incrementAndGet();
            if(data.length!=9201||data[0]!=id||data[4200]!=id||data[9200]!=id)throw new AssertionError("damaged frame "+id);
            if(id==4)done.countDown();
        });
        Thread t=new Thread(path);t.start();
        try{
            java.io.BufferedReader r=new java.io.BufferedReader(new java.io.InputStreamReader(System.in));
            int epoch=Integer.parseInt(r.readLine());path.config(epoch,()->{});
            if(!done.await(5,TimeUnit.SECONDS))throw new AssertionError("frames="+shown.get());
        } finally {path.close();t.join(1000);}
        System.out.println("Exact UDP frames: "+shown.get());
    }
}
