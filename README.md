# Lanloom Flow

用 Android 手机或平板远程查看和操作自己的 Windows 电脑。支持触屏、实体键盘、悬浮触摸板、多显示器切换和原生分辨率画面；既可以同一私有局域网直连，也可以使用内置组网从外部网络访问。

**Windows 主机 0.5.4 · Android 1.0.41 (42) · [MIT](LICENSE)**

[自动构建记录](https://github.com/YESdontASKmeAgain-Engineer/Lanloom-Flow/actions/workflows/build.yml) · [Releases](https://github.com/YESdontASKmeAgain-Engineer/Lanloom-Flow/releases)

> **Windows 0.5.4 权限变更**：打包的 EXE 通过 Windows 清单请求管理员权限（`requireAdministrator`，`uiAccess=false`），用于操作同样以管理员身份运行的窗口。仅在可信设备和网络上使用，确认程序来源后再批准 UAC 提示。妥善保管配对码，不用时退出主机。

## 两种连接方式

- **局域网直连（默认）**：控制端连接主机局域网地址和六位配对码。画面、输入和文件通过 HTTP / WebSocket 传输，**不是 TLS 加密连接**，请仅在可信私有网络使用，不要向公网映射端口。
- **内置组网**：主机 EXE 和 Android APK 分别内嵌 `lanloom-node.exe` 和 `liblanloom.so`（基于 `tailscale.com/tsnet`），不需要另装 System 版 Tailscale 客户端。主机和移动端首次分别点击登录，在浏览器中授权**同一个账号**，再在主机页面选择 `lanloom-mobile` 完成授权；连接受六位配对码和移动端设备授权保护。节点使用 WireGuard 加密通信；账号登录和 NAT 打洞依赖 Tailscale 的公共控制面与 DERP 中继，**不是自建服务器、也不是纯离线方案**。两端的节点状态互相独立，不继承已安装的 Tailscale 客户端登录凭据。Android 端运行在独立 `:mesh` 进程中，不创建系统 VPN。仍建议只授权自己的设备，并在不用时退出内置组网。

内置组网开启后，主机只把获准的移动端请求经本机回环桥接转发到原来的主机服务，不额外开放公网监听端口。主机退出时连接结束，外置客户端授权仅本次运行有效。

### 重启后从手机或平板连接

1. 可选开启「Windows 登录后自动启动」。这不是系统服务，**不保证无人值守启动**：Windows 可能阻止需要管理员权限的登录启动项。若重启后主机没有运行，请在电脑上双击 EXE 或桌面快捷方式，确认 UAC 提示。若移动了 EXE，请在新版中重新启用此项。
2. 展开「5G 远程 · Tailscale」，打开「随主机恢复内置组网」，选中自己的手机或平板并点击「允许并记住」。旧版的临时授权需要重新确认一次。
3. 主机启动且网络就绪后，会重新核对账号、主机和移动端节点身份。只记住一台设备，不按名称或 IP 自动放行，仍需六位配对码。登录过期时需重新登录。

「撤销并忘记设备」清除记忆并断开跨网授权；关闭内置组网或退出账号也会停用自动恢复。

## 功能

- **高清与帧率**：支持原生物理分辨率/多屏识别；兼容的 NVIDIA GPU 通过 DXGI / D3D11 显存直采与 NVENC 硬编码 H.264 或 HEVC，Android 使用 MediaCodec 硬解；支持 UDP 视频分片、补发、关键帧恢复以及协商失败时回退 TCP。最高可设 120 FPS，实际帧率受显示器刷新率、编码器、网络和设备性能影响。没有兼容的硬件编码器时回退 JPEG。
- **操控**：触屏点按、双击、长按拖动；实体/悬浮键盘输入；悬浮触摸板移动、左右键与按住拖动；独立切屏按钮；悬浮控件可拖动、贴边收纳、毛玻璃外观和自适应手机/平板布局。移除了双指滚动。
- **双端测速与码率**：支持双向链路测速、局域网与跨网分档 UDP 对比，以及自动 / 高清 / 极致 / 自定义 5–80 Mbps 等码率选择；使用窗口反馈与拥塞控制，不把单路 TCP 吞吐当作 UDP 上限。
- **更新与界面同步**：主机可提供签名校验的 Android 更新清单 `/android-latest` 和 `/install/app.apk`；Android 内检查更新、下载、校验后打开系统安装确认。样式、工具栏和文案资源可单独签名同步，涉及原生代码或权限的改动仍需安装新版 APK。运行中的新版本可通过替换主机旁文件的签名发布更新包生效，无需重打 EXE。
- **发现与后台**：支持局域网发现、自定义六位配对码、记住上次设备、连接期间阻止系统休眠，以及 Android 前台服务保活。

## 安全与更新边界

- Android 更新清单和 UI 资源都经过签名。主机在打包或运行时会校验清单签名、APK 签名证书和 SHA-256 摘要；损坏或降级的更新会被忽略并保留上一份有效包。安装 APK 仍需 Android 系统确认，不要求卸载旧版，但必须使用同一签名身份。
- **源码自建身份**：每个工作区首次构建会生成自己的 Android 签名密钥、UI 签名密钥和 `android/update-trust.json` 信任锚；主机只接受与自身身份匹配的更新。请离线备份 `android/keystore/`、该信任文件和 `deliver/lanloom-ui.json`。`TEST-ONLY` 自动构建使用一次性签名，不能用于跨构建升级，也不能与另一套 UI 文件混用。
- 发行包不包含 FFmpeg。公开源码的冻结版 EXE **不会捆绑或自动运行**任意下载的编码器；启用 H.264/HEVC 需由管理员把经验证的 FFmpeg 放入 `%ProgramFiles%\FFmpeg\bin\ffmpeg.exe`，缺少时使用 JPEG。开发源码运行时会查找 `.build/ffmpeg/ffmpeg.exe` 或 `PATH` 中的 FFmpeg。

## 安装

公开自动构建产物是 7 天有效的测试签名包，位于对应 Actions 运行页面；正式版见 [Releases](https://github.com/YESdontASKmeAgain-Engineer/Lanloom-Flow/releases/latest)。下载后使用 `Get-FileHash` 核对 `SHA256SUMS.txt`，不要把不同构建的 `lanloom-ui.json`、APK 和 EXE 混用；第三方声明在 `ThirdParty.zip`。

- Windows 主机需要 WebView2 Runtime（Windows 11 通常已自带）。EXE 未做商业代码签名，SmartScreen 可能提示。
- Android 支持 Android 8.0 (API 26) 及以上；当前内置组网原生库为 `arm64-v8a`（64 位 ARM）。
- 局域网发现使用 UDP 48765，连接使用 TCP 8765；内置组网由主机授权页选择设备并填写六位码。

## 从源码构建

仓库只包含源码、资源和测试，不附带正式签名密钥、预编译安装包或第三方运行库。以下命令在仓库根目录的 Windows PowerShell 中执行。

### 1. 准备环境

需要 Windows x64、Python 3.13、JDK 17、Android SDK Platform 35、Build Tools 35.0.0、**Go 1.27.4 或更新版本**、**Android NDK r30（至少含 r26 的 `aarch64-linux-android26-clang`）**，以及 PATH 中的 OpenSSL。Node.js 仅用于前端测试。

```powershell
py -3.13 -m venv .build/runtime
$py = '.\.build\runtime\Scripts\python.exe'
& $py -m pip install -r requirements.txt

# 按实际安装位置设置工具链环境变量
$env:ANDROID_JAVA_HOME = 'C:\Program Files\Eclipse Adoptium\jdk-17'
$env:ANDROID_SDK_ROOT  = 'C:\Users\you\AppData\Local\Android\Sdk'
$env:ANDROID_NDK_HOME  = 'C:\Users\you\AppData\Local\Android\Sdk\ndk\30.0.16248370'
```

`Go` 需在 `PATH` 中（或通过 `GO_EXE` 指定），也可从可信 HTTPS 来源（trusted HTTPS source）安装，并核对发布方提供的 hash 或签名。运行 `& $py scripts/dependencies.py` 自动下载并校验 JSON 和 WebView2；如需手动准备：

| 依赖 | 本地位置 |
| --- | --- |
| [org.json:json:20240303](https://repo.maven.apache.org/maven2/org/json/json/20240303/)（签名资源校验用） | `.build/android-test/json.jar` |
| [FFmpeg](https://ffmpeg.org/download.html)（可选，启用 NVENC/HEVC） | 源码运行：`.build/ffmpeg/ffmpeg.exe`；公开 EXE：`%ProgramFiles%\FFmpeg\bin\ffmpeg.exe` |
| [Microsoft.Web.WebView2](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49) 的 `.NET Framework` 版 `Microsoft.Web.WebView2.Core.dll`、`Microsoft.Web.WebView2.WinForms.dll` 和 x64 `WebView2Loader.dll` | 三个文件放入 `webview2/` |

### 2. 构建内置组网组件

```powershell
& $py mesh/build.py
```

脚本用 Go 编译 Windows 节点 `lanloom-node.exe` 和 Android `arm64-v8a` 共享库 `liblanloom.so`（16 KB 页对齐），并把 Go/Tailscale 及依赖模块的声明写入 `.build/mesh/NOTICE.txt`。首次运行会下载 `go.sum` 锁定的模块。可先运行 `go test ./...`（在 `mesh/` 目录）做本地虚拟网测试，不需要真实 Tailscale 账号。

### 3. 构建 Android 控制端

首次构建先生成**自己的** UI 签名密钥、公钥源文件和签名资源。只在新项目执行一次 `--init`；后续更新用 `& $py -m android.publish_ui`，不要再次初始化。

```powershell
& $py -m android.publish_ui --init
$secret = Read-Host 'APK signing password' -AsSecureString
try {
    $env:LANLOOM_KEYSTORE_PASSWORD = [Net.NetworkCredential]::new('', $secret).Password
    & $py android/build_apk.py
} finally {
    Remove-Item Env:LANLOOM_KEYSTORE_PASSWORD -ErrorAction SilentlyContinue
    $secret.Dispose()
}
```

首次构建会生成 Android 签名密钥、`android/app/src/main/java/com/lanloom/flow/UiTrust.java`、`android/update-trust.json`、`deliver/lanloom-ui.json`、`deliver/Lanloom Flow Android.apk` 与签名清单 `deliver/lanloom-android.json`。请离线备份 `android/keystore/`、口令、`UiTrust.java`、`update-trust.json` 和最新的 `lanloom-ui.json`，不要提交私钥。丢失签名身份会导致已装设备无法覆盖升级；不同签名的 APK 无法相互覆盖安装。脚本不会把口令写入仓库。

升级 `VERSION_CODE` / `VERSION_NAME` 时需同时修改 `android/build_apk.py` 和 `MainActivity.java` 中的版本常量；`publish_apk.py` 会拒绝同版本不同内容或降级发布。UI 私钥不随 APK 分发。

### 4. 构建 Windows 主机

```powershell
.\.build-host.cmd
```

`deliver/` 内应有 `Lanloom Flow.exe`、`Lanloom Flow Android.apk`、`lanloom-android.json` 和 `lanloom-ui.json`。EXE 内嵌构建时的 APK、更新清单/信任锚、UI、mesh 节点和 WebView2 资源，**不内嵌 FFmpeg**。开发时也可用 `& $py launch_host.py` 运行。

本机运行 `.build-host.cmd` 成功后，会为 `deliver/` 或与当前版本对应的交付目录同步桌面快捷方式的目标、图标和起始目录。首次修改前，原链接会备份到 `.build/shortcut-backups/`；与本项目无关或带自定义参数的快捷方式不会被覆盖。CI 和其他测试目录不会触发该步骤。手动运行 `create-desktop-shortcut.cmd` 使用默认 `deliver/` 目录。

## 检查与贡献

```powershell
node tests/test_ui.js
& $py -m pytest -q tests/test_build_entry.py tests/test_release.py tests/test_android_artifact.py tests/test_avc_stream.py tests/test_host.py tests/test_nearby.py tests/test_ui_sync.py tests/test_update_feed.py tests/test_mesh.py tests/test_tailguard.py tests/test_udpvideo.py tests/test_wanvideo.py tests/test_linktest.py tests/test_recovery.py tests/test_shortcut.py
# 打包后
& $py -m pytest -q tests/test_artifact.py
```

部分测试需要相应构建产物、JDK、Node.js 或 NVIDIA GPU（对应环境变量开启）。自动化工作流在 Windows 上构建 mesh 组件、测试签名 APK、打包 EXE 并运行测试；测试签名随每次运行变化，正式发布需由维护者在隔离环境使用正式身份构建，且不应上传私钥。反馈问题时请注明两端版本、系统、网络、屏幕分辨率、编码模式与复现步骤；提交日志或截屏前请移除配对码、设备地址和个人内容。

## 许可与第三方

本项目原创源码按 [MIT License](LICENSE) 开源。内置组网使用 Tailscale 的 `tsnet` 及 Go 依赖（适用其各自许可，声明随 APK 资源、EXE 旁的 `ThirdParty.zip` 和 `.build/mesh/NOTICE.txt` 提供）；WebView2、FFmpeg、Python 包等第三方组件同样适用各自许可，重新分发前请核对版本、编译选项及许可/源码提供要求。公开版不分发 FFmpeg 二进制。
