package com.lanloom.flow;
import java.io.*;
import java.nio.file.*;
import org.json.JSONObject;
public class UpdateHarness {
    public static void main(String[] args)throws Exception{
        File dest=new File(args[1]);
        try{
            Updater.Latest m=Updater.fetch(args[0]);
            if(m.versionCode<=40 || !"1.0.41".equals(m.versionName))throw new AssertionError("release");
            Updater.receive(m,dest,(n,done)->{});Updater.verifyFile(dest,m);
            Updater.Latest cached=new Updater.Latest("",new JSONObject(m.proof));
            if(!cached.digest.equals(m.digest))throw new AssertionError("proof");
            try(RandomAccessFile f=new RandomAccessFile(dest,"rw")){f.setLength(m.size-1);}
            try{Updater.verifyFile(dest,m);throw new AssertionError("truncated");}catch(IOException expected){}
            System.out.println("verified");
        }catch(Exception failed){System.out.println("reject:"+failed.getClass().getSimpleName());}
    }
}
