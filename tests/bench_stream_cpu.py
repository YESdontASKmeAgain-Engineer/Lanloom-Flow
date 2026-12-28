"""Opt-in Windows capture benchmark. Loopback only; no input, image files or external traffic.

Run from the project root: python -m tests.bench_stream_cpu jpeg 2160 90 6
or: python -m tests.bench_stream_cpu avc 2160 90 6
"""
import asyncio
import base64
import ctypes
from ctypes import wintypes
import json
import os
import secrets
import subprocess
import sys
import time
from unittest.mock import patch

from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer
import host


def encoder_seconds(process):
    stamps = (ctypes.c_ulonglong * 4)()
    valid = ctypes.windll.kernel32.GetProcessTimes(wintypes.HANDLE(int(process._handle)),
                                                  *[ctypes.byref(stamps, i * 8) for i in range(4)])
    if not valid:
        raise ctypes.WinError()
    return (stamps[2] + stamps[3]) / 10_000_000


async def run(mode, resolution, fps, seconds):
    host.enable_dpi_awareness()
    server = host.HostServer(host.Settings(f'{secrets.randbelow(1000000):06d}', sleep_guard=False))
    selected = server.screens()[0]
    children = []
    popen = subprocess.Popen

    def track(args, *a, **kw):
        p = popen(args, *a, **kw)
        if 'h264_nvenc' in args:
            children.append(p)
        return p

    def child_time():
        return sum(encoder_seconds(p) for p in children)

    def summary():
        return time.perf_counter(), time.process_time(), child_time()

    messages = []
    cfg = b''
    pipeline = 'JPEG'
    width, height = None, None
    first_output = None
    with patch.object(host.mouse, 'Controller'), patch.object(host.keyboard, 'Controller'), \
            patch.object(subprocess, 'Popen', side_effect=track):
        async with TestClient(TestServer(server.app, host='127.0.0.1')) as client:
            async with client.ws_connect('/ws', max_msg_size=16 * 1024 * 1024) as ws:
                await ws.send_json({'t': 'pair', 'pin': server.settings.pin})
                paired = await ws.receive_json(timeout=6)
                codec = 'jpeg' if mode == 'jpeg' else host.AVC_STREAM
                assert codec in paired['codecs']
                await ws.send_json({'t': 'settings', 'fps': fps, 'resolution': resolution, 'quality': 80})
                ack = await ws.receive_json(timeout=3)
                assert ack['resolution'] == resolution
                if mode == 'avc' and os.environ.get('LANLOOM_EXPECT_PIPELINE'):
                    assert host.direct_output(selected) is not None, 'DXGI display mapping unavailable'
                before = time.perf_counter()
                await ws.send_json({'t': 'stream', 'on': True, 'codec': codec})
                start = None
                ticks = []
                size = count = 0
                while True:
                    msg = await ws.receive(timeout=5)
                    now = time.perf_counter()
                    if msg.type == WSMsgType.TEXT:
                        info = json.loads(msg.data)
                        if info['t'] == 'error':
                            raise RuntimeError(info['message'])
                        if info['t'] == 'video':
                            width, height = info['width'], info['height']
                            pipeline = info.get('pipeline', 'raw-pipe')
                            cfg = base64.b64decode(info['sps']) + base64.b64decode(info['pps'])
                        continue
                    assert msg.type == WSMsgType.BINARY, msg.type
                    if mode == 'avc':
                        if msg.data.startswith(b'\xff\xd8'):
                            continue
                        assert cfg and msg.data.startswith(host.NAL_PREFIX)
                        if len(messages) < 90:
                            messages.append(msg.data)
                    elif not width:
                        with host.Image.open(host.io.BytesIO(msg.data)) as image:
                            width, height = image.size
                    if first_output is None:
                        first_output = now
                    if start is None:
                        if now - first_output >= 1.0:
                            start = summary()
                        continue
                    ticks.append(now - start[0])
                    count += 1
                    size += len(msg.data)
                    if now - start[0] >= seconds:
                        end = summary()
                        break
                await ws.send_json({'t': 'stream', 'on': False})
                await ws.send_json({'t': 'settings', 'fps': fps, 'resolution': resolution, 'quality': 80})
                while True:
                    reply = await ws.receive(timeout=5)
                    if reply.type == WSMsgType.TEXT and json.loads(reply.data).get('t') == 'settings':
                        break
                    assert reply.type == WSMsgType.BINARY
                assert all(p.poll() is not None for p in children), 'encoder did not stop'
    if mode == 'avc' and os.environ.get('LANLOOM_EXPECT_PIPELINE'):
        assert pipeline == os.environ['LANLOOM_EXPECT_PIPELINE'], pipeline
    duration = end[0] - start[0]
    normalized = 100 / (duration * os.cpu_count())
    py = (end[1] - start[1]) * normalized
    enc = (end[2] - start[2]) * normalized
    print(f'{pipeline} monitor={selected["width"]}x{selected["height"]} requested={resolution}/{fps} '
          f'sent={width}x{height} first_ms={(first_output-before)*1000:.0f} measured_s={duration:.2f} '
          f'frames={count} fps={count/duration:.2f} Mbps={size*8/duration/1e6:.1f} '
          f'host_and_loopback_cpu={py:.2f}% encoder_cpu={enc:.2f}% cpu_sum={py+enc:.2f}%')
    bins = [sum(i <= t < i + 1 for t in ticks) for i in range(int(seconds))]
    if bins:
        print('full 1s windows: min=%d max=%d below60=%d/%d' % (min(bins), max(bins), sum(n < 60 for n in bins), len(bins)))
    if messages:
        proc = subprocess.run([host.ffmpeg_path(), '-hide_banner', '-v', 'info', '-xerror', '-f', 'h264',
                               '-i', 'pipe:0', '-vf', 'scale=32:20,format=rgb24', '-fps_mode', 'passthrough',
                               '-f', 'rawvideo', 'pipe:1'],
                              input=cfg + b''.join(messages), capture_output=True, timeout=15,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        details = proc.stderr.decode('utf-8', 'replace')
        assert proc.returncode == 0 and 'yuv420p' in details and f'{width}x{height}' in details, details[-500:]
        decoded = len(proc.stdout) // (32 * 20 * 3)
        assert decoded == len(messages)
        print(f'decoded={decoded}/{len(messages)} yuv420p, encoder cleanup OK; timestamps count transmitted frames, not unique desktop changes')


if __name__ == '__main__':
    mode, resolution, fps, seconds = sys.argv[1:]
    assert mode in ('avc', 'jpeg') and os.name == 'nt'
    asyncio.run(run(mode, int(resolution), int(fps), float(seconds)))
