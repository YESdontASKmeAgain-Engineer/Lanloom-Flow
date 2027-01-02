from __future__ import annotations

import asyncio
import base64
import io
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import ctypes
from dataclasses import dataclass, field
from pathlib import Path

from aiohttp import WSMsgType, web
from PIL import ImageGrab, Image
from pynput import keyboard, mouse

APP_NAME = 'Lanloom Flow'
VERSION = '0.5.4'
from update_feed import Feed, APK as UPDATE_APK
from wanvideo import Window as VideoWindow, Picture, is_idr
TASKBAR_APP_ID = 'Lanloom.Flow.Desktop'
AUTOSTART_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
PORT = int(os.environ.get('LANLOOM_PORT', '8765'))
LOG = logging.getLogger('lanloom')


def set_taskbar_identity() -> None:
    if os.name != 'nt' or not getattr(sys, 'frozen', False):
        return
    try:
        from win32com.shell import shell
        shell.SetCurrentProcessExplicitAppUserModelID(TASKBAR_APP_ID)
    except Exception:
        LOG.warning('Could not set process taskbar identity', exc_info=True)


def set_taskbar_window(hwnd: int, exe: str, *, clear: bool = False) -> None:
    """Set relaunch metadata before the ID. Never reference the onefile temp folder."""
    import pythoncom
    from win32com.propsys import propsys, pscon
    store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
    entries = (
        (pscon.PKEY_AppUserModel_RelaunchCommand, f'"{exe}"'),
        (pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, f'@{exe},-101'),
        (pscon.PKEY_AppUserModel_RelaunchIconResource, f'{exe},0'),
        (pscon.PKEY_AppUserModel_ID, TASKBAR_APP_ID),
    )
    for key, value in (reversed(entries) if clear else entries):
        prop = (propsys.PROPVARIANTType(None, pythoncom.VT_EMPTY) if clear else
                propsys.PROPVARIANTType(value, pythoncom.VT_LPWSTR))
        store.SetValue(key, prop)
    store.Commit()


def enable_dpi_awareness() -> None:
    """Make display enumeration and screen capture agree on physical pixels.

    On a mixed-DPI / scaled Windows desktop a DPI-unaware process reports logical
    monitor sizes from EnumDisplayMonitors while ImageGrab returns physical pixels.
    The mismatch crops the picture, shifts the pointer and blurs the image. Enabling
    Per-Monitor V2 keeps both sides on physical coordinates.
    """
    try:
        if hasattr(ctypes, 'windll'):
            if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def capture_jpeg(sct, monitor: dict, quality: int, resolution: int) -> bytes:
    """Grab one monitor via mss and encode it to JPEG.

    mss returns BGRA raw pixels; PIL reads them straight as BGRX, skipping a slow
    RGB round-trip. ``resolution`` is a longer-edge ceiling (0 = native resolution).
    """
    shot = sct.grab(monitor)
    image = Image.frombytes('RGB', (shot.width, shot.height), shot.raw, 'raw', 'BGRX')
    if resolution and max(image.size) > resolution:
        image.thumbnail((resolution, resolution), Image.Resampling.BILINEAR)
    output = io.BytesIO()
    image.save(output, 'JPEG', quality=quality, optimize=False, progressive=False)
    return output.getvalue()


def _mss_instance():
    """Create an mss capture handle, tolerating the 10.x ``MSS`` rename."""
    import mss
    return (getattr(mss, 'MSS', None) or mss.mss)()


def capture_gdi(monitor: dict, quality: int, resolution: int) -> bytes:
    # MSS keeps device contexts in thread-local storage. Open and grab on the same worker.
    with _mss_instance() as sct:
        return capture_jpeg(sct, monitor, quality, resolution)


def wg_backend_available() -> bool:
    """True when the GPU capture path (dxcam WGC + OpenCV) is importable."""
    try:
        import dxcam
        import cv2
        import numpy
        # OpenCV otherwise wakes all 16 workers per frame for color conversion
        # and resizing. Configure once before any capture threads start.
        if cv2.getNumThreads() > 2:
            cv2.setNumThreads(2)
        # dxcam loads these WinRT projections via importlib, which PyInstaller's
        # static analysis cannot see. Import them here so a one-file build bundles
        # the projection modules and their native components.
        import winrt.windows.graphics.capture
        import winrt.windows.graphics.capture.interop
        import winrt.windows.graphics.directx
        import winrt.windows.graphics.directx.direct3d11.interop
        import winrt.windows.foundation
        import winrt.windows.foundation.collections
        import winrt.windows.graphics
        return True
    except Exception:
        return False


_DXCAM_BACKEND = None


def dxcam_backend() -> str:
    """Pick the fastest dxcam capture backend once, then cache it.

    Prefers ``dxgi`` (Desktop Duplication) which is the low-latency GPU path once
    the laptop is set to discrete-GPU-only; falls back to ``winrt`` (Windows
    Graphics Capture) on Optimus/hybrid machines where DDA can't reach the display.
    """
    global _DXCAM_BACKEND
    if _DXCAM_BACKEND is None:
        try:
            import dxcam
            cam = dxcam.create(output_idx=0, backend='dxgi', output_color='BGR')
            try:
                cam.release()
            except Exception:
                pass
            _DXCAM_BACKEND = 'dxgi'
        except Exception:
            _DXCAM_BACKEND = 'winrt'
    return _DXCAM_BACKEND


def wg_encode_jpeg(frame_bgr, quality: int, resolution: int) -> bytes:
    """Encode a WGC BGR frame (numpy HxWx3) to JPEG, optionally downscaling.

    ``resolution`` is a longer-edge ceiling (0 = native). Uses OpenCV so the
    encode happens directly on the numpy frame without a Pillow round-trip.
    """
    import cv2
    h, w = frame_bgr.shape[:2]
    if resolution and max(h, w) > resolution:
        scale = resolution / max(h, w)
        frame_bgr = cv2.resize(
            frame_bgr, (max(1, int(w * scale)), max(1, int(h * scale))),
            interpolation=cv2.INTER_LINEAR)
    ok, buf = cv2.imencode('.jpg', frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok:
        raise RuntimeError('JPEG encode failed')
    return buf.tobytes()


def wg_capture_jpeg(cam, quality: int, resolution: int):
    """Grab one frame from a dxcam WGC camera and encode it to JPEG (or None)."""
    frame = cam.grab()
    if frame is None:
        return None
    return wg_encode_jpeg(frame, quality, resolution)


def ffmpeg_path() -> str | None:
    """Use an administrator-installed encoder for frozen public builds."""
    if getattr(sys, 'frozen', False):
        from win32com.shell import shell, shellcon
        root = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, 0, 0))
        exe = root / 'FFmpeg' / 'bin' / 'ffmpeg.exe'
        return str(exe) if exe.is_file() else None
    dev = Path(__file__).resolve().parent / '.build' / 'ffmpeg'
    if dev.exists():
        for candidate in dev.rglob('ffmpeg.exe'):
            return str(candidate)
    return shutil.which('ffmpeg')


def h264_available() -> bool:
    """True when an ffmpeg with the h264_nvenc encoder is available."""
    exe = ffmpeg_path()
    if not exe:
        return False
    try:
        out = subprocess.run([exe, '-hide_banner', '-encoders'], capture_output=True, text=True, timeout=15,
                             creationflags=0x08000000)
        return 'h264_nvenc' in (out.stdout or '')
    except Exception:
        return False


AVC_STREAM = 'h264-au1'  # 1 WS binary message = 1 complete Annex-B access unit
NAL_PREFIX = b'\x00\x00\x00\x01'


def _avc_units(data, length_size, count=None):
    pos = 0
    units = []
    while pos < len(data) and (count is None or len(units) < count):
        end = pos + length_size
        length = int.from_bytes(data[pos:end], 'big')
        if not length or end + length > len(data):
            raise ValueError('Truncated AVC NAL unit')
        units.append(NAL_PREFIX + data[end:end + length])
        pos = end + length
    if not units or (count is not None and len(units) != count):
        raise ValueError('Incomplete AVC record')
    return units, pos


def hevc_key(frame):
    pos = frame.find(NAL_PREFIX)
    while pos >= 0 and pos+5 < len(frame):
        kind = (frame[pos+4] >> 1) & 63
        if kind < 32:
            return kind in (16,17,18,19,20,21)
        pos = frame.find(NAL_PREFIX,pos+5)
    return False


def hevc_config(record):
    if len(record)<23 or record[0]!=1:
        raise ValueError('Invalid HEVC configuration')
    pos, sets = 23, {}
    for _ in range(record[22]):
        if pos+3>len(record):raise ValueError('Short HEVC array')
        kind = record[pos]&63
        n = int.from_bytes(record[pos+1:pos+3],'big');pos+=3
        if not n:continue
        units, used = _avc_units(record[pos:],2,n);pos+=used
        if any(len(u)<6 or (u[4]>>1)&63!=kind for u in units):raise ValueError('HEVC array type')
        sets[kind]=b''.join(units)
    if not {32,33,34}<=sets.keys():raise ValueError('Missing VPS/SPS/PPS')
    return (sets[32]+sets[33]+sets[34],b''), 1+(record[21]&3)


def avc_packets(pipe,hevc=False):
    """FLV is only a length envelope on the local pipe, never sent to Android.

    A raw pipe read can split a slice or contain several pictures. An AVC FLV
    tag carries exactly one picture, even on a static desktop with no next AUD.
    """
    def exact(n):
        block = pipe.read(n)
        if len(block) != n:
            raise EOFError('Encoder closed during an FLV record')
        return block

    header = exact(9)
    if header[:4] != b'FLV\x01' or int.from_bytes(header[5:9], 'big') != 9:
        raise ValueError('Invalid FLV header')
    exact(4)
    config = None
    length_size = 0
    while True:
        tag = pipe.read(11)
        if not tag:
            return
        if len(tag) != 11:
            raise EOFError('Truncated FLV header')
        size = int.from_bytes(tag[1:4], 'big')
        body = exact(size)
        if int.from_bytes(exact(4), 'big') != size + 11:
            raise ValueError('Invalid FLV size')
        if tag[0] != 9:
            continue
        if hevc:
            if size<5 or not body[0]&128 or body[1:5]!=b'hvc1':
                raise ValueError('Expected HEVC video')
            kind=body[0]&15
            if kind==0:
                config,length_size=hevc_config(body[5:])
            elif kind in (1,3):
                if not length_size:raise ValueError('Missing HEVC configuration')
                units,_=_avc_units(body[8 if kind==1 else 5:],length_size)
                picture=b''.join(units)
                if config and not hevc_key(picture):continue
                yield config,picture
                config=None
            elif kind==2:return
            continue
        if size < 5 or body[0] & 15 != 7:
            raise ValueError('Expected AVC video')
        if body[1] == 0:
            record = body[5:]
            if len(record) < 7 or record[0] != 1:
                raise ValueError('Invalid AVC configuration')
            length_size = 1 + (record[4] & 3)
            sps, used = _avc_units(record[6:], 2, record[5] & 31)
            pos = 6 + used
            pps, _ = _avc_units(record[pos + 1:], 2, record[pos])
            if sps[0][4] & 31 != 7 or pps[0][4] & 31 != 8:
                raise ValueError('Missing H.264 parameter sets')
            config = (b''.join(sps), b''.join(pps))
        elif body[1] == 1:
            if not length_size:
                raise ValueError('Missing AVC configuration')
            units, _ = _avc_units(body[5:], length_size)
            if config and not any(unit[4] & 31 == 5 for unit in units):
                continue  # never start a decoder on an inter frame
            yield config, b''.join(units)
            config = None
        elif body[1] == 2:
            return


def direct_output(monitor: dict) -> int | None:
    """Match the selected Windows monitor to the DXGI output on the default adapter."""
    if os.name != 'nt' or 'left' not in monitor or 'top' not in monitor:
        return None
    try:
        from dxcam.util.io import enum_dxgi_adapters, enum_dxgi_outputs
        from dxcam.core.output import Output
        adapters = enum_dxgi_adapters()
        if adapters:
            for idx, ptr in enumerate(enum_dxgi_outputs(adapters[0])):
                output = Output(ptr)
                pos = output.desc.DesktopCoordinates
                if (output.attached_to_desktop and output.rotation_angle == 0
                        and (pos.left, pos.top) == (monitor['left'], monitor['top'])
                        and output.resolution == (monitor['width'], monitor['height'])):
                    return idx
    except Exception as exc:
        LOG.warning('DXGI display match failed: %s', exc)
    return None


def avc_dimensions(width: int, height: int, setting: int) -> tuple[int, int]:
    # The controller labels its profiles 1080p / 2K / 4K. Use the corresponding
    # long edge; preserve the source aspect ratio (including 16:10) and never upscale.
    limit = {1080: 1920, 1440: 2560, 2160: 3840}.get(setting, max(width, height))
    scale = min(1.0, limit / max(width, height))
    return max(2, int(width * scale) & ~1), max(2, int(height * scale) & ~1)


class H264Encoder:
    """D3D11 desktop texture -> NVENC; retain raw input for non-DDA desktops."""

    def __init__(self, width: int, height: int, fps: int = 60, bitrate: int = 55_000_000,
                 *, output_idx: int | None = None, resize: bool = False, quality: int = 80, hevc: bool = False,
                 remote: bool = False):
        self.hevc=hevc
        exe = ffmpeg_path()
        if not exe:
            raise RuntimeError('ffmpeg not found')
        self.width = width
        self.height = height
        fps = max(1, min(120, int(fps)))
        args = [exe, '-hide_banner', '-loglevel', 'error', '-nostdin',
                '-filter_threads', '2', '-filter_complex_threads', '1']
        if output_idx is not None:
            source = f'ddagrab=output_idx={int(output_idx)}:framerate={fps}:draw_mouse=1:dup_frames=1'
            self.pipeline = 'D3D11-NVENC'
            if resize:
                # This build cannot allocate scale_d3d11 textures on some laptop drivers.
                # Only the downscaled tier requires a CPU transfer; keep it inside FFmpeg.
                source += f',hwdownload,format=bgra,scale={width}:{height}:flags=bilinear,format=nv12'
                self.pipeline = 'DDA-scaled-NVENC'
            args += ['-filter_complex', source, '-fps_mode', 'passthrough']
        else:
            self.pipeline = 'raw-pipe-NVENC'
            args += ['-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{width}x{height}',
                     '-framerate', str(fps), '-i', 'pipe:0', '-pix_fmt', 'nv12']
        cq = max(15, min(28, round(18 + (80 - quality) / 4)))
        wan = remote or bitrate != 55_000_000
        peak = int(bitrate*1.2) if wan else 90_000_000
        # WAN: improve detail per bit, keeping zero lookahead and no B-frames.
        rc = (['-rc', 'vbr', '-strict_gop', '1', '-rc-lookahead', '0',
               '-multipass', 'qres', '-spatial-aq', '0'] if wan
              else ['-rc', 'vbr', '-cq', str(cq)])
        args += ['-an', '-c:v', 'hevc_nvenc' if hevc else 'h264_nvenc', '-preset', 'p4' if wan else 'p1', '-tune', 'ull',
                 '-profile:v', 'main' if hevc else 'high', '-zerolatency', '1', '-delay', '0', '-bf', '0',
                 *rc, '-b:v', str(bitrate), '-maxrate', str(peak),
                 '-bufsize', str(max(150_000 if wan else 2_000_000, peak * (5 if wan else 3) // fps)),
                 '-g', str(max(1, fps // 2) if wan else fps),
                 '-flush_packets', '1', '-flvflags', 'no_duration_filesize', '-f', 'flv', 'pipe:1']
        self.proc = subprocess.Popen(
            args, stdin=subprocess.DEVNULL if output_idx is not None else subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self._closed = False
        threading.Thread(target=self._read_errors, name='lanloom-avc-errors', daemon=True).start()

    def _read_errors(self):
        with self.proc.stderr as errors:
            for line in errors:
                if not self._closed:
                    LOG.warning('NVENC: %s', line.decode('utf-8', 'replace').strip()[:320])

    def feed(self, frame_bgr) -> None:
        if frame_bgr.shape != (self.height, self.width, 3):
            raise ValueError('Capture size changed')
        raw = memoryview(frame_bgr) if frame_bgr.flags.c_contiguous else frame_bgr.tobytes()
        self.proc.stdin.write(raw)
        self.proc.stdin.flush()

    def packets(self):
        yield from avc_packets(self.proc.stdout,self.hevc)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=1)
        for pipe in (self.proc.stdin, self.proc.stdout):
            if pipe is None:
                continue
            try:
                pipe.close()
            except OSError:
                pass


def encode_raw(raw_bgra: bytes, width: int, height: int, quality: int, resolution: int) -> bytes:
    """Encode already-captured BGRA pixels to JPEG (used by the streaming pipeline)."""
    image = Image.frombytes('RGB', (width, height), raw_bgra, 'raw', 'BGRX')
    if resolution and max(image.size) > resolution:
        image.thumbnail((resolution, resolution), Image.Resampling.BILINEAR)
    output = io.BytesIO()
    image.save(output, 'JPEG', quality=quality, optimize=False, progressive=False)
    return output.getvalue()


def configure_logging() -> None:
    """Write a bounded local diagnostics log instead of relying on a hidden console."""
    try:
        external_path = os.environ.get('LANLOOM_LOG_FILE', '')
        folder = Path(os.environ.get('APPDATA', str(Path.home()))) / 'LanloomFlow'
        folder.mkdir(parents=True, exist_ok=True)
        log_path = Path(external_path) if external_path else folder / 'host.log'
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(log_path, maxBytes=512 * 1024,
                                      backupCount=2, encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(threadName)s %(message)s'))
        LOG.setLevel(logging.INFO)
        external_log = os.environ.get('LANLOOM_LOG_FILE', '')
        if external_log:
            try:
                handler.close()
                handler = RotatingFileHandler(external_log, maxBytes=512 * 1024, backupCount=2, encoding='utf-8')
            except OSError:
                pass
        LOG.addHandler(handler)
        logging.getLogger('asyncio').setLevel(logging.DEBUG)
        LOG.info('Starting Lanloom Flow %s; local port %s.', VERSION, PORT)
    except Exception:
        LOG.addHandler(logging.NullHandler())


def resource_path(relative: str) -> Path:
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
    return base / relative


HTML_PATH = resource_path('web/index.html')
APK_BUNDLED = 'apk/Lanloom Flow Android.apk'
# The bundled and hot-published APKs use the same authenticated release format.
FEED = Feed()

def update_dir():
    if getattr(sys,'frozen',False):return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent/os.environ.get('LANLOOM_DELIVERY','deliver')

def android_release():
    path=apk_path()
    return FEED.current(path,update_dir()/UPDATE_APK) if path else None


def ui_path() -> Path:
    sidecar = update_dir() / 'lanloom-ui.json'
    return sidecar if sidecar.exists() else resource_path('ui/lanloom-ui.json')


def apk_path() -> Path | None:
    """Locate the Android controller APK: bundled inside the EXE first, then project folders."""
    base = Path(__file__).resolve().parent
    for candidate in (
        resource_path(APK_BUNDLED),
        update_dir() / UPDATE_APK,
        base / 'android' / 'dist' / UPDATE_APK,
    ):
        try:
            if candidate.is_file() and candidate.stat().st_size > 20_000:
                return candidate
        except OSError:
            continue
    return None


def qr_svg(data: str, box: int = 8, border: int = 2) -> str:
    """Render a compact self-contained SVG QR code for the install URL ('' if unavailable)."""
    if not data:
        return ''
    try:
        import qrcode
        code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=border, box_size=1)
        code.add_data(data)
        code.make(fit=True)
        matrix = code.get_matrix()
    except Exception:
        LOG.warning('Could not generate the install QR code.', exc_info=True)
        return ''
    modules = len(matrix)
    dim = modules * box
    segments: list[str] = []
    for y, row in enumerate(matrix):
        x = 0
        while x < modules:
            if row[x]:
                start = x
                while x < modules and row[x]:
                    x += 1
                width = (x - start) * box
                segments.append(f'M{start * box},{y * box}h{width}v{box}h-{width}z')
            else:
                x += 1
    path_data = ''.join(segments)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" width="{dim}" height="{dim}" '
            f'shape-rendering="crispEdges" role="img" aria-label="Install QR code">'
            f'<rect width="{dim}" height="{dim}" fill="#ffffff"/>'
            f'<path fill="#0b0e14" d="{path_data}"/></svg>')


INSTALL_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Lanloom Flow · 安装控制端</title>
<style>
:root{color-scheme:light dark;--bg:#f2f4fa;--card:#ffffffd9;--ink:#1b1e26;--muted:#6b7280;--line:#e3e7f0;--accent:#5b74f0}
@media(prefers-color-scheme:dark){:root{--bg:#0f1219;--card:#1a2030e6;--ink:#f2f4fa;--muted:#9aa3b6;--line:#2a3346;--accent:#8ea2ff}}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei","PingFang SC",sans-serif;color:var(--ink);background:radial-gradient(ellipse at 12% 0%,rgba(114,140,248,.22),transparent 42%),radial-gradient(ellipse at 95% 30%,rgba(85,206,185,.18),transparent 40%),var(--bg);display:flex;justify-content:center;padding:26px 16px}
main{width:100%;max-width:560px}
.brand{display:flex;align-items:center;gap:10px;margin-bottom:16px}
.logo{width:40px;height:40px;border-radius:13px;background:linear-gradient(135deg,#728cf8,#55ceb9);color:#fff;font-weight:800;font-size:20px;display:grid;place-items:center;box-shadow:0 8px 18px rgba(90,110,230,.28)}
.brand b{font-size:16px;letter-spacing:-.2px}
.brand small{display:block;color:var(--muted);font-weight:500;font-size:10px;letter-spacing:.12em}
.lang{margin-left:auto;background:var(--card);border:1px solid var(--line);border-radius:999px;padding:7px 13px;color:var(--ink);font-size:12px;cursor:pointer}
.card{background:var(--card);border:1px solid var(--line);border-radius:26px;padding:24px 22px;box-shadow:0 18px 40px rgba(30,40,90,.10)}
h1{margin:0 0 8px;font-size:23px;letter-spacing:-.4px;line-height:1.25}
.sub{margin:0;color:var(--muted);font-size:13px;line-height:1.6}
.addr{display:flex;align-items:baseline;gap:8px;margin:18px 0 16px;font-size:13px}
.addr span{color:var(--muted);font-size:12px}
.addr strong{font-size:21px;letter-spacing:.2px}
.btn{display:block;width:100%;text-align:center;text-decoration:none;border-radius:16px;padding:14px 16px;font-size:15px;font-weight:700;margin-top:10px}
.primary{color:#fff;background:linear-gradient(120deg,#728cf8,#55ceb9);box-shadow:0 10px 22px rgba(90,110,230,.28)}
.ghost{color:var(--ink);background:transparent;border:1px solid var(--line);font-weight:600}
.meta{margin:10px 0 0;text-align:center;color:var(--muted);font-size:11px}
.meta:empty{display:none}
.warn{margin:14px 0 0;padding:10px 12px;border-radius:12px;background:rgba(244,174,72,.16);color:#8f5710;font-size:12px;line-height:1.6}
@media(prefers-color-scheme:dark){.warn{color:#f3c680}}
.steps{margin:18px 0 0;padding:16px 0 0;border-top:1px solid var(--line);display:grid;gap:10px}
.step{display:flex;gap:10px;font-size:12.5px;line-height:1.55;color:var(--muted)}
.step b{flex:none;width:22px;height:22px;border-radius:8px;background:rgba(114,140,248,.16);color:var(--accent);display:grid;place-items:center;font-size:11px}
.foot{margin:14px 2px 0;text-align:center;color:var(--muted);font-size:11px}
</style>
</head>
<body>
<main>
<div class="brand"><div class="logo">L</div><div><b>Lanloom Flow</b><small>LOCAL DESKTOP</small></div><button class="lang" id="lang" type="button">EN</button></div>
<section class="card">
<h1 data-i="title">安装 Lanloom Flow 控制端</h1>
<p class="sub" data-i="sub">与电脑连同一路由器，扫码下载安装或连接更新。</p>
<div class="addr"><span data-i="addr">电脑地址</span><strong>__HOST__</strong></div>
__APK_ACTION__
<p class="meta">__APK_META__</p>
<a class="btn ghost" href="/" data-i="web">不安装，直接用浏览器控制 →</a>
<div class="steps">
<div class="step"><b>1</b><span data-i="s1">点上方按钮下载并安装 APK；系统提示“未知来源”时选择允许。</span></div>
<div class="step"><b>2</b><span data-i="s2">打开 Lanloom Flow 应用，填入上面的电脑地址，再填入电脑主机页显示的六位配对码。</span></div>
<div class="step"><b>3</b><span data-i="s3">如果微信 / QQ 里点下载没有反应，请点右上角选择“在浏览器打开”后再下载。</span></div>
</div>
</section>
<p class="foot" data-i="foot">仅限同一局域网使用 · 配对码只在电脑上，不经过云端</p>
</main>
<script>
(()=>{const dict={
zh:{title:'安装 Lanloom Flow 控制端',sub:'与电脑连同一路由器，扫码下载安装或连接更新。',addr:'电脑地址',download:'下载 Android 安装包',web:'不安装，直接用浏览器控制 →',s1:'点上方按钮下载并安装 APK；系统提示“未知来源”时选择允许。',s2:'打开 Lanloom Flow 应用，填入上面的电脑地址，再填入电脑主机页显示的六位配对码。',s3:'如果微信 / QQ 里点下载没有反应，请点右上角选择“在浏览器打开”后再下载。',foot:'仅限同一局域网使用 · 配对码只在电脑上，不经过云端',missing:'安装包没有随程序打包：请把 deliver 里的 APK 放到程序旁边或重新构建 EXE。'},
en:{title:'Install the Lanloom Flow controller',sub:'On the same router as this PC, scan the QR code to download the app or connect.',addr:'Computer address',download:'Download Android APK',web:'No install: open in the browser →',s1:'Tap the button above to download and install the APK; allow "unknown sources" when asked.',s2:'Open Lanloom Flow, enter the computer address above and the six-digit code shown on the PC.',s3:'If WeChat / QQ does not start the download, open this page in your system browser instead.',foot:'Local network only · the pairing code stays on the PC and never goes to a cloud',missing:'The APK was not bundled with this build. Put the APK from deliver next to the program or rebuild the EXE.'}};
let lang='zh';try{lang=localStorage.getItem('lanloom-install-lang')||((navigator.language||'zh').toLowerCase().startsWith('zh')?'zh':'en')}catch(e){}
const render=()=>{document.documentElement.lang=lang==='zh'?'zh-CN':'en';document.querySelectorAll('[data-i]').forEach(el=>{const k=el.dataset.i;if(dict[lang][k])el.textContent=dict[lang][k]});document.getElementById('lang').textContent=lang==='zh'?'EN':'中'};
document.getElementById('lang').onclick=()=>{lang=lang==='zh'?'en':'zh';try{localStorage.setItem('lanloom-install-lang',lang)}catch(e){}render()};render();})();
</script>
</body>
</html>
"""


@dataclass
class Settings:
    pin: str
    sleep_guard: bool = True
    autostart: bool = False
    device_id: str = field(default_factory=lambda: secrets.token_hex(12))
    discovery: bool = True
    share_mac: bool = False


def valid_pin(pin) -> bool:
    return isinstance(pin, str) and len(pin) == 6 and pin.isascii() and pin.isdigit()


def identity_path() -> Path:
    folder = Path(os.environ.get('APPDATA', str(Path.home()))) / 'LanloomFlow'
    folder.mkdir(parents=True, exist_ok=True)
    return folder / 'settings.json'


def read_settings() -> Settings:
    path = identity_path()
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        pin = str(data.get('pin', ''))
        if not valid_pin(pin):
            raise ValueError
        settings = Settings(pin, bool(data.get('sleep_guard', True)), bool(data.get('autostart', False)),
                            discovery=data.get('discovery', True) is True, share_mac=data.get('share_mac') is True)
        device_id = data.get('device_id')
        if isinstance(device_id, str) and len(device_id) == 24 and all(c in '0123456789abcdef' for c in device_id):
            settings.device_id = device_id
            return settings
    except (FileNotFoundError, ValueError, TypeError, AttributeError):
        settings = Settings(f'{secrets.randbelow(1_000_000):06d}')
    # Migrate pre-discovery settings without changing a valid user PIN.
    save_settings(settings)
    return settings


def save_settings(s: Settings) -> None:
    target = identity_path()
    temp = target.with_suffix('.tmp')
    temp.write_text(json.dumps({'pin': s.pin, 'sleep_guard': s.sleep_guard, 'autostart': s.autostart,
                                'device_id': s.device_id, 'discovery': s.discovery, 'share_mac': s.share_mac}),
                    encoding='utf-8')
    os.replace(temp, target)


def autostart_command(executable: str | None = None, script: str | None = None,
                      frozen: bool | None = None) -> str:
    """Quote the actual frozen EXE (not PyInstaller's temporary _MEIPASS folder)."""
    if frozen is None:
        frozen = bool(getattr(sys, 'frozen', False))
    exe = executable or sys.executable
    if frozen:
        return f'"{exe}"'
    target = script or str(Path(__file__).resolve())
    return f'"{exe}" "{target}"'


def startup_disabled() -> bool:
    if os.name != 'nt':
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run') as key:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
        return isinstance(value, bytes) and value[:1] in (b'\x03', b'\x07')
    except FileNotFoundError:
        return False


def login_command() -> str:
    return autostart_command() + ' --login'


def autostart_is_enabled() -> bool:
    if os.name != 'nt':
        return False
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY)
        try:
            command, kind = winreg.QueryValueEx(key, APP_NAME)
            if kind != winreg.REG_SZ or os.path.normcase(command) not in (os.path.normcase(login_command()), os.path.normcase(autostart_command())):
                return False
            return not startup_disabled()
        finally:
            winreg.CloseKey(key)
    except FileNotFoundError:
        return False
    except OSError:
        LOG.warning('Unable to read Windows auto-start entry.', exc_info=True)
        return False


def set_autostart_enabled(enabled: bool, command: str | None = None) -> None:
    if os.name != 'nt':
        raise OSError('Windows automatic startup is only supported on Windows.')
    import winreg
    key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_SET_VALUE)
    try:
        if enabled:
            if startup_disabled():
                raise OSError('请在任务管理器 → 启动应用中启用 Lanloom Flow / Enable Lanloom Flow in Startup apps')
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command or login_command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
    finally:
        winreg.CloseKey(key)


def sync_autostart(settings: Settings) -> None:
    if os.name != 'nt':
        return
    registered = autostart_is_enabled()
    if settings.autostart != registered:
        settings.autostart = registered
        try:
            save_settings(settings)
        except OSError:
            LOG.warning('Unable to save synchronized auto-start preference.', exc_info=True)


_VIRTUAL_HINTS = (
    'hyper-v', 'vethernet', 'virtual', 'vmware', 'virtualbox', 'vbox', 'bluetooth', '蓝牙',
    'loopback', '环回', 'wsl', 'tailscale', 'zerotier', 'tap-windows', 'wireguard', 'npcap',
    'wan miniport', 'pseudo', 'hamachi', 'radmin', 'openvpn', 'wi-fi direct', 'wifi direct',
    '本地连接*', 'tunnel', '隧道', 'vpn', 'kernel debug', 'sangfor', 'easyconnect',
)
_TETHER_HINTS = ('remote ndis', 'internet sharing device', '共享设备', 'usb tether', 'tethering', '网络共享')


def _windows_lan_adapters() -> list[dict]:
    """Enumerate up IPv4 adapters with their friendly name, description and type.

    Windows machines frequently carry Hyper-V/WSL switches and USB-tethering NICs next
    to the real Wi-Fi/Ethernet card.  Taking the first private address would advertise
    a Hyper-V switch that tablets can never reach, so the adapter list is inspected
    through GetAdaptersAddresses instead of trusting getaddrinfo() ordering.
    """
    if os.name != 'nt':
        return []
    from ctypes import wintypes

    class socket_address(ctypes.Structure):
        _fields_ = [('lpSockaddr', ctypes.c_void_p), ('iSockaddrLength', ctypes.c_int)]

    class unicast(ctypes.Structure):
        pass

    unicast._fields_ = [
        ('Length', wintypes.ULONG), ('Flags', wintypes.DWORD),
        ('Next', ctypes.POINTER(unicast)), ('Address', socket_address),
        ('PrefixOrigin', ctypes.c_int), ('SuffixOrigin', ctypes.c_int),
        ('DadState', ctypes.c_int), ('ValidLifetime', wintypes.ULONG),
        ('PreferredLifetime', wintypes.ULONG), ('LeaseLifetime', wintypes.ULONG),
        ('OnLinkPrefixLength', ctypes.c_ubyte),
    ]

    class adapter(ctypes.Structure):
        pass

    # IP_ADAPTER_ADDRESSES_LH (x64 and x86 share these field offsets for the part read here).
    adapter._fields_ = [
        ('Length', wintypes.ULONG), ('IfIndex', wintypes.DWORD),
        ('Next', ctypes.POINTER(adapter)), ('AdapterName', ctypes.c_char_p),
        ('FirstUnicastAddress', ctypes.POINTER(unicast)),
        ('FirstAnycastAddress', ctypes.c_void_p), ('FirstMulticastAddress', ctypes.c_void_p),
        ('FirstDnsServerAddress', ctypes.c_void_p), ('DnsSuffix', wintypes.LPWSTR),
        ('Description', wintypes.LPWSTR), ('FriendlyName', wintypes.LPWSTR),
        ('PhysicalAddress', ctypes.c_ubyte * 8), ('PhysicalAddressLength', wintypes.ULONG),
        ('Flags', wintypes.ULONG), ('Mtu', wintypes.ULONG),
        ('IfType', wintypes.DWORD), ('OperStatus', ctypes.c_int),
    ]

    class sockaddr_in(ctypes.Structure):
        _fields_ = [('sin_family', ctypes.c_ushort), ('sin_port', ctypes.c_ushort),
                    ('sin_addr', ctypes.c_ubyte * 4), ('sin_zero', ctypes.c_ubyte * 8)]

    try:
        get_adapters = ctypes.WinDLL('iphlpapi').GetAdaptersAddresses
        get_adapters.argtypes = [wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p,
                                 ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG)]
        get_adapters.restype = wintypes.ULONG
        # AF_INET; skip anycast, multicast and DNS server addresses.
        size = wintypes.ULONG(0)
        buffer = None
        for _ in range(4):
            buffer = ctypes.create_string_buffer(max(size.value, 16 * 1024))
            result = get_adapters(2, 0x2 | 0x4 | 0x8, None, buffer, ctypes.byref(size))
            if result == 0:
                break
            if result != 111:  # ERROR_BUFFER_OVERFLOW
                return []
        else:
            return []
    except (OSError, AttributeError):
        return []

    result_adapters: list[dict] = []
    node = ctypes.cast(buffer, ctypes.POINTER(adapter))
    while node:
        item = node.contents
        # IfOperStatusUp only; disconnected adapters never can be reached.
        if item.OperStatus == 1:
            name = item.FriendlyName or ''
            description = item.Description or ''
            lowered = f'{name} {description}'.lower()
            if any(hint in lowered for hint in _TETHER_HINTS):
                kind = 'tether'
            elif any(hint in lowered for hint in _VIRTUAL_HINTS):
                kind = 'virtual'
            else:
                kind = 'physical'
            unicast_node = item.FirstUnicastAddress
            while unicast_node:
                entry = unicast_node.contents
                if entry.Address.lpSockaddr and entry.Address.iSockaddrLength >= 8:
                    sockaddr = ctypes.cast(entry.Address.lpSockaddr, ctypes.POINTER(sockaddr_in)).contents
                    if sockaddr.sin_family == 2:
                        ip = socket.inet_ntoa(bytes(sockaddr.sin_addr))
                        try:
                            address = ipaddress.ip_address(ip)
                        except ValueError:
                            address = None
                        if address is not None and not address.is_loopback and not address.is_link_local:
                            result_adapters.append({
                                'name': name, 'description': description, 'ip': ip,
                                'prefix': max(1, min(32, int(entry.OnLinkPrefixLength) or 24)),
                                'kind': kind, 'wireless': item.IfType == 71,  # IEEE 802.11
                                'ethernet': item.IfType == 6,
                                'mac': (bytes(item.PhysicalAddress[:6]).hex(':').upper()
                                        if item.PhysicalAddressLength == 6 and any(item.PhysicalAddress[:6]) else ''),
                            })
                unicast_node = entry.Next
        node = item.Next
    return result_adapters


def _default_route_ip() -> str:
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return ''
    try:
        probe.connect(('192.0.2.1', 9))
        ip = probe.getsockname()[0]
        return ip if ip and not ip.startswith('127.') else ''
    except OSError:
        return ''
    finally:
        probe.close()


def rank_lan_adapters(adapters: list[dict], default_ip: str = '') -> dict:
    """Order real LAN adapters first and report adapters that hijack the same subnet.

    A USB-tethered phone picking the same 192.168.x.0/24 subnet as the home Wi-Fi gets
    a lower route metric, so Windows sends replies to tablets out of the phone link.
    The chosen address stays the Wi-Fi one, but the conflict is surfaced for the UI.
    """
    if not adapters:
        return {'addresses': [], 'conflicts': []}
    order = {'physical': 0, 'tether': 1, 'virtual': 2}
    ordered = sorted(adapters, key=lambda item: (
        order.get(item.get('kind', ''), 3),
        0 if default_ip and item.get('ip') == default_ip else 1,
        0 if item.get('wireless') else (1 if item.get('ethernet') else 2),
        item.get('ip', ''),
    ))
    addresses: list[str] = []
    for item in ordered:
        ip = item.get('ip', '')
        if ip and ip not in addresses:
            addresses.append(ip)
    primary = ordered[0]
    conflicts: list[dict] = []
    try:
        primary_net = ipaddress.ip_network(f"{primary['ip']}/{int(primary.get('prefix', 24))}", strict=False)
    except (KeyError, ValueError):
        primary_net = None
    if primary_net is not None:
        for item in ordered[1:]:
            ip = item.get('ip', '')
            if not ip or ip == primary.get('ip') or item.get('name') == primary.get('name'):
                continue
            try:
                other_net = ipaddress.ip_network(f"{ip}/{int(item.get('prefix', 24))}", strict=False)
            except ValueError:
                continue
            if primary_net.overlaps(other_net):
                conflicts.append({
                    'kind': item.get('kind', 'virtual'), 'adapter': item.get('name') or item.get('description', ''),
                    'address': ip, 'subnet': str(primary_net),
                })
    return {'addresses': addresses, 'conflicts': conflicts}


def _fallback_lan_addresses() -> list[str]:
    result: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if addr.version == 4 and not addr.is_loopback and not addr.is_link_local and addr.is_private:
                result.add(ip)
    except OSError:
        pass
    default = _default_route_ip()
    if default:
        result.discard(default)
        return [default, *sorted(result)]
    return sorted(result)


def lan_status() -> dict:
    adapters = _windows_lan_adapters()
    if adapters:
        return rank_lan_adapters(adapters, _default_route_ip())
    return {'addresses': _fallback_lan_addresses(), 'conflicts': []}


def local_addresses() -> list[str]:
    return lan_status()['addresses']


DISCOVERY_PORT = 48765
PRIVATE_LANS = tuple(ipaddress.ip_network(net) for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


def announcements(settings: Settings, name: str, port: int, adapters: list[dict]):
    """Only self-advertise this application, once per eligible local subnet."""
    if not settings.discovery or not 1 <= port <= 65535:
        return
    sent = set()
    for nic in adapters:
        if nic.get('kind') not in ('physical', 'tether') or not (nic.get('wireless') or nic.get('ethernet')):
            continue
        try:
            ip = ipaddress.IPv4Address(nic['ip'])
            net = ipaddress.IPv4Network((ip, int(nic['prefix'])), strict=False)
        except (KeyError, TypeError, ValueError):
            continue
        if (net in sent or net.prefixlen > 30 or not any(net.subnet_of(lan) for lan in PRIVATE_LANS)
                or ip in (net.network_address, net.broadcast_address)):
            continue
        sent.add(net)
        body = {'service': 'lanloom-flow/1', 'id': settings.device_id, 'name': name[:64], 'port': port}
        if settings.share_mac and nic.get('mac'):
            body['mac'] = nic['mac']
        payload = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if len(payload) <= 512:
            yield str(ip), (str(net.broadcast_address), DISCOVERY_PORT), payload


def announce_once(settings: Settings, name: str, port: int) -> None:
    if not settings.discovery:
        return
    for ip, destination, payload in announcements(settings, name, port, _windows_lan_adapters()):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as signal:
                signal.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                signal.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
                signal.settimeout(0.25)
                signal.bind((ip, 0))
                if settings.discovery:
                    signal.sendto(payload, destination)
        except OSError as exc:
            LOG.debug('LAN announcement unavailable: %s', exc)


class HostServer:
    def __init__(self, settings: Settings, port: int | None = None):
        self.settings = settings
        self.device_name = (socket.gethostname().strip() or 'Windows PC')[:64]
        self.clients: set[web.WebSocketResponse] = set()
        self._pair_attempts: dict[str, list[float]] = {}
        self._maintenance_status: dict[str, str] = {'state': 'idle'}
        self.ready = threading.Event()
        self.error = ''
        self.port = int(PORT if port is None else port)
        self.loop: asyncio.AbstractEventLoop | None = None
        self.host_token = secrets.token_urlsafe(32)
        self.desktop_page_ready = False
        self.on_quit = None
        from tailguard import TailGuard, tail_ip
        self.tail = TailGuard()
        from meshhost import Mesh, MeshRecovery
        self.mesh=Mesh()
        self.recovery=MeshRecovery(self.mesh,self.tail)

        @web.middleware
        async def private_links(request, handler):
            sock = request.transport.get_extra_info('sockname') if request.transport else None
            if 'X-Lanloom-Mesh' in request.headers or 'X-Lanloom-Node' in request.headers:
                request=self.mesh.accept(request,self.tail)
            elif tail_ip(request.remote) or (sock and tail_ip(sock[0])):
                if self.tail.mesh:raise web.HTTPForbidden(text='Embedded mode only')
                await self.tail.check(request)
            elif not self.is_lan(request.remote or ''):
                raise web.HTTPForbidden(text='Private network only')
            return await handler(request)

        self.app = web.Application(client_max_size=2 * 1024 * 1024 * 1024, middlewares=[private_links])
        self.app.on_cleanup.append(self.recovery.cleanup)
        self.app.router.add_get('/', self.page)
        self.app.router.add_get('/desktop/{token}', self.desktop_page)
        self.app.router.add_get('/desktop/{token}/', self.desktop_page)
        self.app.router.add_get('/health', self.health)
        self.app.router.add_get('/lanloom.ico', self.brand_icon)
        self.app.router.add_get('/host/state', self.host_state)
        self.app.router.add_post('/host/action', self.host_action)
        self.app.router.add_post('/host/ready', self.host_ready)
        from linktest import LinkTest
        self.linktest = LinkTest()
        self.app.router.add_route('*','/net/{part}',self.linktest.http)
        self.app.router.add_get('/ws', self.ws)
        self.app.router.add_post('/file', self.receive_file)
        self.app.router.add_get('/update-manifest', self.update_manifest)
        self.app.router.add_post('/update-approve', self.update_approve)
        self.app.router.add_get('/update-status', self.update_status)
        self.app.router.add_get('/install', self.install_page)
        self.app.router.add_get('/install/', self.install_page)
        self.app.router.add_get('/install/app.apk', self.install_apk)
        self.app.router.add_get('/android-latest', self.android_latest)
        self.app.router.add_get('/ui/v1/{part}', self.ui_part)
        self.app.router.add_post('/client-log', self.client_log)

    async def brand_icon(self, request: web.Request) -> web.Response:
        return web.FileResponse(resource_path('web/lanloom.ico'), headers={'Content-Type': 'image/x-icon'})

    async def page(self, request: web.Request) -> web.Response:
        try:
            return web.Response(text=HTML_PATH.read_text(encoding='utf-8'), content_type='text/html',
                                headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})
        except OSError:
            return web.Response(text='Control page is missing. Restore the web/index.html file.', status=500)

    async def desktop_page(self, request: web.Request) -> web.Response:
        token = request.match_info.get('token', '')
        if not self.is_loopback(request.remote or '') or not secrets.compare_digest(token, self.host_token):
            raise web.HTTPNotFound(text='Desktop application page is not available.')
        return await self.page(request)

    async def install_page(self, request: web.Request) -> web.Response:
        """Plain install/landing page for tablets and phones that scanned the host's QR code."""
        if not self.is_lan(request.remote or '') and not self.tail.valid(request):
            raise web.HTTPForbidden(text='LAN or approved private peer only')
        import html as html_lib
        addresses = lan_status()['addresses']
        host_ip = addresses[0] if addresses else ''
        release = await asyncio.to_thread(android_release)
        if release is not None:
            size_kb = max(1, round(len(release.data) / 1024))
            action = ('<a class="btn primary" href="/install/app.apk" download="Lanloom-Flow-Android.apk" '
                      'data-i="download">下载 Android 安装包</a>')
            meta = f'Android 8.0+ · {size_kb} KB · v{release.version}'
        else:
            action = ('<p class="warn" data-i="missing">安装包没有随程序打包：请把 deliver 里的 APK '
                      '放到程序旁边或重新构建 EXE。</p>')
            meta = ''
        page = (INSTALL_PAGE.replace('__HOST__', html_lib.escape(host_ip or '—'))
                .replace('__APK_ACTION__', action).replace('__APK_META__', meta))
        return web.Response(text=page, content_type='text/html', charset='utf-8',
                            headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    async def install_apk(self, request: web.Request) -> web.Response:
        """Serve the bundled Android controller package to LAN devices."""
        if not self.is_lan(request.remote or '') and not self.tail.valid(request):
            raise web.HTTPForbidden(text='LAN or approved private peer only')
        release = await asyncio.to_thread(android_release)
        if release is None: raise web.HTTPNotFound(text='No verified Android release.')
        if request.query.get('sha256',release.manifest['sha256'])!=release.manifest['sha256']:
            raise web.HTTPConflict(text='Release changed. Check for updates again.')
        data=release.data
        return web.Response(body=data, content_type='application/vnd.android.package-archive',
                            headers={'Content-Disposition': 'attachment; filename="Lanloom-Flow-Android.apk"',
                                     'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    async def ui_part(self, request: web.Request) -> web.Response:
        """Serve only pre-signed declarative data; read sidecar afresh after atomic publication."""
        if not self.is_lan(request.remote or '') and not self.tail.valid(request):
            raise web.HTTPForbidden(text='LAN or approved private peer only')
        part = request.match_info['part']
        if part not in ('manifest', 'style', 'tools', 'labels'):
            raise web.HTTPNotFound()
        def read_part():
            src = ui_path()
            if src.is_symlink() or not src.is_file() or src.stat().st_size > 48000:
                raise ValueError('Invalid UI file')
            with src.open('rb') as f:
                packet = json.loads(f.read(48001))
            if part == 'manifest':
                env = packet['manifest']
                return json.dumps({'message':env['message'], 'signature':env['signature']}).encode('utf-8')
            return base64.b64decode(packet['sections'][part], validate=True)
        try:
            data = await asyncio.to_thread(read_part)
            if not data or len(data) > 8192:
                raise ValueError('Invalid UI size')
        except (OSError, TypeError, KeyError, ValueError, RecursionError):
            raise web.HTTPServiceUnavailable(text='UI release unavailable')
        return web.Response(body=data, content_type='application/json', headers={'Cache-Control':'no-store'})

    async def android_latest(self, request: web.Request) -> web.Response:
        """Tells the Android controller which APK version this host can serve."""
        if not self.is_lan(request.remote or '') and not self.tail.valid(request):
            raise web.HTTPForbidden(text='LAN or approved private peer only')
        release=await asyncio.to_thread(android_release)
        if release is None:raise web.HTTPServiceUnavailable(text='No verified Android release.')
        return web.json_response(dict(name=APP_NAME,**release.info()),headers={'Cache-Control':'no-store'})

    async def client_log(self, request: web.Request) -> web.Response:
        """Loopback-only sink for uncaught page errors so failures reach host.log."""
        if not self.is_loopback(request.remote or ''):
            raise web.HTTPForbidden(text='Loopback only')
        try:
            raw = await request.text()
        except Exception:
            raw = ''
        text = raw.strip()[:900]
        if text:
            LOG.warning('Client page reported: %s', text)
        return web.Response(status=204)

    def host_request_authorized(self, request: web.Request) -> bool:
        supplied = request.headers.get('X-Lanloom-Host-Token', '')
        return (self.is_loopback(request.remote or '') and bool(supplied)
                and secrets.compare_digest(supplied, self.host_token))

    def host_require_authorized(self, request: web.Request) -> None:
        if not self.host_request_authorized(request):
            raise web.HTTPForbidden(text='Local desktop session token required.')

    def host_snapshot(self) -> dict:
        lan = lan_status()
        addresses = [f'http://{ip}:{self.port}' for ip in lan['addresses']]
        apk=android_release()
        version=apk.version if apk else ''
        install_url = (f'http://{lan["addresses"][0]}:{self.port}/install?v={version}'
                       if lan['addresses'] and apk else '')
        return {
            'name': APP_NAME, 'version': VERSION, 'port': self.port,
            'address': addresses[0] if addresses else '', 'addresses': addresses,
            'address_conflicts': lan['conflicts'], 'tail': self.tail.view(self.port),
            'meter': self.linktest.view(), 'mesh':self.recovery.view(),
            'install_url': install_url,
            'install_qr': qr_svg(install_url),
            'apk_available': apk is not None,
            'apk_version': version,
            'device_id': self.settings.device_id, 'device_name': self.device_name,
            'discovery': self.settings.discovery, 'share_mac': self.settings.share_mac,
            'pin': self.settings.pin,
            'sleep_guard': bool(self.settings.sleep_guard),
            'autostart': bool(self.settings.autostart),
            'clients': len(self.clients),
            'ready': bool(self.ready.is_set() and not self.error),
            'error': self.error,
            'desktop_page_ready': bool(self.desktop_page_ready),
        }

    async def disconnect_clients(self, code: int = 1000, message: bytes = b'Host ended sessions') -> None:
        clients = tuple(self.clients)
        for client in clients:
            try:
                await client.close(code=code, message=message)
            except Exception:
                LOG.debug('Client was already disconnected.', exc_info=True)
            finally:
                self.clients.discard(client)

    async def perform_host_action(self, action: str, data: dict) -> dict:
        """Shared by the in-window JS bridge; never exposed to LAN controllers."""
        if action == 'net_start':
            self.linktest.start(data.get('value'))
        elif action == 'net_cancel':
            if data.get('value') == self.linktest.serial:
                self.linktest.finish('cancelled')
        elif action=='mesh_login':
            self.mesh.authorize()
        elif action in ('mesh_auto','mesh_start','mesh_stop','mesh_logout','tail_refresh','tail_allow'):
            if os.environ.get('LANLOOM_LOCAL_ONLY') == '1':
                raise ValueError('Local tests only')
            self.tail.host_port = self.port
            await self.recovery.action(action, data.get('value'))
        elif action == 'set_sleep_guard':
            if not isinstance(data.get('value'), bool):
                raise ValueError('Invalid sleep-guard value.')
            previous = self.settings.sleep_guard
            self.settings.sleep_guard = data['value']
            try:
                save_settings(self.settings)
            except OSError:
                self.settings.sleep_guard = previous
                raise
        elif action == 'set_autostart':
            if not isinstance(data.get('value'), bool):
                raise ValueError('Invalid auto-start value.')
            enabled = data['value']
            set_autostart_enabled(enabled)
            previous = self.settings.autostart
            self.settings.autostart = enabled
            try:
                save_settings(self.settings)
            except OSError:
                self.settings.autostart = previous
                try:
                    set_autostart_enabled(previous)
                except OSError:
                    LOG.exception('Unable to restore Windows auto-start after save error.')
                raise
        elif action in ('set_discovery', 'set_share_mac'):
            enabled = data.get('value')
            if not isinstance(enabled, bool):
                raise ValueError('Expected an on/off setting.')
            previous = self.settings.discovery, self.settings.share_mac
            if action == 'set_discovery':
                self.settings.discovery = enabled
                if not enabled:
                    self.settings.share_mac = False
            else:
                if enabled and not self.settings.discovery:
                    raise ValueError('Enable LAN discovery first.')
                self.settings.share_mac = enabled
            try:
                save_settings(self.settings)
            except OSError:
                self.settings.discovery, self.settings.share_mac = previous
                raise
        elif action in ('rotate_pin', 'set_pin'):
            if action == 'set_pin':
                new_pin = data.get('value')
                if not valid_pin(new_pin):
                    raise ValueError('请输入六位数字 / Enter exactly six digits.')
                if new_pin == self.settings.pin:
                    return self.host_snapshot()
            else:
                new_pin = f'{secrets.randbelow(1_000_000):06d}'
                while new_pin == self.settings.pin:
                    new_pin = f'{secrets.randbelow(1_000_000):06d}'
            previous = self.settings.pin
            self.settings.pin = new_pin
            try:
                save_settings(self.settings)
            except OSError:
                self.settings.pin = previous
                raise
            await self.disconnect_clients(1008, b'Pairing code changed')
        elif action == 'disconnect_all':
            await self.disconnect_clients(1000, b'Host ended sessions')
        elif action == 'quit':
            if not callable(self.on_quit) or self.loop is None:
                raise RuntimeError('Desktop window is unavailable.')
            self.loop.call_later(0.2, self.on_quit)
        else:
            raise ValueError('Unsupported host action.')
        return self.host_snapshot()

    async def host_state(self, request: web.Request) -> web.Response:
        self.host_require_authorized(request)
        await asyncio.to_thread(android_release)  # Warm the verified cache off the video loop.
        return web.json_response(self.host_snapshot(), headers={'Cache-Control': 'no-store'})

    async def host_ready(self, request: web.Request) -> web.Response:
        self.host_require_authorized(request)
        self.desktop_page_ready = True
        LOG.info('Embedded desktop interface reported ready.')
        return web.json_response({'ok': True}, headers={'Cache-Control': 'no-store'})

    async def host_action(self, request: web.Request) -> web.Response:
        self.host_require_authorized(request)
        if request.content_length is not None and request.content_length > 4096:
            raise web.HTTPRequestEntityTooLarge(max_size=4096, actual_size=request.content_length)
        try:
            data = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest(text='Invalid host request.')
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text='Invalid host request.')
        try:
            snapshot = await self.perform_host_action(str(data.get('action', '')), data)
        except ValueError as exc:
            return web.json_response({'error': str(exc)[:180]}, status=400,
                                     headers={'Cache-Control': 'no-store'})
        except (OSError, RuntimeError) as exc:
            LOG.exception('Host action %r failed.', data.get('action'))
            return web.json_response({'error': str(exc)[:180]}, status=500,
                                     headers={'Cache-Control': 'no-store'})
        return web.json_response(snapshot, headers={'Cache-Control': 'no-store'})

    async def update_manifest(self, request: web.Request) -> web.Response:
        """Public landing data for a future, signed, user-approved, HTTPS-delivered update.

        This endpoint never downloads or executes a program and does not advertise a
        remote update until a packaged build has an explicit HTTPS feed configuration.
        """
        return web.json_response({'application': APP_NAME, 'version': VERSION,
            'update_available': False,
            'reason': 'The offline prototype has no verified signed update feed.'})

    async def update_status(self, request: web.Request) -> web.Response:
        return web.json_response(dict(self._maintenance_status, version=VERSION))

    async def update_approve(self, request: web.Request) -> web.Response:
        return web.json_response({'state': 'not_configured',
            'message': 'This build does not install remote executables. Configure a trusted HTTPS and signature-verified release service before enabling updates.'}, status=409)

    async def health(self, request: web.Request) -> web.Response:
        return web.json_response({'name': APP_NAME, 'version': VERSION,
                                  'desktop_page_ready': bool(self.desktop_page_ready),
                                  'screens': self.screens()})

    @staticmethod
    def screens() -> list[dict]:
        # Enumerate real Windows monitors on physical-pixel coordinates via mss, so
        # the numbers reported here match exactly what capture_jpeg() grabs and what
        # the mouse/touch mapping uses — even on mixed-DPI / scaled desktops.
        try:
            import mss
            with _mss_instance() as sct:
                monitors = [dict(m) for m in sct.monitors[1:]]
            # Put the primary display first, but keep stable indices for switching.
            if monitors and not monitors[0].get('is_primary'):
                for i, mon in enumerate(monitors):
                    if mon.get('is_primary'):
                        monitors.insert(0, monitors.pop(i))
                        break
            result = []
            for i, mon in enumerate(monitors):
                result.append({
                    'index': i,
                    'name': mon.get('name') or f'Display {i + 1}',
                    'width': int(mon['width']), 'height': int(mon['height']),
                    'left': int(mon['left']), 'top': int(mon['top']),
                    'right': int(mon['left']) + int(mon['width']),
                    'bottom': int(mon['top']) + int(mon['height']),
                    'primary': bool(mon.get('is_primary', False)) or i == 0,
                })
            if result:
                return result
        except Exception as exc:
            LOG.warning('Could not enumerate Windows displays via mss: %s', exc)
        try:
            frame = ImageGrab.grab(all_screens=True)
            return [{'index': 0, 'name': 'Desktop', 'width': frame.width, 'height': frame.height,
                     'left': 0, 'top': 0, 'right': frame.width, 'bottom': frame.height, 'primary': True}]
        except Exception as exc:
            return [{'index': 0, 'name': 'Desktop', 'error': str(exc)[:160],
                     'width': 1, 'height': 1, 'left': 0, 'top': 0, 'right': 1, 'bottom': 1}]

    async def receive_file(self, request: web.Request) -> web.Response:
        # Only an already-paired LAN peer is allowed to upload.
        peer = request.remote or ''
        private = self.tail.valid(request)
        if not self.is_lan(peer) and not (private and self.tail.active & self.clients):
            raise web.HTTPForbidden(text='Paired device required')
        pin = request.headers.get('X-Lanloom-Pin', '')
        if not secrets.compare_digest(pin, self.settings.pin):
            raise web.HTTPUnauthorized(text='Invalid pairing PIN')
        from urllib.parse import unquote
        name = Path(unquote(request.headers.get('X-Filename', 'received-file'))).name
        name = ''.join(ch for ch in name if ch.isalnum() or ch in ' ._()-')[:140].strip(' .') or 'received-file'
        folder = Path.home() / 'Downloads' / 'Lanloom'
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / name
        if target.exists():
            stem, suffix = target.stem, target.suffix
            target = folder / f'{stem}-{time.strftime("%Y%m%d-%H%M%S")}{suffix}'
        temp = target.with_name(target.name + '.partial')
        total = 0
        try:
            with temp.open('wb') as f:
                async for chunk in request.content.iter_chunked(1024 * 1024):
                    if private and not (self.tail.valid(request) and self.tail.active & self.clients):
                        raise web.HTTPForbidden(text='Access revoked')
                    total += len(chunk)
                    if total > 2 * 1024 * 1024 * 1024:
                        raise web.HTTPRequestEntityTooLarge(max_size=2 * 1024 * 1024 * 1024, actual_size=total)
                    f.write(chunk)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, target)
        finally:
            if temp.exists():
                temp.unlink(missing_ok=True)
        LOG.info('Received file name=%r bytes=%d destination=%s', target.name, total, folder)
        return web.json_response({'name': target.name, 'bytes': total, 'folder': str(folder)})

    @staticmethod
    def is_lan(address: str) -> bool:
        try:
            ip = ipaddress.ip_address(address.split('%')[0])
            return ip.is_private or ip.is_loopback or ip.is_link_local
        except ValueError:
            return False

    @staticmethod
    def is_loopback(address: str) -> bool:
        try:
            return ipaddress.ip_address(address.split('%')[0]).is_loopback
        except ValueError:
            return False

    async def ws(self, request: web.Request) -> web.WebSocketResponse:
        if not self.is_lan(request.remote or '') and not self.tail.valid(request):
            raise web.HTTPForbidden(text='LAN or approved private peer only')
        # Prevent a hostile web page on the same network from silently opening a
        # paired-input socket in the user's already-authenticated browser.
        origin = request.headers.get('Origin', '')
        if origin:
            from urllib.parse import urlsplit
            try:
                if urlsplit(origin).netloc.lower() != request.host.lower():
                    raise web.HTTPForbidden(text='Browser origin does not match this host')
            except ValueError:
                raise web.HTTPForbidden(text='Invalid browser origin')
        from tailguard import EPOCH
        private = EPOCH in request
        opts = {'autoping': False, 'writer_limit': 16384, 'compress': False} if private else {}
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1024 * 1024, **opts)
        await ws.prepare(request)
        flow = VideoWindow() if private else None
        if private:
            request.transport.set_write_buffer_limits(high=49152, low=16384)
            try:
                request.transport.get_extra_info('socket').setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 98304)
            except (AttributeError, OSError):
                LOG.debug('Using default TCP send buffer')
        if private:
            if not self.tail.valid(request):
                await ws.close(code=1008)
                return ws
            self.tail.active.add(ws)
        # Do not show unauthenticated sockets as active controllers or let idle PIN
        # guessing connections veto sleep-prevention and shutdown warnings.
        paired = False
        m = mouse.Controller()
        k = keyboard.Controller()

        # Shared stream parameters — the streaming loop reads these while the message
        # loop updates them (both run on the same event loop, so no locking is needed).
        stream_state = {
            'screens': self.screens(),
            'active_screen': 0,
            'frame_rate': 60 if private else 90,
            'quality': 80,
            'resolution': 1440,
            'codec': 'jpeg',
        }

        # A single sender serialises every outgoing frame/message so the streaming loop
        # and the message loop never interleave two concurrent WebSocket writes.
        out_q = asyncio.Queue(maxsize=4)
        wan_profile = None
        last_report = 0.0

        def relay():
            return self.tail.view(self.port)['route'] == 'relay'

        stream_stop = threading.Event()
        stream_stop.set()
        stream_task = None
        avc_available = False
        udp=None
        try_udp=use_hevc=modern_video=False
        udp_blocked=hevc_blocked=False

        def drop_udp():
            nonlocal udp
            if udp is not None:
                udp.close();udp=None
                flow.pending.clear();flow.inflight=0;flow.reset_stream()

        async def stop_stream():
            nonlocal stream_task
            self.linktest.rates.pop(ws,None)
            stream_stop.set()
            if stream_task is not None:
                stream_task.cancel()
                await asyncio.gather(stream_task, return_exceptions=True)
                stream_task = None
            drop_udp()

        async def run_video(codec):
            nonlocal stream_stop,last_report,udp,udp_blocked,use_hevc,hevc_blocked
            attempts=0
            retry_at=0.
            negotiate=private and try_udp and codec==AVC_STREAM
            while True:
                if negotiate:
                    from udpvideo import VideoPath
                    negotiate=False;attempts+=1
                    udp=VideoPath(request.remote,lambda: ws in self.clients and not ws.closed and self.tail.valid(request),flow)
                    from meshhost import BRIDGE
                    udp.bridge=request.get(BRIDGE)
                    if not await udp.open(request.transport.get_extra_info('sockname')[0],out_q):
                        LOG.info('WAN UDP unavailable; using TCP')
                        udp_blocked=True;drop_udp();flow.restore_tcp_limit(relay())
                        retry_at=time.monotonic()+8*attempts
                    else:
                        udp_blocked=False
                        direct_profile=self.tail.view(self.port)['route']=='direct'
                        flow.use_udp(not direct_profile);retry_at=0.
                        if attempts>1 and flow.mode!=3:flow.budget=min(flow.budget,12)
                flag = stream_stop
                if not private or codec != AVC_STREAM:
                    await stream_loop(flag, out_q)
                    return
                # Feedback is received on the input loop; never stall it for reconfiguration.
                job = asyncio.create_task(stream_loop(flag, out_q))
                try:
                    while not job.done():
                        done, _ = await asyncio.wait((job,), timeout=.5)
                        if done:
                            break
                        now = time.monotonic()
                        path = self.tail.view(self.port)['route']
                        if udp and udp.stalled():
                            LOG.warning('WAN UDP delivery stalled; switching to TCP')
                            flag.set();udp_blocked=True;drop_udp();flow.restore_tcp_limit(relay())
                            retry_at=now+6*attempts
                            break
                        if udp and direct_profile != (path=='direct') and now-flow.started>=2:
                            direct_profile=path=='direct'
                            flow.use_udp(not direct_profile)
                            LOG.info('WAN changed path; reselect profile for %s',path)
                            break
                        if not udp and retry_at and attempts<3 and now>=retry_at and path=='direct':
                            LOG.info('WAN retrying UDP with a new session ticket')
                            flag.set();negotiate=True;flow.pending.clear();flow.inflight=0
                            break
                        if udp and udp.resync and now-flow.started>1.5:
                            LOG.info('WAN repeated picture loss; restart on a fresh IDR')
                            flow.budget=max(.45,round(flow.budget*.8,2));flow.emergency=True
                            break
                        if not udp and retry_at and attempts<3 and path=='direct' and flow.age()>2.0:
                            LOG.info('WAN both paths stalled; bringing forward UDP negotiation')
                            flag.set();negotiate=True;flow.pending.clear();flow.inflight=0
                            break
                        if not udp and flow.age()>2.5 and now-flow.started>2.5:
                            LOG.warning('WAN TCP window stalled; requesting a fresh keyframe')
                            flow.pending.clear();flow.inflight=0;flow.wait_idr=True
                            flow.started=now
                        mbps, ack_fps = flow.rate_stats()
                        encoded,sent=flow.rates()
                        rx=flow.received if flow.received and now-flow.received[0]<3 else None
                        if ws in self.linktest.devices:
                            self.linktest.rates[ws] = dict(target=flow.budget, mbps=round(mbps,2),
                                encoded=encoded,sent=sent,rx=rx[1] if rx else None,rxFps=rx[2] if rx else None,
                                mode=flow.mode,directUdp=bool(udp and path=='direct'),
                                fps=round(ack_fps,1),ack=round(flow.rtt*1000) if flow.rtt and flow.delivery else None,
                                measured=flow.measurement is not None, skipped=flow.dropped,
                                transport='UDP' if udp else 'TCP',codec='H.265' if use_hevc else 'H.264')
                        if now - last_report >= 10:
                            last_report = now
                            LOG.info('WAN route=%s budget=%.2f Mbps encoded=%.2f sent=%.2f rx=%s rx_fps=%s ack_fps=%.1f ack=%d ms pending=%d bytes skipped=%d',
                                     path,flow.budget,encoded,sent,rx[1] if rx else None,rx[2] if rx else None,ack_fps,
                                     int((flow.rtt or 0)*1000),flow.inflight,flow.dropped)
                        if flow.adapt(path=='relay',path_known=path in ('direct','relay')):
                            LOG.info('WAN feedback: restart encoder at %.1f Mbps', flow.budget)
                            break
                    if job.done():
                        result=await job
                        if result!='retry-avc':return
                        LOG.warning('WAN HEVC unavailable; retrying H.264')
                        use_hevc=False;hevc_blocked=True;flow.reset_stream()
                finally:
                    flag.set()
                    job.cancel()
                    await asyncio.gather(job, return_exceptions=True)
                stream_stop = threading.Event()

        async def start_stream(codec):
            nonlocal stream_task, stream_stop, wan_profile
            await stop_stream()
            stream_state['codec'] = codec
            if private:
                if flow.measurement:
                    current_route = self.tail.view(self.port)['route']
                    if current_route != flow.measurement[1]:
                        flow.measurement = None
                        wan_profile = None
                    elif flow.measured_cap(relay()) is None:
                        flow.emergency = flow.budget < flow.floor
                        flow.probe_after = time.monotonic() + 8
                if wan_profile != stream_state['quality']:
                    wan_profile = stream_state['quality']
                    flow.setup(wan_profile, relay())
                else:
                    flow.reset_stream()
            # A cancelled capture or pipe reader must never join a subsequent stream.
            stream_stop = threading.Event()
            stream_task = asyncio.create_task(run_video(codec))

        def enqueue(item) -> None:
            try:
                out_q.put_nowait(item)
            except asyncio.QueueFull:
                pass  # drop the stale frame under backpressure; keep the newest only

        async def sender():
            while True:
                item = await out_q.get()
                if item is None:
                    break
                try:
                    if isinstance(item, Picture):
                        if item.generation is not stream_stop or item.generation.is_set() or not flow.accept(item):
                            continue
                        if flow.measurement is not None and not item.jpeg:
                            delay = flow.pace(len(item.data))
                            if delay > .001:
                                await asyncio.sleep(delay)
                                if item.generation is not stream_stop or item.generation.is_set():
                                    continue
                        marker = flow.sent(len(item.data))
                        await ws.send_bytes(item.data)
                        if not item.jpeg:flow.transmitted.append((time.monotonic(),len(item.data)))
                        # 1.0.34 replies to a WebSocket ping immediately after reading the
                        # preceding complete frame. This measures transport, not rendering.
                        await ws.ping(marker)
                    elif isinstance(item, tuple):
                        flag, config = item
                        if flag is stream_stop and not flag.is_set():
                            await ws.send_json(config)
                    elif isinstance(item, dict):
                        await ws.send_json(item)
                    else:
                        await ws.send_bytes(item)
                except (ConnectionResetError, RuntimeError, asyncio.CancelledError):
                    break
                except Exception:
                    break

        async def stream_loop(stream_stop, send_queue):
            encoders = []
            rate = int(stream_state['frame_rate'])
            jpeg_res, jpeg_quality = int(stream_state['resolution']), int(stream_state['quality'])
            if private:
                ceiling=90 if udp and not relay() and flow.budget>=8 else 60
                rate = min(rate, ceiling if stream_state['codec'] == AVC_STREAM else 12)
                jpeg_res, jpeg_quality = 960, min(jpeg_quality, 55)
            generation = stream_stop
            hevc=bool(private and use_hevc and stream_state['codec']==AVC_STREAM)
            via_relay = private and relay()
            target_bps = int(flow.budget * 1_000_000) if private else 55_000_000
            if private and stream_state['codec'] == AVC_STREAM:
                LOG.info('WAN stream route=%s target=%.2f Mbps fps=%d codec=%s transport=%s',
                         self.tail.view(self.port)['route'],flow.budget,rate,'HEVC' if hevc else 'AVC','UDP' if udp else 'TCP')

            def jpeg_packet(data):
                return Picture(generation, time.monotonic(), data, False, True) if private else data
            use_wgc = wg_backend_available()
            if use_wgc:
                # dxcam's WGC camera must be created and grabbed on the same thread
                # (COM/D3D11 thread affinity), so run a dedicated capture thread and
                # bridge its output back onto the event loop through a queue.
                import queue as _queue
                import threading as _threading
                import dxcam
                import logging as _logging
                _logging.getLogger('dxcam').setLevel(_logging.ERROR)

                out_q = _queue.Queue(maxsize=4)

                def capture_main():
                    # dxcam's WGC camera has COM/D3D11 thread affinity, so it is created
                    # and grabbed on the grab thread. Depending on the negotiated codec the
                    # frames are then JPEG-encoded here, or fed to ffmpeg h264_nvenc whose
                    # stdout is drained by a reader thread.
                    cam = None
                    cam_idx = -1
                    grab_q = _queue.Queue(maxsize=1)
                    encoder = None
                    reader_thread = None

                    def grab_loop():
                        nonlocal cam, cam_idx
                        last_grab = next_grab = 0.0
                        interval = 1.0 / rate
                        try:
                            while not stream_stop.is_set():
                                # Pace *before* copying the desktop. A slow JPEG or network
                                # consumer must not cause an unbounded grab-and-discard loop.
                                if stream_stop.wait(max(0.0, next_grab - time.monotonic())):
                                    break
                                if grab_q.full() or out_q.full():
                                    stream_stop.wait(min(0.004, interval))
                                    continue
                                idx = int(stream_state['active_screen'])
                                if cam is None or cam_idx != idx:
                                    if cam is not None:
                                        try:
                                            cam.release()
                                        except Exception:
                                            pass
                                        cam = None
                                    try:
                                        cam = dxcam.create(output_idx=idx, backend=dxcam_backend(), output_color='BGR')
                                        cam_idx = idx
                                    except Exception as exc:
                                        try:
                                            out_q.put_nowait({'err': str(exc)})
                                        except _queue.Full:
                                            pass
                                        time.sleep(0.3)
                                        continue
                                try:
                                    now = time.monotonic()
                                    next_grab = max(next_grab + interval, now + interval * 0.5)
                                    frame = cam.grab(new_frame_only=now - last_grab < 0.5)
                                    if frame is None:
                                        continue
                                    last_grab = now
                                    grab_q.put_nowait(frame)
                                except Exception as exc:
                                    try:
                                        out_q.put_nowait({'err': str(exc)})
                                    except _queue.Full:
                                        pass
                                    time.sleep(0.2)
                        finally:
                            if cam is not None:
                                try:
                                    cam.release()
                                except Exception:
                                    pass

                    if stream_state['codec'] == AVC_STREAM:
                        # Block on backpressure instead of losing bytes from an IDR or a reference frame.
                        def publish(item):
                            while not stream_stop.is_set():
                                try:
                                    out_q.put(item, timeout=0.1)
                                    return True
                                except _queue.Full:
                                    continue
                            return False

                        def forward_video(enc):
                            gap = False
                            for config, picture in enc.packets():
                                if stream_stop.is_set():
                                    return
                                if config:
                                    sps, pps = config
                                    if not publish({'t': 'video', 'codec': 'hevc-au1' if hevc else AVC_STREAM, 'pipeline': enc.pipeline,
                                                    'width': enc.width, 'height': enc.height,
                                                    'sps': base64.b64encode(sps).decode('ascii'),
                                                    'pps': base64.b64encode(pps).decode('ascii')}):
                                        return
                                    LOG.info('%s first IDR %dx%d, %d bytes, path=%s, target=%s',
                                             'HEVC' if hevc else 'AVC',enc.width,enc.height,len(picture),enc.pipeline,fps)
                                if private:
                                    # Drain the encoder even if TCP is blocked. After any loss,
                                    # never forward a dependent slice until a complete IDR.
                                    flow.encoded.append((time.monotonic(),len(picture)))
                                    key = hevc_key(picture) if hevc else is_idr(picture)
                                    if gap and not key:
                                        continue
                                    try:
                                        out_q.put_nowait(Picture(generation, time.monotonic(), picture, key, False))
                                        gap = False
                                    except _queue.Full:
                                        gap = True
                                elif not publish(picture):
                                    return
                            if not stream_stop.is_set():
                                raise EOFError('AVC encoder exited')

                        def read_video(enc):
                            try:
                                forward_video(enc)
                            except Exception as exc:
                                if not stream_stop.is_set():
                                    LOG.warning('AVC output stopped: %s', exc)
                                    if enc.proc.poll() is None:
                                        enc.proc.terminate()
                                    publish({'err': str(exc)})

                        try:
                            import cv2
                            fps = rate
                            res = int(stream_state['resolution'])
                            # Preserve the chosen resolution on direct links. Only
                            # downscale at a measured bottleneck or sustained severe stalls.
                            if private and target_bps <= 3_000_000 and (via_relay or flow.measurement or flow.emergency):
                                res = 1080
                            idx = int(stream_state['active_screen'])
                            quality = int(stream_state['quality'])
                            monitor = stream_state['screens'][idx]
                            output = direct_output(monitor)
                            if output is not None:
                                native = (monitor['width'], monitor['height'])
                                w, h = avc_dimensions(*native, res)
                                try:
                                    # One preview only; subsequent native frames stay in D3D11.
                                    if not private:
                                        preview = capture_gdi(monitor, quality, min(res or 1440, 1440))
                                        if not publish(preview):
                                            return
                                except Exception as exc:
                                    LOG.info('Initial preview unavailable: %s', exc)
                                try:
                                    encoder = H264Encoder(w, h, fps=fps, bitrate=target_bps, output_idx=output,
                                                          resize=(w, h) != native, quality=quality, hevc=hevc, remote=private)
                                    encoders.append(encoder)
                                    if stream_stop.is_set():
                                        return
                                    forward_video(encoder)
                                    return
                                except Exception as exc:
                                    if stream_stop.is_set():
                                        return
                                    LOG.warning('D3D11 path unavailable, switching to raw NVENC: %s', exc)
                                    if encoder is not None:
                                        encoder.close()
                                        encoder = None
                            if stream_stop.is_set():
                                return
                            cam = dxcam.create(output_idx=idx if output is None else output,
                                               backend=dxcam_backend(), output_color='BGR')
                            next_due = time.monotonic()
                            last_feed = 0.0
                            while not stream_stop.is_set():
                                if stream_stop.wait(max(0, next_due - time.monotonic())):
                                    break
                                now = time.monotonic()
                                next_due = max(now, next_due + 1.0 / fps)
                                # Refresh even a static desktop at least twice per second.
                                frame = cam.grab(new_frame_only=now - last_feed < 0.5)
                                if frame is None:
                                    continue
                                fh, fw = frame.shape[:2]
                                w, h = avc_dimensions(fw, fh, res)
                                if (w, h) != (fw, fh):
                                    frame = cv2.resize(frame, (w, h), interpolation=cv2.INTER_LINEAR)
                                if encoder is None:
                                    # First show an independent JPEG while the decoder warms up.
                                    if not private and not publish(wg_encode_jpeg(frame, int(stream_state['quality']), 0)):
                                        break
                                    encoder = H264Encoder(w, h, fps=fps, bitrate=target_bps, quality=quality, hevc=hevc, remote=private)
                                    encoders.append(encoder)
                                    reader_thread = _threading.Thread(target=read_video, args=(encoder,),
                                                                      name='lanloom-avc-read', daemon=True)
                                    reader_thread.start()
                                encoder.feed(frame)
                                last_feed = now
                        except Exception as exc:
                            if not stream_stop.is_set():
                                LOG.warning('AVC capture failed: %s', exc)
                                publish({'err': str(exc)})
                        finally:
                            if encoder is not None:
                                encoder.close()
                            if reader_thread is not None:
                                reader_thread.join(timeout=1)
                            if cam is not None:
                                cam.release()
                        return

                    # JPEG pacing is owned by the producer; keep only one raw frame pending.
                    LOG.info('Compatibility stream path=JPEG, target=%s', stream_state['frame_rate'])
                    grab_thread = _threading.Thread(target=grab_loop, name='lanloom-wgc-grab', daemon=True)
                    grab_thread.start()
                    try:
                        while not stream_stop.is_set():
                            try:
                                frame = grab_q.get(timeout=0.5)
                            except _queue.Empty:
                                continue
                            try:
                                jpeg = wg_encode_jpeg(
                                    frame, jpeg_quality, jpeg_res)
                                if jpeg:
                                    try:
                                        out_q.put_nowait(jpeg)
                                    except _queue.Full:
                                        pass
                            except Exception as exc:
                                try:
                                    out_q.put_nowait({'err': str(exc)})
                                except _queue.Full:
                                    pass
                    finally:
                        grab_thread.join(timeout=2)

                capture_thread = _threading.Thread(target=capture_main, name='lanloom-wgc-capture', daemon=True)
                capture_thread.start()
                loop = asyncio.get_running_loop()
                try:
                    while not stream_stop.is_set():
                        item = await loop.run_in_executor(None, out_q.get)
                        if item is None:
                            continue
                        if isinstance(item, dict) and 'err' in item:
                            LOG.warning('Capture pipeline stopped: %s', item['err'][:180])
                            if stream_state['codec'] == AVC_STREAM:
                                if hevc:return 'retry-avc'
                                await send_queue.put({'t': 'error', 'code': 'CAPTURE',
                                                      'message': 'AVC unavailable'})
                                return
                            # The compatibility stream can still use GDI if DDA is unavailable.
                            break
                        if stream_state['codec'] == AVC_STREAM:
                            if private and udp is not None:
                                # Only small setup messages share the reliable control lane.
                                path=udp
                                if isinstance(item,dict):
                                    path.reset();item['udpEpoch']=path.epoch
                                    await send_queue.put((generation,item))
                                    try:await asyncio.wait_for(path.configured.wait(),.9)
                                    except asyncio.TimeoutError:path.failed=True
                                elif not path.failed and flow.accept(item):
                                    await path.send(item)
                            else:
                                if private and isinstance(item, dict):item = (generation, item)
                                await send_queue.put(item)
                        else:
                            enqueue(jpeg_packet(item))
                finally:
                    stream_stop.set()
                    try:
                        out_q.put_nowait(None)
                    except _queue.Full:
                        pass
                    for enc in encoders:
                        if enc.proc.poll() is None:
                            enc.proc.terminate()  # unblock a writer even if stdout was backed up
                    await asyncio.to_thread(capture_thread.join, 2)
                # Only a JPEG capture failure breaks the loop without cancellation.
                if stream_state['codec'] == AVC_STREAM:
                    return
                stream_stop = threading.Event()

            # Fallback: open the GDI handle on the actual capture worker.
            try:
                interval = 1 / max(1, min(rate, 120))
                next_due = 0.0
                while not stream_stop.is_set():
                    loop = asyncio.get_running_loop()
                    now = loop.time()
                    wait = next_due - now
                    if wait > 0:
                        await asyncio.sleep(wait)
                    monitors = stream_state['screens']
                    idx = int(stream_state['active_screen'])
                    monitor = monitors[idx] if 0 <= idx < len(monitors) else (monitors[0] if monitors else None)
                    if monitor is None:
                        await asyncio.sleep(0.05)
                        continue
                    try:
                        jpeg = await asyncio.to_thread(
                            capture_gdi, monitor, jpeg_quality, jpeg_res)
                    except Exception as exc:
                        if not stream_stop.is_set():
                            enqueue({'t': 'error', 'code': 'CAPTURE',
                                     'message': f'屏幕采集失败 / Screen capture failed: {str(exc)[:140]}'})
                        await asyncio.sleep(0.2)
                        continue
                    if jpeg and not stream_stop.is_set():
                        enqueue(jpeg_packet(jpeg))
                    next_due = asyncio.get_running_loop().time() + interval
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                LOG.warning('Screen stream loop error: %s', exc)

        sender_task = asyncio.create_task(sender())
        try:
            async for msg in ws:
                if private and not self.tail.valid(request):
                    break
                if private and msg.type == WSMsgType.PONG:
                    flow.pong(msg.data)
                    continue
                if private and msg.type == WSMsgType.PING:
                    await ws.pong(msg.data)
                    continue
                if msg.type != WSMsgType.TEXT:
                    if msg.type == WSMsgType.ERROR:
                        break
                    continue
                try:
                    data = json.loads(msg.data)
                except (ValueError, TypeError):
                    continue
                action = data.get('t')
                if action == 'pair':
                    peer = request.remote or ''
                    now = time.monotonic()
                    recent = [stamp for stamp in self._pair_attempts.get(peer, []) if now - stamp < 60]
                    if len(recent) >= 8:
                        enqueue({'t': 'error', 'code': 'RATE_LIMIT', 'message': '尝试过多；请一分钟后再试 / Too many attempts; try again in one minute'})
                        await ws.close(code=1008, message=b'Pairing attempt limit')
                        break
                    recent.append(now)
                    self._pair_attempts[peer] = recent
                    pin = str(data.get('pin', ''))
                    if valid_pin(pin) and secrets.compare_digest(pin, self.settings.pin):
                        paired = True
                        self.clients.add(ws)
                        stream_state['screens'] = self.screens()
                        # Old controllers only understand arbitrary byte chunks; keep them on JPEG.
                        avc_available = wg_backend_available() and await asyncio.to_thread(h264_available)
                        modern_video=private and data.get('videoPath')==1
                        if data.get('netTest') == 1:
                            self.linktest.add(ws, request, out_q,
                                lambda: self.tail.view(self.port)['route'] if private else 'lan',
                                lambda: ws in self.clients and (not private or self.tail.valid(request)))
                        enqueue({'t': 'paired', 'version': VERSION, 'netTest': 1, 'wanRate':modern_video, 'screens': stream_state['screens'],
                                 'device_name': self.device_name, 'device_id': self.settings.device_id,
                                 'codecs': [AVC_STREAM, 'jpeg'] if avc_available else ['jpeg']})
                    else:
                        enqueue({'t': 'error', 'code': 'PIN', 'message': 'PIN 不正确 / Incorrect PIN'})
                elif not paired:
                    enqueue({'t': 'error', 'code': 'PAIR', 'message': '请先配对 / Pair first'})
                elif action == 'net' and ws in self.linktest.devices:
                    test = self.linktest
                    op = data.get('op')
                    ticket = data.get('id')
                    if op == 'start':
                        try:
                            test.start(test.devices[ws][0])
                        except ValueError:
                            enqueue({'t':'net','phase':'busy'})
                    elif test.owner is ws and type(ticket) is int and ticket == test.serial:
                        if op == 'cancel':
                            test.finish('cancelled')
                        elif op == 'ready' and test.phase == 'prepare':
                            await stop_stream()
                            await test.ready(ws, ticket)
                        elif op == 'result' and test.phase in ('udp','down','up') and isinstance(data.get('result'),dict):
                            if private:
                                await self.tail.refresh()
                                if test.owner is not ws or test.serial != ticket or not self.tail.valid(request):
                                    continue
                            test.complete(data['result'])
                            r = test.result
                            valid_path=private and r['route']==r['initial']==self.tail.view(self.port)['route']
                            applied=valid_path and test.down_bytes>=65536 and flow.measure(r,stream_state['quality'])
                            r['videoTransport']='TCP'
                            if valid_path and try_udp and r['route']=='direct' and r.get('udpRate'):
                                if not applied:flow.tcp_measurement=None
                                flow.quality=stream_state['quality']
                                if flow.udp_capacity(r):
                                    applied=True;udp_blocked=False;r['videoTransport']='UDP'
                            if applied:
                                wan_profile = stream_state['quality']
                                r['target'] = flow.budget
                            LOG.info('Link comparison multi=%s Mbps udp=%s Mbps offered=%s Mbps late_or_missing=%s%%',
                                     r['multi'],r['udpRate'],r['offered'],r['burstLoss'])
                            LOG.info('Link test route=%s video=%s Mbps reverse=%s Mbps idle=%s ms loaded=%s ms jitter=%s ms loss=%s target=%s',
                                     r['route'],r['down'],r['up'],r['rtt'],r['loaded'],r['jitter'],r['loss'],r.get('target'))
                elif modern_video and action=='rxVideo' and stream_task and stream_state['codec']==AVC_STREAM:
                    size,count,duration=data.get('bytes'),data.get('frames'),data.get('ms')
                    if (data.get('udp') is bool(udp) and all(type(v) is int for v in (size,count,duration))
                            and 1<=size<=100_000_000 and 1<=count<=600 and 500<=duration<=3500):
                        flow.received=(time.monotonic(),round(size*.008/duration,2),round(count*1000/duration,1))
                elif private and action == 'rtt' and type(data.get('n')) is int:
                    enqueue({'t': 'rtt', 'n': data['n'], 'route': self.tail.view(self.port)['route']})
                elif action == 'screen':
                    requested_screen = int(data.get('index', 0))
                    screens = self.screens()
                    if requested_screen not in range(len(screens)):
                        await out_q.put({'t': 'error', 'code': 'SCREEN_UNAVAILABLE', 'message': 'Selected display is no longer available.'})
                    else:
                        changed = requested_screen != stream_state['active_screen']
                        restart_avc = changed and stream_task is not None and stream_state['codec'] == AVC_STREAM
                        if restart_avc:
                            await stop_stream()
                        stream_state['screens'] = screens
                        stream_state['active_screen'] = requested_screen
                        # An acknowledgement is not a disposable picture. Deliver it before the new IDR.
                        await out_q.put({'t': 'screen', 'selected': requested_screen, 'screens': screens})
                        if restart_avc:
                            await start_stream(AVC_STREAM)
                elif action == 'stream':
                    if data.get('on') and self.linktest.owner is ws and self.linktest.phase != 'prepare':
                        continue
                    if data.get('on'):
                        stream_state['screens'] = self.screens()
                        codec = AVC_STREAM if data.get('codec') == AVC_STREAM and avc_available else 'jpeg'
                        next_udp=private and codec==AVC_STREAM and data.get('udpVideo')==1
                        next_hevc=private and codec==AVC_STREAM and not hevc_blocked and data.get('hevc') is True
                        if (stream_task is None or stream_task.done() or codec != stream_state['codec']
                                or next_udp!=try_udp or next_hevc!=use_hevc):
                            try_udp,use_hevc=next_udp,next_hevc
                            await start_stream(codec)
                    else:
                        await stop_stream()
                elif action == 'next':
                    # Single-frame request, kept for manual refresh and backward compat.
                    try:
                        import mss
                        monitors = stream_state['screens']
                        idx = stream_state['active_screen']
                        monitor = monitors[idx] if 0 <= idx < len(monitors) else (monitors[0] if monitors else None)
                        if monitor is not None:
                            jpeg = await asyncio.to_thread(
                                capture_gdi, monitor, int(stream_state['quality']), int(stream_state['resolution']))
                            enqueue(jpeg)
                    except Exception as exc:
                        enqueue({'t': 'error', 'code': 'CAPTURE', 'message': f'屏幕采集失败 / Screen capture failed: {str(exc)[:140]}'})
                elif action == 'settings':
                    previous = (stream_state['frame_rate'], stream_state['resolution'], stream_state['quality'])
                    rate_changed=modern_video and flow.configure(data.get('wanMode',0),data.get('wanMbps',15))
                    if rate_changed:wan_profile=None
                    fps_limit=(90 if modern_video else 60) if private else 120
                    stream_state['frame_rate'] = int(max(10,min(fps_limit,int(data.get('fps',90)))))
                    resolution = int(data.get('resolution', 1440))
                    stream_state['resolution'] = resolution if resolution in (0, 1080, 1440, 2160) else 1440
                    stream_state['quality'] = int(max(35, min(90, int(data.get('quality', 80)))))
                    enqueue({'t': 'settings', 'fps': stream_state['frame_rate'],
                             'resolution': stream_state['resolution']})
                    current = (stream_state['frame_rate'], stream_state['resolution'], stream_state['quality'])
                    if stream_task is not None and (previous != current or rate_changed):
                        await start_stream(stream_state['codec'])
                elif action == 'mouse':
                    try:
                        screens = stream_state['screens']
                        display = screens[stream_state['active_screen']] if stream_state['active_screen'] < len(screens) else (screens[0] if screens else {'width': 1, 'height': 1, 'left': 0, 'top': 0})
                        w = max(1, display.get('width', 1)); h = max(1, display.get('height', 1))
                        x = max(0, min(w - 1, int(float(data.get('x', 0)) * w))) + display.get('left', 0)
                        y = max(0, min(h - 1, int(float(data.get('y', 0)) * h))) + display.get('top', 0)
                        button = str(data.get('button', ''))
                        kind = str(data.get('kind', 'move'))
                        if kind == 'move_rel':
                            # Relative pointer movement from a physical touchpad/mouse
                            # (no absolute reposition, so the pointer keeps its place).
                            dx = max(-500, min(500, int(float(data.get('dx', 0)))))
                            dy = max(-500, min(500, int(float(data.get('dy', 0)))))
                            if dx or dy:
                                m.move(dx, dy)
                        else:
                            # "here": act at the pointer's current position (physical
                            # touchpad taps/clicks), without repositioning first.
                            if not data.get('here'):
                                m.position = (x, y)
                            if kind == 'click' and button in ('left', 'right', 'middle'):
                                m.click({'left': mouse.Button.left, 'right': mouse.Button.right, 'middle': mouse.Button.middle}[button])
                            elif kind == 'down' and button in ('left', 'right', 'middle'):
                                m.press({'left': mouse.Button.left, 'right': mouse.Button.right, 'middle': mouse.Button.middle}[button])
                            elif kind == 'up' and button in ('left', 'right', 'middle'):
                                m.release({'left': mouse.Button.left, 'right': mouse.Button.right, 'middle': mouse.Button.middle}[button])
                            elif kind == 'scroll':
                                dx = max(-10, min(10, int(data.get('dx', 0))))
                                dy = max(-10, min(10, int(data.get('dy', 0))))
                                if dx or dy:
                                    m.scroll(dx, dy)
                    except Exception as exc:
                        enqueue({'t': 'error', 'code': 'INPUT', 'message': str(exc)[:140]})
                elif action == 'key':
                    try:
                        key_name = str(data.get('key', ''))[:36]
                        down = bool(data.get('down', False))
                        mods = {x for x in data.get('mods', []) if isinstance(x, str)}
                        mapping = {'Enter': keyboard.Key.enter, 'Escape': keyboard.Key.esc, 'Backspace': keyboard.Key.backspace, 'Tab': keyboard.Key.tab, 'Delete': keyboard.Key.delete, 'Home': keyboard.Key.home, 'End': keyboard.Key.end, 'PageUp': keyboard.Key.page_up, 'PageDown': keyboard.Key.page_down, 'ArrowUp': keyboard.Key.up, 'ArrowDown': keyboard.Key.down, 'ArrowLeft': keyboard.Key.left, 'ArrowRight': keyboard.Key.right, ' ': keyboard.Key.space, 'Control': keyboard.Key.ctrl, 'Shift': keyboard.Key.shift, 'Alt': keyboard.Key.alt}
                        target = mapping.get(key_name, key_name if len(key_name) == 1 else None)
                        if target is not None:
                            (k.press if down else k.release)(target)
                        if data.get('repeat_text') and len(str(data['repeat_text'])) <= 12:
                            k.type(str(data['repeat_text']))
                    except Exception as exc:
                        enqueue({'t': 'error', 'code': 'INPUT', 'message': str(exc)[:140]})
        finally:
            self.linktest.remove(ws)
            await stop_stream()
            sender_task.cancel()
            await asyncio.gather(sender_task, return_exceptions=True)
            self.clients.discard(ws)
            self.tail.active.discard(ws)
            try:
                for btn in (mouse.Button.left, mouse.Button.right, mouse.Button.middle):
                    m.release(btn)
            except Exception:
                pass
        return ws

    async def _announce_lan(self):
        while True:
            try:
                if self.settings.discovery:
                    await asyncio.to_thread(announce_once, self.settings, self.device_name, self.port)
            except Exception as error:
                LOG.debug('Discovery unavailable: %s', error)
            await asyncio.sleep(1.5)

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        self.loop = loop
        asyncio.set_event_loop(loop)
        loop.set_exception_handler(lambda loop, context: LOG.error('Asyncio exception: %s', context, exc_info=context.get('exception')))
        LOG.info('Companion server loop is starting on thread %s.', threading.current_thread().name)
        runner = None
        try:
            LOG.info('Starting local companion server on port %s; display capture is on-demand.', self.port)
            access_log = LOG if os.environ.get('LANLOOM_HTTP_TRACE') == '1' else None
            runner = web.AppRunner(self.app, access_log=access_log)
            LOG.info('Creating local HTTP server runner.')
            loop.run_until_complete(runner.setup())
            LOG.info('HTTP server runner is set up.')
            bind_host = '127.0.0.1' if os.environ.get('LANLOOM_LOCAL_ONLY') == '1' else '0.0.0.0'
            site = web.TCPSite(runner, bind_host, self.port)
            LOG.info('Binding listener to %s:%s.', bind_host, self.port)
            try:
                loop.run_until_complete(site.start())
            except OSError as exc:
                self.error = str(exc)
                LOG.exception('TCP bind/start failed.')
                self.ready.set()
                return
            sockets = getattr(site._server, 'sockets', None) or ()
            if sockets:
                self.port = int(sockets[0].getsockname()[1])
            LOG.info('TCP listener created.')
            LOG.info('Local companion server started successfully on port %s.', self.port)
            ready_file = os.environ.get('LANLOOM_READY_FILE', '')
            if ready_file:
                marker = Path(ready_file)
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text(self.desktop_url(), encoding='utf-8')
            if bind_host != '127.0.0.1':
                self._advertiser = loop.create_task(self._announce_lan())
                self.tail.host_port = self.port
                self.recovery.load()
                if self.recovery.auto:
                    loop.call_soon(self.recovery.watch)
            self.ready.set()
            loop.run_forever()
        except Exception as exc:
            LOG.exception('Local companion server stopped during startup.')
            failure_file = os.environ.get('LANLOOM_FAILURE_FILE', '')
            if failure_file:
                marker = Path(failure_file)
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text(str(exc), encoding='utf-8')
            self.error = str(exc)
            self.ready.set()
        finally:
            if runner is not None:
                try:
                    loop.run_until_complete(runner.cleanup())
                except Exception:
                    LOG.warning('Server cleanup did not complete cleanly.', exc_info=True)
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def desktop_url(self) -> str:
        return f'http://127.0.0.1:{self.port}/desktop/{self.host_token}/'

    def stop(self) -> None:
        loop = self.loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)


class HostPowerGuard:
    """Prevent only system sleep while at least one paired controller is active."""

    def __init__(self, server: HostServer):
        self.server = server
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name='lanloom-power-policy', daemon=True)
        self._thread.start()

    def _run(self) -> None:
        kernel = None
        if os.name == 'nt':
            try:
                import winforms
                kernel = winforms.kernel32
            except Exception:
                LOG.warning('Power policy API is unavailable.', exc_info=True)
        try:
            while not self._stop.is_set():
                if kernel is not None:
                    flags = 0x80000000  # ES_CONTINUOUS; never add ES_DISPLAY_REQUIRED.
                    if self.server.settings.sleep_guard and self.server.clients:
                        flags |= 0x00000001  # ES_SYSTEM_REQUIRED
                    try:
                        kernel.SetThreadExecutionState(flags)
                    except Exception:
                        LOG.warning('Could not set sleep-prevention state.', exc_info=True)
                self._stop.wait(1.0)
        finally:
            if kernel is not None:
                try:
                    kernel.SetThreadExecutionState(0x80000000)
                except Exception:
                    pass

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)


class EmbeddedWebView:
    """Native WinForms window containing a WebView2 control for the complete app UI.

    The page is loaded from the app's own loopback server so its original origin,
    fetch API and WebSocket session work without jumping to an external browser.
    """

    WIDTH = 1240
    HEIGHT = 860
    MIN_WIDTH = 980
    MIN_HEIGHT = 660

    def __init__(self, url: str, storage_path: Path, *, debug: bool = False, extra_args: str = ''):
        self.url = url
        self.storage_path = storage_path
        self.debug = debug
        self.extra_args = extra_args
        self.ready = threading.Event()
        self.closed = threading.Event()
        self.error = ''
        self.confirm_close = None
        self._force_close = False
        self._recovery_attempts = 0
        self._retry_timer = None
        self._recovering = False
        self._navigation_ok = False
        self._core = None
        self._mount_count = 0
        self._thread = None
        self._form = None
        self.start_minimized = False
        self._webview = None
        self._dll_dir = None
        assets = resource_path('webview2')
        if not assets.is_dir():
            raise RuntimeError(f'缺少内嵌界面组件：{assets}')
        if hasattr(os, 'add_dll_directory'):
            self._dll_dir = os.add_dll_directory(str(assets))
        os.environ['PATH'] = str(assets) + os.pathsep + os.environ.get('PATH', '')
        import clr
        self._clr = clr
        clr.AddReference(str(assets / 'Microsoft.Web.WebView2.Core.dll'))
        clr.AddReference(str(assets / 'Microsoft.Web.WebView2.WinForms.dll'))
        import System.Windows.Forms as WF
        from System.Drawing import Color, Size
        from System.Threading import ApartmentState, Thread, ThreadStart
        from System import Action
        from Microsoft.Web.WebView2.WinForms import CoreWebView2CreationProperties, WebView2
        self._WF = WF
        self._Color = Color
        self._Size = Size
        self._Thread = Thread
        self._ThreadStart = ThreadStart
        self._ApartmentState = ApartmentState
        self._Action = Action
        self._WebView2 = WebView2
        self._CreationProperties = CoreWebView2CreationProperties

    def start(self) -> None:
        self._thread = self._Thread(self._ThreadStart(self._run_ui))
        self._thread.SetApartmentState(self._ApartmentState.STA)
        self._thread.Start()

    def _run_ui(self) -> None:
        WF = self._WF
        try:
            WF.Application.EnableVisualStyles()
            form = WF.Form()
            if getattr(sys, 'frozen', False):
                form.HandleCreated += self._on_taskbar_handle
            form.Text = APP_NAME
            try:
                from System.Drawing import Icon
                self._window_icon = Icon(str(resource_path('web/lanloom.ico')), 32, 32)
                form.Icon = self._window_icon
                form.ShowIcon = True
            except Exception:
                LOG.warning('Could not load the application icon.', exc_info=True)
            form.ClientSize = self._Size(self.WIDTH, self.HEIGHT)
            form.MinimumSize = self._Size(self.MIN_WIDTH, self.MIN_HEIGHT)
            form.StartPosition = WF.FormStartPosition.CenterScreen
            form.BackColor = self._Color.FromArgb(243, 244, 248)
            self._form = form
            form.FormClosing += self._on_form_closing
            form.FormClosed += self._on_form_closed
            self._mount_webview(form, self.extra_args)
            if '--login' in sys.argv[1:] and self.start_minimized:
                form.WindowState = WF.FormWindowState.Minimized
            form.Show()
            if not self._force_close:
                WF.Application.Run()
        except Exception as exc:
            self._fail(f'无法创建桌面应用窗口：{exc}')
        finally:
            self.closed.set()
            self.ready.set()

    def _mount_webview(self, form, extra_args: str) -> None:
        """Create the WebView2 control and start navigating to the embedded page."""
        webview = self._WebView2()
        webview.Dock = self._WF.DockStyle.Fill
        props = self._CreationProperties()
        props.UserDataFolder = str(self.storage_path)
        try:
            props.set_IsInPrivateModeEnabled(False)
        except Exception:
            pass
        browser_args = '--disable-features=ElasticOverscroll'
        if extra_args.strip():
            browser_args += ' ' + extra_args.strip()
        props.AdditionalBrowserArguments = browser_args
        webview.CreationProperties = props
        self._webview = webview
        self._mount_count += 1
        webview.CoreWebView2InitializationCompleted += self._on_init_completed
        form.Controls.Add(webview)
        try:
            webview.EnsureCoreWebView2Async(None)
        except Exception as exc:
            self._fail(f'无法初始化内嵌 WebView2：{exc}')

    def _fail(self, message: str) -> None:
        if not self.error:
            self.error = message
        LOG.error('Embedded window error: %s', message)
        self._force_close = True
        self.ready.set()
        form = self._form
        if form is not None and not form.IsDisposed:
            try:
                form.Close()
            except Exception:
                LOG.exception('Could not close failed window.')

    def _on_init_completed(self, sender, args) -> None:
        try:
            try:
                if sender is not self._webview and not sender.Equals(self._webview):
                    return
            except Exception:
                pass
            if not args.IsSuccess:
                self._on_init_failed(args)
                return
            core = sender.CoreWebView2
            self._core = core
            settings = core.Settings
            settings.AreBrowserAcceleratorKeysEnabled = bool(self.debug)
            settings.AreDefaultContextMenusEnabled = bool(self.debug)
            settings.AreDefaultScriptDialogsEnabled = True
            settings.AreDevToolsEnabled = bool(self.debug)
            settings.IsBuiltInErrorPageEnabled = True
            settings.IsScriptEnabled = True
            settings.IsWebMessageEnabled = True
            settings.IsStatusBarEnabled = False
            settings.IsSwipeNavigationEnabled = False
            settings.IsZoomControlEnabled = False
            core.NewWindowRequested += self._on_new_window
            core.NavigationStarting += self._on_navigation_starting
            core.DownloadStarting += self._on_download_starting
            core.NavigationCompleted += self._on_navigation_completed
            core.ProcessFailed += self._on_process_failed
            core.Navigate(self.url)
            self.ready.set()
        except Exception as exc:
            self._fail(f'无法初始化内嵌 WebView2：{exc}')

    def _on_init_failed(self, args) -> None:
        """The WebView2 controller could not be created at all (IsSuccess=False).

        This is distinct from a navigation failure or a process crash: on some
        GPUs (e.g. after switching an Optimus laptop to discrete-only mode) the
        Chromium GPU process aborts before the controller is created, and
        ``CreateCoreWebView2ControllerAsync`` returns E_ABORT after ~20 s. Retry
        once with the same compatibility flags used for navigation failures.
        """
        if self._force_close or self.closed.is_set() or self._recovering:
            return
        reason = ''
        try:
            reason = str(args.InitializationException or '') or 'WebView2 initialization failed'
        except Exception:
            reason = 'WebView2 initialization failed'
        if self._recovery_attempts < self._recovery_limit():
            self._recovery_attempts += 1
            LOG.warning('Embedded WebView2 initialization failed (%s); retrying with compatibility flags (attempt %d).',
                        reason[:180], self._recovery_attempts)
            try:
                self._remount_for_compatibility()
            except Exception as exc:
                LOG.exception('Could not remount after a WebView2 initialization failure.')
                self._fail(f'无法初始化内嵌 WebView2：{exc}')
            return
        self._fail(f'无法初始化内嵌 WebView2：{reason}')

    def _on_new_window(self, sender, args) -> None:
        try:
            args.Handled = True
        except Exception:
            LOG.exception('Could not cancel a new-window request.')

    def _on_navigation_starting(self, sender, args) -> None:
        try:
            uri = str(args.Uri or '')
            if uri != 'about:blank' and not uri.startswith(self.url):
                args.Cancel = True
                LOG.warning('Blocked navigation outside the embedded app: %s', uri[:180])
        except Exception:
            LOG.exception('Navigation guard failed.')

    def _on_download_starting(self, sender, args) -> None:
        try:
            args.Cancel = True
        except Exception:
            LOG.exception('Could not cancel a WebView download.')

    def _on_process_failed(self, sender, args) -> None:
        """A browser/renderer process died (e.g. the GPU sandbox killed the browser).

        In that case WebView2 does not always raise NavigationCompleted, so the
        control would otherwise sit on a blank window with no error at all.
        """
        if self._force_close or self.closed.is_set() or self._recovering:
            return
        try:
            if self._core is not None and sender is not self._core and not sender.Equals(self._core):
                return
        except Exception:
            pass
        try:
            kind = str(args.ProcessFailedKind)
        except Exception:
            kind = 'unknown'
        fatal_kinds = ('BrowserProcessExited', 'RenderProcessExited')
        if self._navigation_ok and not any(name in kind for name in fatal_kinds):
            # Helper processes (GPU, utility, crashpad) are restarted by WebView2
            # on their own; only a dead browser or main renderer blanks the page.
            LOG.info('Embedded WebView2 helper process restarted (%s); keeping the window.', kind)
            return
        if self._recovery_attempts >= self._recovery_limit():
            self._fail(f'内嵌界面加载失败：WebView2 进程异常退出（{kind}）')
            return
        self._recovery_attempts += 1
        LOG.warning('Embedded WebView2 process failed (%s); retrying with compatibility flags (attempt %d).',
                    kind, self._recovery_attempts)
        try:
            self._remount_for_compatibility()
        except Exception as exc:
            LOG.exception('Could not remount after a WebView2 process failure.')
            self._fail(f'内嵌界面加载失败：{exc}')

    def _recovery_limit(self) -> int:
        # Two attempts while the page has never loaded; one extra if a page that
        # had been working loses its browser/main renderer later on.
        return 3 if self._navigation_ok else 2

    def _on_navigation_completed(self, sender, args) -> None:
        if self._force_close or self.closed.is_set() or self._recovering:
            return
        try:
            if self._core is not None and sender is not self._core and not sender.Equals(self._core):
                return
        except Exception:
            pass
        try:
            if args.IsSuccess:
                self._navigation_ok = True
                return
            if self._recovery_attempts < self._recovery_limit():
                # Some locked-down Windows setups deny the Chromium GPU/broker
                # sandbox (WebView2 reports ConnectionAborted while the GPU process
                # exits with access-denied). Automatic retries with compatibility
                # flags, each started only after the old browser process has exited,
                # keep the embedded UI usable instead of failing the launch.
                self._recovery_attempts += 1
                status = str(args.WebErrorStatus)
                LOG.warning('Embedded page failed to load (%s); retrying with compatibility flags (attempt %d).',
                            status, self._recovery_attempts)
                self._remount_for_compatibility()
                return
            self._fail(f'内嵌界面加载失败：{args.WebErrorStatus}')
        except Exception as exc:
            LOG.exception('Navigation completion callback failed.')
            self._fail(f'内嵌界面加载失败：{exc}')

    def _remount_for_compatibility(self) -> None:
        if self._recovering:
            return
        form = self._form
        old = self._webview
        if form is None or old is None or form.IsDisposed:
            raise RuntimeError('embedded window is no longer available')
        self._recovering = True
        try:
            old.CoreWebView2InitializationCompleted -= self._on_init_completed
        except Exception:
            LOG.exception('Could not detach old WebView2 initialisation handler.')
        try:
            form.Controls.Remove(old)
        except Exception:
            LOG.exception('Could not detach old WebView2 control.')
        try:
            old.Dispose()
        except Exception:
            LOG.exception('Could not dispose old WebView2 control.')
        self._webview = None
        # Wait for the previous WebView2 browser process to exit before creating the
        # replacement: WebView2 reuses a still-running browser process for the same
        # user-data folder and would silently ignore the new compatibility flags.
        timer = self._WF.Timer()
        timer.Interval = 1300
        self._retry_timer = timer

        def mount_replacement(sender=None, event_args=None):
            try:
                timer.Stop()
                timer.Dispose()
            except Exception:
                pass
            if self._retry_timer is timer:
                self._retry_timer = None
            if self._force_close or self.closed.is_set() or form.IsDisposed:
                return
            self._recovering = False
            try:
                self._mount_webview(form, (self.extra_args + ' --no-sandbox --disable-gpu').strip())
                LOG.warning('Embedded window restarted with compatibility flags (attempt %d).', self._recovery_attempts)
            except Exception as exc:
                LOG.exception('Could not remount WebView2 with compatibility flags.')
                self._fail(f'内嵌界面加载失败：{exc}')

        timer.Tick += mount_replacement
        timer.Start()

    def _on_form_closing(self, sender, args) -> None:
        try:
            if not self._force_close and callable(self.confirm_close):
                if not self.confirm_close():
                    args.Cancel = True
        except Exception:
            LOG.exception('Close confirmation failed.')

    def _on_taskbar_handle(self, sender, args) -> None:
        try:
            set_taskbar_window(sender.Handle.ToInt64(), sys.executable)
        except Exception:
            LOG.warning('Taskbar metadata unavailable; keeping the window icon.', exc_info=True)

    def _on_form_closed(self, sender, args) -> None:
        if getattr(sys, 'frozen', False) and sender.IsHandleCreated:
            try:
                set_taskbar_window(sender.Handle.ToInt64(), sys.executable, clear=True)
            except Exception:
                LOG.debug('Taskbar metadata already released.', exc_info=True)
        self.closed.set()
        timer = self._retry_timer
        self._retry_timer = None
        if timer is not None:
            try:
                timer.Stop()
                timer.Dispose()
            except Exception:
                pass
        try:
            # Application.Run() has no form argument here, so closing the form
            # alone does not stop the WinForms message loop.
            self._WF.Application.Exit()
        except Exception:
            LOG.exception('Could not stop the WinForms message loop.')

    def confirm(self, text: str, title: str) -> bool:
        try:
            result = self._WF.MessageBox.Show(
                self._form, text, title, self._WF.MessageBoxButtons.OKCancel,
                self._WF.MessageBoxIcon.Question)
            return result == self._WF.DialogResult.OK
        except Exception:
            LOG.exception('Could not display close confirmation.')
            return True

    def close(self, force: bool = False) -> None:
        self._force_close = self._force_close or force
        form = self._form
        if form is None or form.IsDisposed:
            return
        try:
            def _close():
                if not form.IsDisposed:
                    form.Close()
            if form.InvokeRequired:
                form.Invoke(self._Action(_close))
            else:
                _close()
        except Exception:
            LOG.exception('Could not close the embedded window.')

    def wait_closed(self) -> None:
        thread = self._thread
        while thread is not None and thread.IsAlive:
            thread.Join(200)


class HostApplication:
    """Runs the local server and one complete app window with embedded WebView2."""

    def __init__(self):
        if os.name != 'nt':
            raise OSError('Lanloom Flow desktop requires Windows 10 or newer with WebView2 Runtime.')
        self.settings = read_settings()
        self.server = HostServer(self.settings)
        self.power = HostPowerGuard(self.server)
        self.webview: EmbeddedWebView | None = None
        self._stopped = False

    def _storage_path(self) -> Path:
        folder = Path(os.environ.get('APPDATA', str(Path.home()))) / 'LanloomFlow' / 'WebView2'
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _confirm_close(self) -> bool:
        if not self.server.clients or self.webview is None:
            return True
        return self.webview.confirm('所有平板和手机会立即断开。确定关闭局域网远控？', '断开远程连接')

    def _close_window(self, force: bool = True) -> None:
        if self.webview is not None:
            self.webview.close(force=force)

    def _shutdown(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self.power.stop()
        self.server.stop()

    def run(self) -> None:
        sync_autostart(self.settings)
        threading.Thread(target=self.server.run, name='lanloom-network', daemon=True).start()
        if not self.server.ready.wait(12):
            self._shutdown()
            raise RuntimeError('本机远控服务在 12 秒内未就绪。')
        if self.server.error:
            self._shutdown()
            raise RuntimeError(self.server.error)
        self.server.on_quit = self._close_window
        self.power.start()
        self.webview = EmbeddedWebView(
            self.server.desktop_url(), self._storage_path(),
            debug=os.environ.get('LANLOOM_WEBVIEW_DEBUG') == '1',
            extra_args=os.environ.get('LANLOOM_WEBVIEW_ARGS', ''),
        )
        # Keep first-time approval visible. Subsequent sign-ins need no interaction.
        recovery = self.server.recovery
        self.webview.start_minimized = not recovery.auto or bool(recovery.device)
        self.webview.confirm_close = self._confirm_close
        try:
            self.webview.start()
            # A failed WebView2 controller creation can take ~20 s to surface
            # (E_ABORT) before the compatibility remount runs, so wait long enough
            # for "fail -> remount -> succeed" instead of timing out early.
            if not self.webview.ready.wait(60):
                self.webview.close(force=True)
                raise RuntimeError('内嵌界面初始化超时，请确认已安装 Microsoft Edge WebView2 Runtime。')
            if self.webview.error:
                raise RuntimeError(self.webview.error)
            self.webview.wait_closed()
        finally:
            self._shutdown()


def main() -> int:
    """Canonical application entry point used by source and one-file builds."""
    try:
        enable_dpi_awareness()
        configure_logging()
        set_taskbar_identity()
        HostApplication().run()
        return 0
    except Exception as exc:
        LOG.exception('Lanloom failed to start its embedded window or services.')
        failure_file = os.environ.get('LANLOOM_FAILURE_FILE', '')
        if failure_file:
            try:
                marker = Path(failure_file)
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text(repr(exc), encoding='utf-8')
            except Exception:
                pass
        try:
            import winforms
            winforms.user32.MessageBoxW(None, str(exc)[:600], 'Lanloom Flow 启动失败', 0x10)
        except Exception as dialog_error:
            LOG.error('Could not display the one-shot startup message: %r', dialog_error)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
