# Lanloom Flow

用 Android 手机或平板，通过局域网查看和操作自己的 Windows 电脑。支持触屏、实体键盘与触摸板，也可以在多台显示器之间切换。无需云端中转。

**Windows 主机 0.3.7 · Android 1.0.33 (34) · [MIT](LICENSE)**

> 仅在可信私有局域网内使用。画面、输入和文件通过 HTTP / WebSocket 传输，**不是 TLS 加密连接**。六位配对码不提供传输加密。请勿向公网映射端口，勿在公共 Wi-Fi 下使用。打包的 Windows 主机请求管理员权限，只允许自己信任的设备连接；使用后请退出主机。

[下载正式版](https://github.com/YESdontASKmeAgain-Engineer/Lanloom-Flow/releases/latest) · [自动构建记录](https://github.com/YESdontASKmeAgain-Engineer/Lanloom-Flow/actions/workflows/build.yml)

**公开版安装**：在 Releases 下载 Windows x64 EXE 和 Android APK，使用 `Get-FileHash` 对照 `SHA256SUMS.txt`。EXE 未做 Windows 代码签名，需要 WebView2 Runtime。APK 和 UI 已内嵌，单独的 `lanloom-ui.json` 可选。第三方声明及相关源码见 `ThirdParty.zip`。

**开启 H.264**：公开版不捆绑 FFmpeg。请从 [FFmpeg 推荐的下载渠道](https://ffmpeg.org/download.html) 获取支持 `ddagrab`、`h264_nvenc` 的 Windows x64 构建，验证来源后由管理员将其 `bin` 目录安装至 `%ProgramFiles%\FFmpeg\bin`，确认其中有 `ffmpeg.exe` 并重启主机。不要允许普通用户写入该目录。缺少编码器或硬件不兼容时使用 JPEG。

## 使用体验

- **画面**：兼容的 NVIDIA 显卡可通过 DXGI / D3D11 直采与 NVENC 硬编 H.264，Android 用 MediaCodec 解码。支持 JPEG 兼容模式。切屏时重新协商，在自动回退后有限次重试。
- **控制**：直接点按、双击与拖动，支持悬浮键盘、触摸板和当前位置左右键。悬浮控件可拖动、贴边收纳。
- **连接**：主机可在局域网发布发现信息，支持关闭发现或 MAC 共享。控制端标记上次连接的主机，也可以手动输入地址。
- **更新**：Android 可从主机获取新版 APK。签名的样式、工具栏和文案能独立同步；涉及解码、输入和权限的变更仍需安装新版 APK。

最高可设置 120 FPS，实际帧率受显示器刷新率、硬编解码能力、网络和系统调度影响。硬编码不是所有显卡、驱动和显示器组合都能用。

## 从源码构建

仓库仅包含源码、资源和测试，不附带发行密钥、预编译安装包或第三方运行库。以下命令在仓库根目录的 Windows PowerShell 执行。

### 1. 准备环境

使用 Windows x64、Python 3.13、JDK 17、Android SDK Platform 35 和 Build Tools 35.0.0。设置 `ANDROID_JAVA_HOME`、`ANDROID_SDK_ROOT` 指向对应目录，确保 OpenSSL 在 PATH 中。

```powershell
py -3.13 -m venv .build/runtime
$py = '.\.build\runtime\Scripts\python.exe'
& $py -m pip install -r requirements.txt
```

运行 `& $py scripts/dependencies.py` 自动下载并校验 JSON 和 WebView2。若手动准备，请从可信 HTTPS 来源（trusted HTTPS source）获取下列依赖，核对供应方提供的 hash 或签名后放到指定位置：

| 依赖 | 本地位置 |
| --- | --- |
| [org.json:json:20240303](https://repo.maven.apache.org/maven2/org/json/json/20240303/)（签名资源校验用） | `.build/android-test/json.jar` |
| [FFmpeg](https://ffmpeg.org/download.html)（可选，启用 NVENC） | 源码运行：`.build/ffmpeg/ffmpeg.exe`；公开 EXE：`%ProgramFiles%\FFmpeg\bin\ffmpeg.exe` |
| [Microsoft.Web.WebView2](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49) 的 .NET Framework 版 `Microsoft.Web.WebView2.Core.dll`、`Microsoft.Web.WebView2.WinForms.dll` 和 x64 `WebView2Loader.dll` | 三个文件直接放入 `webview2/` |

运行主机的电脑还需安装 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。

### 2. 构建 Android 控制端

首次构建先生成**自己的** UI 签名密钥、公钥源文件和签名资源。只在新项目执行一次 `--init`。后续更新用 `& $py -m android.publish_ui`，不要重新初始化。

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

首次构建会生成 Android 签名密钥。请妥善离线备份 `android/keystore/`、口令、生成的 `UiTrust.java` 和最新 `deliver/lanloom-ui.json`，不要提交私钥。不同签名的 APK 无法相互覆盖安装。UI 私钥不随 APK 分发。

### 3. 构建 Windows 主机

```powershell
.\.build-host.cmd
```

`deliver/` 内应有 `Lanloom Flow.exe`、`Lanloom Flow Android.apk` 和 `lanloom-ui.json`。EXE 内嵌构建时的 APK 和 UI 资源。开发时也可用 `& $py launch_host.py` 运行。

## 首次连接

1. 在有权操作的电脑上启动主机，只允许专用网络访问。默认连接端口为 TCP 8765，发现使用 UDP 48765。
2. 在同一可信网络的 Android 8.0 或以上设备安装自己构建的 APK，或扫描主机窗口中的安装二维码。
3. 选择发现的主机或输入主机显示的地址，再输入六位配对码。找不到设备时检查无线客户端隔离和防火墙设置。

## 自动构建与正式发布

推送到 `main`、提交 PR、推送 `v*` 标签或从 Actions 手动运行均可触发构建。流水线自动准备工具链、验证依赖、生成一次性签名、构建 Android 和 Windows、运行测试，再保存 7 天测试产物。`TEST-ONLY` 每次签名不同，不能作为正式升级包，也不要混用两种 UI 文件。工作流只读仓库，不保存或上传正式私钥。

正式版由维护者在可信本机单独构建。在全新工作区运行 `& $py scripts/dependencies.py`，放入正式签名的 APK 和匹配的 UI 文件至 `deliver/`，运行 `.\.build-host.cmd`，然后执行 `& $py -m pytest -q tests/test_artifact.py tests/test_android_artifact.py` 和 `& $py -m scripts.package --official`。脚本核验正式证书、版本、UI 签名以及 EXE 内嵌文件，输出到 `.build/official/`，不覆盖已有目录。将这五个文件附到对应提交的 GitHub Release 草稿，复核后发布；仅推送标签不会自动发布。

## 检查与贡献

```powershell
& $py -m pytest -q tests/test_build_entry.py tests/test_nearby.py tests/test_avc_stream.py tests/test_release.py
node tests/test_ui.js
```

部分测试需要相应的构建产物、JDK、Node.js 或 GPU。反馈问题时请注明两端版本、系统、屏幕分辨率、编码模式与复现步骤；提交日志或截屏前请移除配对码、设备地址和个人内容。

## 许可

本项目原创源码按 [MIT License](LICENSE) 开源。FFmpeg、WebView2、Python 包和其他第三方组件适用各自的许可；重新分发打包程序前，请核对所使用版本和编译选项对应的许可、声明及源码提供要求。
