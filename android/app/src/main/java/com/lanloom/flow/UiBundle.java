package com.lanloom.flow;

import org.json.JSONArray;
import org.json.JSONObject;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.Signature;
import java.security.spec.X509EncodedKeySpec;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashSet;
import java.util.Iterator;

/** Only data for pre-existing controls is accepted. Never interpret code, URLs or file paths. */
final class UiBundle {
    static volatile UiBundle current = new UiBundle();
    static final String[] PARTS = {"style","tools","labels"};
    int revision, accent=0x245fc4, radius=26, glassAlpha=76, blur=2, labelSp=14, phoneDp=48, tabletDp=54,
            gapDp=10, idleSeconds=4, idleAlpha=42, smartTolerance=8, qualityDefault=80;
    boolean showStats=true;
    int panelRadius=25,panelPadding=20,panelText=15,panelGap=28,panelColumns=680,meshWidth=468,settingsWidth=840;
    int panelDark=0xFFA5BAFF,panelLight=0xFF304FBD;
    private static int color(JSONObject o,String name)throws Exception{
        String hex=o.getString(name);check(hex.matches("#[0-9a-fA-F]{6}"));return 0xFF000000|Integer.parseInt(hex.substring(1),16);
    }
    String menuIcon="☰", closeIcon="✕", backIcon="←";
    String[] order={"left","right","file"};
    private JSONObject labels;
    String text(String lang, String key) {
        JSONObject table = labels == null ? null : labels.optJSONObject(lang);
        return table == null ? null : table.optString(key,null);
    }
    private static void check(boolean ok) {
        if (!ok) throw new IllegalArgumentException("Invalid interface resource");
    }
    private static int number(JSONObject o, String key, int min,int max) throws Exception {
        Object raw = o.get(key); check(raw instanceof Integer || raw instanceof Long);
        long v = ((Number)raw).longValue(); check(v>=min && v<=max); return (int)v;
    }
    private static String label(JSONObject o, String key, int length) throws Exception {
        Object raw=o.get(key); check(raw instanceof String);
        String s = ((String)raw).trim();
        check(s.length()>0 && s.codePointCount(0,s.length())<=length && !s.matches("(?s).*[\\p{Cc}\\p{Cf}].*"));
        return s;
    }
    static String hash(byte[] data) throws Exception {
        StringBuilder out = new StringBuilder();
        for (byte n : MessageDigest.getInstance("SHA-256").digest(data)) {
            out.append(Character.forDigit((n>>>4)&15,16)).append(Character.forDigit(n&15,16));
        }
        return out.toString();
    }
    static final class NeedNewApp extends Exception { }
    static JSONObject authenticated(JSONObject envelope) throws Exception {
        byte[] message=Base64.getDecoder().decode(envelope.getString("message"));
        byte[] signature=Base64.getDecoder().decode(envelope.getString("signature"));
        check(message.length<=2048 && signature.length<=80);
        Signature verifier=Signature.getInstance("SHA256withECDSA");
        verifier.initVerify(KeyFactory.getInstance("EC").generatePublic(new X509EncodedKeySpec(
                Base64.getDecoder().decode(UiTrust.PUBLIC_KEY))));
        verifier.update(message); check(verifier.verify(signature));
        return new JSONObject(new String(message,StandardCharsets.UTF_8));
    }
    static JSONObject verified(JSONObject envelope, int code) throws Exception {
        JSONObject manifest=authenticated(envelope);
        check("com.lanloom.flow.ui".equals(manifest.getString("app")));
        if (number(manifest,"minimum",33,Integer.MAX_VALUE)>code || manifest.getInt("format")!=1) throw new NeedNewApp();
        number(manifest,"revision",1,Integer.MAX_VALUE);
        JSONObject names=manifest.getJSONObject("sections");check(names.length()==3);
        for (String name : PARTS) check(names.getString(name).matches("[0-9a-f]{64}"));
        return manifest;
    }
    static UiBundle parse(JSONObject bundle,int code) throws Exception {
        JSONObject m=verified(bundle.getJSONObject("manifest"),code);
        JSONObject parts=new JSONObject();
        for(String name:PARTS) {
            byte[] data=Base64.getDecoder().decode(bundle.getJSONObject("sections").getString(name));
            check(data.length<=8192 && hash(data).equals(m.getJSONObject("sections").getString(name)));
            parts.put(name,new JSONObject(new String(data,StandardCharsets.UTF_8)));
        }
        UiBundle ui=new UiBundle(); ui.revision=m.getInt("revision");
        JSONObject s=parts.getJSONObject("style");check(s.length()==(s.has("panels")?13:12));
        if(s.has("panels")){
            JSONObject p=s.getJSONObject("panels");check(p.length()==9);
            ui.panelRadius=number(p,"radius",14,32);ui.panelPadding=number(p,"padding",14,24);
            ui.panelText=number(p,"text",14,17);ui.panelGap=number(p,"gap",16,36);
            ui.panelColumns=number(p,"columns",660,820);ui.meshWidth=number(p,"meshWidth",390,560);
            ui.settingsWidth=number(p,"settingsWidth",740,960);ui.panelDark=color(p,"darkAccent");ui.panelLight=color(p,"lightAccent");
        }
        String hex=s.getString("accent"); check(hex.matches("#[0-9A-Fa-f]{6}"));
        ui.accent=Integer.parseInt(hex.substring(1),16);
        ui.radius=number(s,"radius",10,34);ui.glassAlpha=number(s,"glassAlpha",65,95);
        ui.blur=number(s,"blur",1,5);ui.labelSp=number(s,"labelSp",12,18);
        ui.phoneDp=number(s,"phoneDp",44,58);ui.tabletDp=number(s,"tabletDp",48,64);
        ui.gapDp=number(s,"gapDp",6,20);ui.idleSeconds=number(s,"idleSeconds",2,30);
        ui.idleAlpha=number(s,"idleAlpha",25,100);ui.smartTolerance=number(s,"smartTolerance",0,12);
        ui.qualityDefault=number(s,"qualityDefault",60,90);
        JSONObject tools=parts.getJSONObject("tools");check(tools.length()==5);
        check(tools.get("showStats") instanceof Boolean);ui.showStats=tools.getBoolean("showStats");
        ui.menuIcon=label(tools,"menuIcon",1);ui.closeIcon=label(tools,"closeIcon",1);ui.backIcon=label(tools,"backIcon",1);
        JSONArray order=tools.getJSONArray("order");check(order.length()==3);
        HashSet<String> allowed=new HashSet<>(Arrays.asList(ui.order));
        for(int i=0;i<3;i++) { ui.order[i]=order.getString(i);check(allowed.remove(ui.order[i])); }
        ui.labels=parts.getJSONObject("labels");check(ui.labels.length()==2);
        for(String language:new String[]{"zh","en"}) {
            JSONObject table=ui.labels.getJSONObject(language);
            for(Iterator<String> it=table.keys(); it.hasNext();) {
                String k=it.next(); check(Arrays.asList("btnLeft","btnRight","file","settings","hintTouch","subtitle","resLabel","fpsLabel","qualityLabel","meshTitle","meshIntro","meshSelect","settingsTitle","displayMode","dockHelp","leftTools","smartHelp","fitHelp","stretchHelp","cropHelp").contains(k));
                label(table,k,k.equals("hintTouch")||k.equals("subtitle")||k.endsWith("Help")||k.equals("meshIntro") ? 150 : k.equals("leftTools")||k.endsWith("Title")||k.equals("meshSelect")||k.equals("displayMode")?40:16);
            }
        }
        return ui;
    }
}
