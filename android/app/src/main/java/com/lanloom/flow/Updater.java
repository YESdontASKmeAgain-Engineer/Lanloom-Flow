package com.lanloom.flow;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.os.Build;
import org.json.JSONObject;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.concurrent.atomic.AtomicBoolean;

/** The PC relays signed releases. Neither HTTP nor the PC chooses a trusted signer. */
public final class Updater {
    static final String APP="com.lanloom.flow", PATH="/install/app.apk";
    private static final AtomicBoolean fetching=new AtomicBoolean();
    private static volatile boolean streaming;
    static void streaming(boolean active){streaming=active;}
    public static final class Latest {
        final String versionName,digest,cert,base,proof;
        final int versionCode;
        final long size;
        Latest(String url,JSONObject envelope)throws Exception{
            JSONObject m=UiBundle.authenticated(envelope);
            base=url;proof=envelope.toString();versionName=m.getString("version_name");
            versionCode=m.getInt("version_code");size=m.getLong("size");digest=m.getString("sha256");cert=m.getString("certificate");
            check(APP.equals(m.getString("app"))&&m.getInt("format")==1&&PATH.equals(m.getString("apk_path")));
            check(m.getLong("version_code")==versionCode);
            check(versionName.matches("[0-9]{1,6}(?:[.][0-9]{1,6}){2}")&&versionCode>0&&size>20000&&size<=128L*1024*1024);
            check(digest.matches("[0-9a-f]{64}")&&cert.matches("[0-9a-f]{64}"));
        }
    }
    interface LatestCallback{void onResult(Latest latest,String error);}
    interface ProgressCallback{void onProgress(int percent,boolean done);}
    private static void check(boolean ok)throws IOException{if(!ok)throw new IOException("invalid-release");}
    static String base(String address)throws Exception{
        String[] parts=LanClient.parseAddress(address);check(parts!=null);
        InetAddress ip=InetAddress.getByName(parts[0]);int port=Integer.parseInt(parts[1]);
        check(port>0&&port<=65535&&ip instanceof Inet4Address&&(ip.isSiteLocalAddress()||ip.isLinkLocalAddress()||ip.isLoopbackAddress()||LanClient.tailAddress(ip.getHostAddress())));
        return "http://"+ip.getHostAddress()+":"+port;
    }
    private static HttpURLConnection open(String url)throws Exception{
        HttpURLConnection c=Mesh.open(new URL(url));c.setInstanceFollowRedirects(false);c.setUseCaches(false);
        c.setRequestProperty("Cache-Control","no-cache");
        c.setRequestProperty("Accept-Encoding","identity");c.setConnectTimeout(5000);c.setReadTimeout(20000);return c;
    }
    static Latest fetch(String address)throws Exception{
        String url=base(address);HttpURLConnection c=open(url+"/android-latest");
        try{
            if(c.getResponseCode()!=200)throw new IOException("host");
            try(InputStream in=c.getInputStream();ByteArrayOutputStream out=new ByteArrayOutputStream()){
                byte[] buf=new byte[2048];for(int n;(n=in.read(buf))!=-1;){check(out.size()+n<=8192);out.write(buf,0,n);}
                JSONObject obj=new JSONObject(new String(out.toByteArray(),StandardCharsets.UTF_8));
                if(!obj.has("proof"))throw new IOException("legacy");
                Latest m=new Latest(url,obj.getJSONObject("proof"));
                check(m.versionCode==obj.getInt("version_code")&&m.versionName.equals(obj.getString("version_name"))&&m.size==obj.getLong("size"));return m;
            }
        }finally{c.disconnect();}
    }
    static void check(String address,LatestCallback callback){
        new Thread(()->{Latest m=null;String error="";
            try{m=fetch(address);}catch(Exception ex){String msg=ex.getMessage();error="legacy".equals(msg)?"legacy":ex instanceof IOException&&!"invalid-release".equals(msg)?"host":"invalid";}
            callback.onResult(m,error);
        },"lanloom-release-check").start();
    }
    private static String cert(PackageInfo pkg)throws Exception{
        check(pkg!=null);android.content.pm.Signature[] signers;
        if(Build.VERSION.SDK_INT>=28){check(pkg.signingInfo!=null);signers=pkg.signingInfo.getApkContentsSigners();}
        else signers=pkg.signatures;
        check(signers!=null&&signers.length==1);return UiBundle.hash(signers[0].toByteArray());
    }
    static long code(PackageInfo info){return Build.VERSION.SDK_INT>=28?info.getLongVersionCode():info.versionCode;}
    static void verifyArchive(Context context,File f,Latest m)throws Exception{
        PackageManager pm=context.getPackageManager();int flags=Build.VERSION.SDK_INT>=28?PackageManager.GET_SIGNING_CERTIFICATES:PackageManager.GET_SIGNATURES;
        PackageInfo installed=pm.getPackageInfo(context.getPackageName(),flags),next=pm.getPackageArchiveInfo(f.getAbsolutePath(),flags);
        check(next!=null&&APP.equals(next.packageName)&&APP.equals(installed.packageName)&&code(next)==m.versionCode&&code(next)>code(installed));
        check(m.versionName.equals(next.versionName)&&m.cert.equals(cert(next))&&m.cert.equals(cert(installed)));
    }
    static void verifyFile(File f,Latest m)throws Exception{
        check(f.isFile()&&f.length()==m.size);MessageDigest hash=MessageDigest.getInstance("SHA-256");
        try(InputStream in=new FileInputStream(f)){byte[] buf=new byte[65536];for(int n;(n=in.read(buf))!=-1;)hash.update(buf,0,n);}
        StringBuilder hex=new StringBuilder();for(byte x:hash.digest())hex.append(Character.forDigit((x>>>4)&15,16)).append(Character.forDigit(x&15,16));
        check(m.digest.equals(hex.toString()));
    }
    static void receive(Latest m,File part,ProgressCallback cb)throws Exception{
        HttpURLConnection c=open(m.base+PATH+"?sha256="+m.digest);
        try{
            check(c.getResponseCode()==200);long length=c.getContentLengthLong();check(length<0||length==m.size);
            try(InputStream in=c.getInputStream();FileOutputStream out=new FileOutputStream(part)){
                long sent=0,last=0;byte[] buf=new byte[65536];
                for(int n;(n=in.read(buf))!=-1;){if(streaming)throw new IOException("busy");sent+=n;check(sent<=m.size);out.write(buf,0,n);
                    long now=System.nanoTime();if(now-last>120000000L){last=now;cb.onProgress((int)Math.min(99,sent*100/m.size),false);}}
                check(sent==m.size);out.getFD().sync();
            }
            verifyFile(part,m);
        }finally{c.disconnect();}
    }
    static File destination(Context c){return new File(c.getCacheDir(),ApkFileProvider.FILE_NAME);}
    static void download(Context context,Latest m,ProgressCallback cb){
        if(!fetching.compareAndSet(false,true)){cb.onProgress(-1,true);return;}
        Context app=context.getApplicationContext();
        new Thread(()->{File finalFile=destination(app),part=new File(app.getCacheDir(),"lanloom-part.apk");boolean ok=false;
            try{
                if(streaming)throw new IOException("busy");
                if(finalFile.isFile())try{verifyFile(finalFile,m);verifyArchive(app,finalFile,m);ok=true;}catch(Exception stale){}
                if(!ok){receive(m,part,cb);verifyArchive(app,part,m);
                    Files.move(part.toPath(),finalFile.toPath(),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);ok=true;}
            }catch(Exception ignored){}finally{part.delete();fetching.set(false);cb.onProgress(ok?100:-1,true);}
        },"lanloom-release-download").start();
    }
    private Updater(){}
}
