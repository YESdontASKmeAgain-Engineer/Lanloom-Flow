package com.lanloom.flow;
import java.io.File;
import java.util.concurrent.*;
public class LegacyUpdateHarness {
    public static void main(String[] args)throws Exception{
        File destination=new File(args[1]);CountDownLatch done=new CountDownLatch(1);
        Updater.check(args[0],(latest,error)->{
            if(latest==null||latest.versionCode<=40||!"1.0.41".equals(latest.versionName))throw new AssertionError(error);
            Updater.download(args[0],destination,(percent,finished)->{
                if(!finished)return;
                if(percent!=100||destination.length()!=latest.size)throw new AssertionError("incomplete");
                done.countDown();
            });
        });
        if(!done.await(16,TimeUnit.SECONDS))throw new AssertionError("no update");
        System.out.println("verified");
    }
}
