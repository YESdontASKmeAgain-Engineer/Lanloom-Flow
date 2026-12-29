package com.lanloom.flow;

import android.content.Context;
import android.content.SharedPreferences;

/** Small persisted preferences: last address, settings, language and theme. */
public final class Prefs {

    private final SharedPreferences sp;

    public Prefs(Context context) {
        sp = context.getSharedPreferences("lanloom", Context.MODE_PRIVATE);
    }

    public String getHost() {
        return sp.getString("host", "");
    }

    public String lastDeviceId() {
        return sp.getString("last_device_id", "");
    }

    public String lastDeviceName() {
        return sp.getString("last_device_name", "");
    }

    public void rememberPaired(String host, String pin, String id, String name) {
        sp.edit().putString("host", host).putString("pin", pin)
                .putString("last_device_id", id).putString("last_device_name", name).apply();
    }

    public String getPin() {
        return sp.getString("pin", "");
    }

    public int getResolution() {
        int value = sp.getInt("resolution", 1440);
        return value == 1440 || value == 2160 ? value : 1080;
    }

    public void setResolution(int value) {
        sp.edit().putInt("resolution", value).apply();
    }

    public int getFps() {
        int value = sp.getInt("fps", 90);
        return Math.max(10, Math.min(120, value));
    }

    public void setFps(int value) {
        sp.edit().putInt("fps", value).apply();
    }

    int wanMode(){return Math.max(0,Math.min(3,sp.getInt("wan_mode",0)));}
    int wanTarget(){return Math.max(5,Math.min(80,sp.getInt("wan_mbps",15)));}
    void setWan(int mode,int target){sp.edit().putInt("wan_mode",mode).putInt("wan_mbps",target).apply();}

    public int getQuality() {
        return Math.max(35, Math.min(90, sp.getInt("quality", UiBundle.current.qualityDefault)));
    }

    public void setQuality(int value) {
        sp.edit().putInt("quality", value).apply();
    }

    public int displayMode() {
        int value = sp.getInt("display_mode", Viewport.SMART);
        return value >= Viewport.SMART && value <= Viewport.CROP ? value : Viewport.SMART;
    }

    public boolean leftHanded() { return sp.getBoolean("tools_left", false); }
    float dockY() { return Math.max(0f, Math.min(1f, sp.getFloat("dock_y", 1f))); }
    boolean tucked() { return sp.getBoolean("dock_tucked", false); }
    void saveDock(boolean left, float y, boolean tucked) {
        sp.edit().putBoolean("tools_left", left).putFloat("dock_y",y).putBoolean("dock_tucked",tucked).apply();
    }

    public void setDisplay(int mode, boolean left) {
        sp.edit().putInt("display_mode", mode).putBoolean("tools_left", left).apply();
    }

    public boolean jpegOnly() {
        return sp.getBoolean("jpeg_only", false);
    }

    public void setJpegOnly(boolean value) {
        sp.edit().putBoolean("jpeg_only", value).apply();
    }

    public boolean isDark() {
        return sp.getBoolean("dark", false);
    }

    public void setDark(boolean value) {
        sp.edit().putBoolean("dark", value).apply();
    }

    public String getLang() {
        return "en".equals(sp.getString("lang", "zh")) ? "en" : "zh";
    }

    public void setLang(String value) {
        sp.edit().putString("lang", "en".equals(value) ? "en" : "zh").apply();
    }
}
