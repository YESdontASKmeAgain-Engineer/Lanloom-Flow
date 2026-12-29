package com.lanloom.flow;

import java.util.HashMap;

/** In-app bilingual text table (zh / en) applied to views by MainActivity. */
public final class Strings {

    private static final HashMap<String, String> ZH = new HashMap<>();
    private static final HashMap<String, String> EN = new HashMap<>();

    private static void put(String key, String zh, String en) {
        ZH.put(key, zh);
        EN.put(key, en);
    }

    static {
        put("wanTitle","跨网视频码率 · UDP 直连","Video bitrate · Direct UDP");
        put("wanAuto","自动 · 平衡清晰度与延迟","Auto · balanced");
        put("wanHd","高清 · 优先文字细节","HD · sharper text");
        put("wanUltra","极致 · 优先动态画质","Ultra · motion quality");
        put("wanCustom","自定义","Custom");
        put("wanHint","按 UDP 实测调节。中继、TCP 和 JPEG 使用独立设置。","Uses UDP measurements. Relay, TCP and JPEG use separate settings.");
        put("wanManualHint","5–80 Mbps。设置的是编码目标，静止画面可低于目标；持续拥堵时会暂时降档。","5–80 Mbps target. Static scenes may use less. Congestion can temporarily lower the rate.");
        put("netTitle", "网络测速", "Link test");
        put("netStart", "开始测速", "Start test");
        put("netStop", "取消测速", "Stop test");
        put("netInfo", "测量这台电脑与本设备之间的网络，不连接第三方测速站。测试时画面暂停，结束自动恢复。含四路 TCP 和限时 UDP 对照，通常约 15 秒，双向测试数据合计最多 80 MiB。", "Measures this link, not a third-party server. Video pauses and resumes automatically. Includes parallel TCP and UDP. About 15 seconds, at most 80 MiB of test payload.");
        put("netUpgrade", "测速需要电脑端 v0.3.11 或更高版本", "Requires Windows host v0.3.11 or later");
        put("netBusy", "设备忙或刚刚测完，请稍后再试。", "Busy or just tested. Retry shortly.");
        put("netRequest", "正在等待电脑确认…", "Waiting for the PC…");
        put("netUdp", "1 / 3   正在测量延迟、抖动和丢包…", "1 / 3   Measuring RTT, jitter and loss…");
        put("netDown", "2 / 3   电脑 → 本机 · 视频方向", "2 / 3   PC → this device · video");
        put("netUp", "3 / 3   本机 → 电脑 · 反向传输", "3 / 3   This device → PC");
        put("netCancelled", "测速已取消", "Test cancelled");
        put("netTimeout", "测速超时，请检查连接后重试。", "Timed out. Check the connection and retry.");
        put("netClose", "完成", "Done");
        put("eyebrow", "LANLOOM FLOW · 远程桌面", "LANLOOM FLOW · REMOTE DESKTOP");
        put("title", "把电脑，装进掌心。", "Your desktop, right in your hand.");
        put("subtitle", "局域网或 Tailscale · 六位码配对", "LAN or Tailscale · six-digit pairing");
        put("tailOffline", "请先连接 Tailscale，确认手机或平板未被排除在 VPN 之外。", "Connect Tailscale and ensure this app is included in the VPN.");
        put("tailRefused", "请在电脑端「5G 远程」刷新设备，允许当前手机或平板。", "Refresh 5G access on the PC and allow this device.");
        put("tailTimeout", "未连上。检查两端 Tailscale、电脑的 100.x 地址、授权和防火墙。", "Check both Tailscale clients, the PC’s 100.x address, access and firewall.");
        put("connect", "连接电脑", "Connect to PC");
        put("hostLabel", "电脑地址", "Computer address");
        put("hostHint", "http://192.168.0.3:8765", "http://192.168.0.3:8765");
        put("pinLabel", "六位配对码", "Six-digit pairing code");
        put("pinHint", "······", "······");
        put("connectBtn", "连接", "Connect");
        put("connecting", "正在连接…", "Connecting…");
        put("connectHint", "同一 Wi-Fi 可查找电脑。使用 5G 时，两端连接 Tailscale，在电脑授权本设备，再手动填写电脑的 100.x 地址和六位码。",
                "Find PCs on Wi-Fi. For 5G, connect Tailscale on both devices, allow this device on the PC and enter the PC’s 100.x address and code.");
        put("findPc", "查找电脑", "Find PCs");
        put("nearby", "局域网内的电脑", "PCs on this network");
        put("listening", "正在查找开启了局域网发现的 Lanloom 电脑…", "Looking for PCs advertising Lanloom on this network…");
        put("foundHint", "选择电脑填入地址。请核对电脑名和设备编号。", "Select a PC to fill in its address. Verify its name and device ID.");
        put("noDevices", "没找到电脑。请确认在同一路由器下，电脑端已开启“局域网发现”。也可以手动填写地址。", "No PCs found. Check that both devices share a router and LAN discovery is enabled on the PC, or enter the address manually.");
        put("scanFailed", "无法接收局域网消息，请检查 Wi-Fi 和本地网络权限。", "Cannot receive LAN announcements. Check Wi-Fi and local network permissions.");
        put("lastDevice", "上次连接", "Last connected");
        put("retryFind", "重新查找", "Refresh");
        put("manual", "手动输入", "Manual entry");
        put("macPrivate", "MAC 未共享", "MAC not shared");
        put("selectedHost", "地址已填入，请确认设备后输入配对码", "Address filled in. Verify the PC and enter its pairing code.");
        put("connectFoot", "局域网直连 · 跨网使用 Tailscale 加密隧道", "Direct LAN · Tailscale tunnel for remote access");
        put("badAddress", "地址格式不对，例如 http://192.168.0.3:8765", "Enter an address such as http://192.168.0.3:8765");
        put("badPin", "配对码需要是 Windows 端显示的 6 位数字", "The pairing code must be the six digits shown on Windows");
        put("noServer", "连不上电脑。请确认地址正确、两台设备在同一 Wi-Fi，并且电脑上的 Lanloom Flow 正在运行。",
                "Could not reach the PC. Check the address, make sure both devices share Wi-Fi and Lanloom Flow is running.");
        put("refused", "电脑端拒绝了连接（配对码可能已更换），请核对后重试。", "The PC refused the connection (the code may have changed). Check and try again.");
        put("connected", "已配对连接", "Paired · local link");
        put("connectingStatus", "正在连接…", "Connecting…");
        put("disconnected", "连接已断开", "Connection closed");
        put("frameTimeout", "画面超时，已断开。请检查网络后重连。", "Screen timed out; disconnected. Check the network and reconnect.");
        put("btnLeft", "左键", "Left");
        put("btnRight", "右键", "Right");
        put("file", "文件", "File");
        put("settings", "设置", "Settings");
        put("settingsTitle", "画面偏好", "Screen preferences");
        put("displayMode", "画面布局", "Desktop layout");
        put("smart", "智能适配", "Smart fit");
        put("fit", "等比显示", "Fit entire desktop");
        put("stretch", "全屏拉伸", "Stretch to fill");
        put("crop", "等比裁剪", "Crop to fill");
        put("smartHelp", "比例接近时铺满，差异较大时显示完整桌面。", "Fill similar screens. Otherwise show the whole desktop.");
        put("fitHelp", "显示完整桌面，不变形。边缘可能留空。", "Keep all edges visible. Some space may remain empty.");
        put("stretchHelp", "铺满屏幕，不裁切。图像比例可能改变。", "Fill the screen without cropping. Shapes may stretch.");
        put("cropHelp", "保持比例并铺满，超出屏幕的部分不可见。", "Keep proportions and fill the screen. Outer edges may be hidden.");
        put("leftTools", "切屏和菜单按钮靠左", "Keep switch and menu on the left");
        put("menuShow", "展开远程工具", "Show remote tools");
        put("dockRestore", "恢复悬浮按钮", "Restore floating buttons");
        put("dockHelp", "拖动切屏或菜单可换位置，拖到屏幕边缘收起，点侧边把手恢复。", "Drag Switch or Menu to move. Drag to an edge to tuck away; tap the handle to restore.");
        put("uiSync", "同步界面", "Sync interface");
        put("uiCurrent", "界面已是最新", "Interface is up to date");
        put("uiSynced", "界面已更新", "Interface updated");
        put("uiFailed", "无法同步，已保留现有界面", "Sync unavailable. Current interface retained.");
        put("uiNeedsApp", "界面需要新版应用，请在连接页点更新", "Update the app from the connection screen first.");
        put("menuHide", "收起远程工具", "Hide remote tools");
        put("leaveRemote", "断开并返回", "Disconnect and return");
        put("devicePick", "使用本机推荐值", "Use device recommendation");
        put("deviceCheck", "正在检查屏幕和解码能力…", "Checking display and decoder…");
        put("deviceNone", "未确认硬解能力，请手动选择画质。", "Could not verify hardware decoding. Choose settings manually.");
        put("deviceJpeg", "兼容模式下请手动设置分辨率和帧率。", "Choose resolution and frame rate manually for JPEG.");
        put("deviceApplied", "已选推荐值，点应用生效", "Selected. Tap Apply to confirm");
        put("compatVideo", "兼容模式（仅用 JPEG）", "Compatibility mode (JPEG only)");
        put("fallbackVideo", "已切换到 JPEG，切屏或应用设置时会重试 H.264", "Using JPEG. Switch displays or apply settings to retry H.264.");
        put("retryVideo", "暂用 JPEG，稍后自动重试 H.264", "Using JPEG temporarily. Retrying H.264 shortly.");
        put("noPicture", "尚未收到桌面画面，请检查电脑端的屏幕采集", "No desktop image yet. Check screen capture on the PC.");
        put("copyDiagnostics", "复制诊断日志", "Copy diagnostics");
        put("resLabel", "分辨率上限", "Resolution ceiling");
        put("res1080", "1080P 流畅", "1080P smooth");
        put("res1440", "2K 清晰", "2K sharp");
        put("res2160", "4K 超清", "4K ultra");
        put("fpsLabel", "帧率上限", "Frame rate ceiling");
        put("qualityLabel", "图像质量", "Image quality");
        put("apply", "应用", "Apply");
        put("cancel", "取消", "Cancel");
        put("hintTouch", "手指点按拖动直接操作 · 悬浮键盘触摸板移动指针并点击", "Tap and drag directly · touchpad moves the pointer and clicks");
        put("pickFile", "选择一个文件发送到电脑", "Choose a file to send to the PC");
        put("sending", "正在发送", "Sending");
        put("sent", "已发送到电脑 下载 / Lanloom", "Sent to the PC's Downloads / Lanloom");
        put("uploadFailed", "发送失败", "Send failed");
        put("fileTooBig", "单文件上限 2 GB", "File limit: 2 GB");
        put("screenPattern", "屏幕 {n} · {w}×{h}", "Display {n} · {w}×{h}");
        put("screenCycle", "切屏 {n}/{total}", "Switch {n}/{total}");
        put("screenNext", "当前屏幕 {n}，点击切换至屏幕 {next}", "Display {n}. Switch to display {next}");
        put("screenWait", "切换中…", "Switching…");
        put("screenRetry", "切屏未收到确认，请重试", "No response. Tap to try switching again.");
        put("screenGone", "目标屏幕不可用，正在刷新屏幕列表", "Display unavailable. Refreshing displays…");
        put("uploadProgress", "正在发送 {p}%", "Sending {p}%");
        put("quickLang", "中 / EN", "中 / EN");
        put("themeToLight", "☀ 切换到浅色", "☀ Switch to light");
        put("themeToDark", "☾ 切换到深色", "☾ Switch to dark");
        put("settingsApplied", "画面设置已应用", "Screen settings applied");
        put("crashReportTitle", "上次运行出错了（可复制发给我）", "The last run crashed (copy & send this)");
        put("copy", "复制", "Copy");
        put("copyDone", "已复制", "Copied");
        put("close", "关闭", "Close");
        put("meshTitle","启用内置组网","Connect with Tailscale");
        put("meshIntro","通过 Tailscale 跨网连接电脑，无需单独打开组网应用。","Reach your PC on another network without opening a separate app.");
        put("meshSelect","选择电脑","Choose a PC");
        put("update", "更新", "Update");
        put("checking", "正在检查更新…", "Checking for updates…");
        put("upToDate", "已是最新版本", "You are up to date");
        put("updateTitle", "检查更新", "Check for updates");
        put("updateFound", "发现新版本 {v}（{size}），是否下载并更新？", "Found {v} ({size}). Download and update?");
        put("downloadUpdate", "下载并更新", "Download & update");
        put("downloading", "正在下载 {p}%", "Downloading {p}%");
        put("updateFailed","更新未完成，请检查电脑连接后重试。","Update failed. Check your PC connection and try again.");
        put("updateLegacy","请先更新电脑端，当前主机没有签名更新清单。","Update the PC app first. This host has no signed release feed.");
        put("updateInvalid","更新包校验失败，已停止安装。","Update verification failed. Installation stopped.");
        put("updateMesh","请在内置组网中选择已授权的电脑。","Select your authorized PC in the built-in network.");
        put("updateHost","无法检查应用版本，请确认电脑已打开并允许本机。","Cannot check the app version. Make sure the PC is running and has allowed this device.");
        put("updateAhead","本机应用比电脑提供的版本新","Your app is newer than the PC release");
        put("verifiedUpdate","签名及文件校验通过","Verified package and signature");
        put("installHint","系统将请求确认安装。无需卸载，现有设置和登录信息会保留。","Confirm the update in Android. Settings and sign-in are preserved. No uninstall needed.");
        put("installNow","安装更新","Install update");
        put("later","稍后","Later");
        put("unknownSourcesTitle", "允许安装应用", "Allow installs");
        put("unknownSourcesMsg", "系统需要你允许“Lanloom Flow”安装应用，才能完成更新。", "Allow \"Lanloom Flow\" to install apps to finish the update.");
        put("openSettings", "去设置", "Open settings");
    }

    private Strings() {
    }

    public static String t(String lang, String key) {
        String ui = UiBundle.current.text(lang,key);
        if (ui != null) return ui;
        HashMap<String, String> table = "en".equals(lang) ? EN : ZH;
        String value = table.get(key);
        if (value == null) {
            value = ZH.get(key);
        }
        return value == null ? key : value;
    }
}
