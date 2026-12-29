package com.lanloom.flow;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.Base64;
import org.json.JSONObject;

/** Runs on the resource executor. Only validated, complete snapshots can replace an active revision. */
final class UiSync {
    private final File active, previous;
    private final int appCode;
    UiSync(File directory,int code) {
        active = new File(directory,"interface-v1.json");
        previous = new File(directory,"interface-prev.json");
        appCode = code;
    }
    private static byte[] bounded(InputStream input,int limit) throws IOException {
        try (InputStream in=input; ByteArrayOutputStream out=new ByteArrayOutputStream()) {
            byte[] buf=new byte[2048];
            for (int n; (n=in.read(buf))!=-1;) {
                if (out.size()+n>limit) throw new IOException("Oversize interface resource");
                out.write(buf,0,n);
            }
            return out.toByteArray();
        }
    }
    private static JSONObject json(byte[] bytes) throws Exception {
        return new JSONObject(new String(bytes,StandardCharsets.UTF_8));
    }
    private JSONObject valid(File file) {
        try {
            if (!file.isFile()) return null;
            JSONObject snapshot=json(bounded(new FileInputStream(file),48000));
            UiBundle.parse(snapshot,appCode);
            return snapshot;
        } catch (Exception invalid) { return null; }
    }
    private static void atomic(File target,JSONObject data) throws IOException {
        File temp=new File(target.getParentFile(),target.getName()+".part");
        try (FileOutputStream output=new FileOutputStream(temp)) {
            output.write(data.toString().getBytes(StandardCharsets.UTF_8));
            output.getFD().sync();
        }
        Files.move(temp.toPath(),target.toPath(),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
    }
    synchronized UiBundle cached() throws Exception {
        JSONObject old=valid(active);
        if(old==null) old=valid(previous);
        return old==null ? new UiBundle() : UiBundle.parse(old,appCode);
    }
    private static byte[] fetch(String base,String part) throws Exception {
        URL url=new URL(base+part);
        HttpURLConnection c=Mesh.open(url);
        c.setConnectTimeout(2500);c.setReadTimeout(3500);c.setUseCaches(false);c.setInstanceFollowRedirects(false);
        try {
            if (c.getResponseCode()!=200) throw new IOException("No UI resource");
            return bounded(c.getInputStream(),8192);
        } finally { c.disconnect(); }
    }
    synchronized UiBundle sync(String address) throws Exception {
        String[] endpoint=LanClient.parseAddress(address);
        if(endpoint==null) throw new IOException("No paired host");
        InetAddress ip=InetAddress.getByName(endpoint[0]);
        if(!(ip instanceof Inet4Address) || !(ip.isSiteLocalAddress() || ip.isLoopbackAddress() || ip.isLinkLocalAddress() || LanClient.tailAddress(ip.getHostAddress())))
            throw new IOException("LAN only");
        String base="http://"+ip.getHostAddress()+":"+Integer.parseInt(endpoint[1])+"/ui/v1/";
        JSONObject envelope=json(fetch(base,"manifest"));
        JSONObject m=UiBundle.verified(envelope,appCode);
        JSONObject live=valid(active), old=live!=null?live:valid(previous);
        int floor=Math.max(UiBundle.current.revision,old==null?0:UiBundle.parse(old,appCode).revision);
        if(m.getInt("revision")<floor)throw new IOException("Older release");
        if(m.getInt("revision")==floor) {
            if (old!=null && !old.getJSONObject("manifest").getString("message").equals(envelope.getString("message")))
                throw new IOException("Conflicting revision");
            return null;
        }
        JSONObject parts=new JSONObject();
        for(String key:UiBundle.PARTS) {
            String digest=m.getJSONObject("sections").getString(key);
            byte[] data=old==null?null:Base64.getDecoder().decode(old.getJSONObject("sections").getString(key));
            if(data==null || !UiBundle.hash(data).equals(digest)) data=fetch(base,key);
            if(!UiBundle.hash(data).equals(digest)) throw new IOException("Incomplete release");
            parts.put(key,Base64.getEncoder().encodeToString(data));
        }
        JSONObject snapshot=new JSONObject().put("manifest",envelope).put("sections",parts);
        UiBundle result=UiBundle.parse(snapshot,appCode);
        if(live!=null)atomic(previous,live);
        atomic(active,snapshot);
        return result;
    }
    synchronized void reject(int revision) throws Exception {
        JSONObject bad=valid(active);
        if(bad==null || UiBundle.parse(bad,appCode).revision!=revision) return;
        JSONObject good=valid(previous);
        if(good!=null)atomic(active,good);
        else Files.deleteIfExists(active.toPath());
    }
}
