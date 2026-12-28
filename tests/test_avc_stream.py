"""Loopback tests: no access to a live remote session, real desktop, or mouse."""
import asyncio
import base64
import io
import os
import subprocess
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

import host


class FakeScreen:
    def __init__(self):
        self.pixels = np.full((1350, 2160, 3), (28, 112, 210), dtype=np.uint8)
        self.pixels[100:600, 100:1200] = (190, 80, 40)
        self.index = 0

    def grab(self, new_frame_only=True):
        self.index += 1
        self.pixels[900:1000, :, :] = (20 + self.index * 3 % 220, 50, 90)
        return self.pixels

    def release(self):
        pass


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.api = host.HostServer(host.Settings('305182', sleep_guard=False))
        for mock in [patch.object(host.mouse, 'Controller'), patch.object(host.keyboard, 'Controller'),
                     patch.object(self.api, 'screens', return_value=[{'width': 2160, 'height': 1350, 'index': 0}]),
                     patch.object(host, 'wg_backend_available', return_value=True),
                     patch.object(host, 'dxcam_backend', return_value='dxgi'),
                     patch.object(host, 'direct_output', return_value=None),
                     patch.object(host, 'h264_available', return_value=True),
                     patch('dxcam.create', side_effect=lambda **kwargs: FakeScreen())]:
            mock.start()
            self.addCleanup(mock.stop)
        self.client = TestClient(TestServer(self.api.app, host='127.0.0.1'))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.ws = await self.client.ws_connect('/ws', max_msg_size=16 * 1024 * 1024)
        await self.ws.send_json({'t': 'pair', 'pin': self.api.settings.pin})
        paired = await self.ws.receive_json(timeout=3)
        self.assertEqual(paired['codecs'], [host.AVC_STREAM, 'jpeg'])
        await self.ws.send_json({'t': 'settings', 'resolution': 2160, 'fps': 60, 'quality': 80})
        self.assertEqual((await self.ws.receive_json(timeout=3))['resolution'], 2160)

    async def start(self, codec):
        await self.ws.send_json({'t': 'stream', 'on': True, 'codec': codec})

    async def jpeg(self):
        for _ in range(24):
            packet = await self.ws.receive(timeout=4)
            if packet.type == WSMsgType.BINARY and packet.data.startswith(b'\xff\xd8'):
                frame = cv2.imdecode(np.frombuffer(packet.data, np.uint8), cv2.IMREAD_COLOR)
                self.assertEqual(frame.shape, (1350, 2160, 3))
                self.assertGreater(frame[50, 50, 2], 160)
                return
        self.fail('No JPEG came through after the stream switch')

    async def test_cycle_monitors_and_recover_after_removal(self):
        displays = [dict(index=0, width=2560, height=1600), dict(index=1, width=2240, height=1400)]
        self.api.screens.return_value = displays
        for target in (1, 0, 1):
            await self.ws.send_json({'t': 'screen', 'index': target})
            ack = await self.ws.receive_json(timeout=3)
            self.assertEqual(ack, {'t': 'screen', 'selected': target, 'screens': displays})
        self.api.screens.return_value = displays[:1]
        await self.ws.send_json({'t': 'screen', 'index': 1})
        self.assertEqual((await self.ws.receive_json(timeout=3))['code'], 'SCREEN_UNAVAILABLE')
        await self.ws.send_json({'t': 'screen', 'index': 0})
        self.assertEqual(await self.ws.receive_json(timeout=3),
                         {'t': 'screen', 'selected': 0, 'screens': displays[:1]})

    async def test_jpeg_fallback_then_resume_avc_on_new_screen(self):
        import json
        from unittest.mock import MagicMock
        self.api.screens.return_value = [dict(index=0,width=2560,height=1600),dict(index=1,width=2240,height=1400)]
        seen = []
        preview = host.wg_encode_jpeg(FakeScreen().pixels,80,0)
        def build(w,h,**kwargs):
            seen.append(kwargs['output_idx'])
            stop = host.threading.Event()
            enc = MagicMock(width=w,height=h,pipeline='D3D11-NVENC')
            enc.proc.poll.return_value = None
            enc.proc.terminate.side_effect = stop.set
            def packets():
                yield (b'sps',b'pps'), host.NAL_PREFIX + b'\x65\x10'
                stop.wait(4)
            enc.packets.side_effect = packets
            return enc
        async def until(name):
            async with asyncio.timeout(6):
                while True:
                    msg = await self.ws.receive()
                    if msg.type == WSMsgType.BINARY: continue
                    self.assertEqual(msg.type,WSMsgType.TEXT)
                    data = json.loads(msg.data)
                    self.assertNotEqual(data['t'],'error')
                    if data['t']==name: return data
        with patch.object(host,'direct_output',side_effect=lambda m:m['index']), patch.object(host,'capture_gdi',return_value=preview), patch.object(host,'H264Encoder',side_effect=build):
            await self.start(host.AVC_STREAM)
            self.assertEqual((await until('video'))['width'],2560)
            await self.ws.send_json({'t':'screen','index':1})
            self.assertEqual((await until('screen'))['selected'],1)
            self.assertEqual((await until('video'))['width'],2240)
            await self.start('jpeg')
            await self.jpeg()
            await self.ws.send_json({'t':'screen','index':0})
            self.assertEqual((await until('screen'))['selected'],0)
            await self.start(host.AVC_STREAM)
            self.assertEqual((await until('video'))['width'],2560)
            self.assertEqual(await self.ws.receive_bytes(timeout=4),host.NAL_PREFIX+b'\x65\x10')
            self.assertEqual(seen,[0,1,0])
            await self.ws.send_json({'t':'stream','on':False})

    async def test_legacy_controller_gets_jpeg(self):
        await self.start('h264')
        await self.jpeg()
        await self.jpeg()

    async def test_encoder_failure_switch_without_repairing(self):
        with patch.object(host, 'H264Encoder', side_effect=RuntimeError('simulated encoder failure')):
            await self.start(host.AVC_STREAM)
            await self.jpeg()
            self.assertEqual((await self.ws.receive_json(timeout=4))['code'], 'CAPTURE')
            await self.start('jpeg')
            await self.jpeg()
            await self.jpeg()

    async def test_direct_path_uses_no_cpu_capture_and_closes_on_switch(self):
        from unittest.mock import MagicMock
        started = host.threading.Event()
        stopped = host.threading.Event()
        preview = host.wg_encode_jpeg(FakeScreen().pixels, 80, 0)
        enc = MagicMock(width=2160, height=1350, pipeline='D3D11-NVENC')
        enc.proc.poll.return_value = None
        enc.proc.terminate.side_effect = stopped.set
        def packets():
            started.set()
            yield (b'sps', b'pps'), host.NAL_PREFIX + b'\x65\x10'
            stopped.wait(3)
        enc.packets.side_effect = packets
        with patch.object(host, 'direct_output', return_value=0), \
             patch.object(host, 'capture_gdi', return_value=preview) as shot, \
             patch.object(host, 'H264Encoder', return_value=enc) as factory:
            await self.start(host.AVC_STREAM)
            await self.jpeg()
            cfg = await self.ws.receive_json(timeout=4)
            self.assertEqual(cfg['pipeline'], 'D3D11-NVENC')
            self.assertEqual(await self.ws.receive_bytes(timeout=4), host.NAL_PREFIX + b'\x65\x10')
            self.assertTrue(started.is_set())
            self.assertFalse(factory.call_args.kwargs['resize'])
            self.assertEqual(factory.call_args.kwargs['output_idx'], 0)
            await self.start('jpeg')
            await self.jpeg()
            self.assertTrue(stopped.is_set())
            enc.feed.assert_not_called()
            enc.close.assert_called_once()
            shot.assert_called_once()

    async def test_failed_direct_start_retries_with_raw_nvenc(self):
        from unittest.mock import MagicMock
        preview = host.wg_encode_jpeg(FakeScreen().pixels, 80, 0)
        enc = MagicMock(width=2160, height=1350, pipeline='raw-pipe-NVENC')
        enc.proc.poll.return_value = None
        stopped = host.threading.Event()
        enc.proc.terminate.side_effect = stopped.set
        def packets():
            yield (b'sps', b'pps'), host.NAL_PREFIX + b'\x65\x10'
            stopped.wait(3)
        enc.packets.side_effect = packets
        with patch.object(host, 'direct_output', return_value=0), \
             patch.object(host, 'capture_gdi', return_value=preview), \
             patch.object(host, 'H264Encoder', side_effect=[OSError('test D3D11 failure'), enc]) as factory:
            await self.start(host.AVC_STREAM)
            await self.jpeg()
            await self.jpeg()
            self.assertEqual((await self.ws.receive_json(timeout=4))['pipeline'], 'raw-pipe-NVENC')
            self.assertEqual(factory.call_count, 2)
            self.assertNotIn('output_idx', factory.call_args.kwargs)
            await self.start('jpeg')
            await self.jpeg()
            self.assertTrue(stopped.is_set())

    async def test_gdi_fallback(self):
        image = host.wg_encode_jpeg(FakeScreen().pixels, 80, 0)
        with patch('dxcam.create', side_effect=RuntimeError('simulated capture failure')), \
             patch.object(host, 'capture_gdi', return_value=image):
            await self.start('jpeg')
            await self.jpeg()
            await self.jpeg()

    @unittest.skipUnless(os.getenv('LANLOOM_TEST_NVENC') == '1', 'Opt-in test on an NVENC machine')
    async def test_real_avc_roundtrip_and_hot_switch(self):
        count = 90
        start = time.monotonic()
        await self.start(host.AVC_STREAM)
        await self.jpeg()
        config = await self.ws.receive_json(timeout=5)
        self.assertEqual(config['codec'], host.AVC_STREAM)
        self.assertEqual((config['width'], config['height']), (2160, 1350))
        sps, pps = (base64.b64decode(config[k], validate=True) for k in ('sps', 'pps'))
        self.assertEqual(sps[:6], b'\x00\x00\x00\x01\x67\x64')
        self.assertEqual(pps[:5], b'\x00\x00\x00\x01\x68')
        pictures = []
        for i in range(count):
            data = await self.ws.receive_bytes(timeout=5)
            if not pictures:
                first = time.monotonic()
            self.assertTrue(data.startswith(host.NAL_PREFIX))
            kinds = [nal[0] & 31 for nal in data.split(host.NAL_PREFIX) if nal]
            if i == 0:
                self.assertIn(5, kinds)
            self.assertTrue({1, 5}.intersection(kinds), f'No picture slice in AU {i}')
            pictures.append(data)
        dt = time.monotonic() - first
        await self.start('jpeg')
        await self.jpeg()
        await self.jpeg()
        await self.ws.send_json({'t': 'stream', 'on': False})
        await self.ws.close()
        def decode():
            return subprocess.run([host.ffmpeg_path(), '-hide_banner', '-v', 'info', '-xerror',
                '-f', 'h264', '-i', 'pipe:0', '-vf', 'scale=32:20,format=rgb24',
                '-fps_mode', 'passthrough', '-f', 'rawvideo', 'pipe:1'],
                input=sps + pps + b''.join(pictures), capture_output=True, timeout=15)
        proc = await asyncio.to_thread(decode)
        info = proc.stderr.decode('utf-8', 'replace')
        self.assertEqual(proc.returncode, 0, info[-1200:])
        self.assertIn('yuv420p', info)
        self.assertIn('2160x1350', info)
        pixels = np.frombuffer(proc.stdout, np.uint8).reshape((-1, 20, 32, 3))
        self.assertEqual(len(pixels), count)
        self.assertGreater(pixels.max(), 150)
        self.assertGreater(np.ptp(pixels[:, 14, :, 2]), 40)
        print(f'NVENC loopback 2160x1350: {count} AUs / {len(pixels)} decoded, {len(pictures[0])} first AU bytes, '
              f'{(first-start)*1000:.0f} ms to first AU, {(count-1)/dt:.1f} fps after startup; JPEG switch OK')


class EnvelopeTests(unittest.TestCase):
    def test_d3d_pipeline_handles_both_native_and_smaller_profiles(self):
        self.assertEqual(host.avc_dimensions(2560, 1600, 2160), (2560, 1600))
        self.assertEqual(host.avc_dimensions(2560, 1600, 1440), (2560, 1600))
        self.assertEqual(host.avc_dimensions(2560, 1600, 1080), (1920, 1200))
        self.assertEqual(host.avc_dimensions(3840, 2160, 1440), (2560, 1440))
        self.assertEqual(host.avc_dimensions(2240, 1400, 1440), (2240, 1400))
        with patch.object(host, 'ffmpeg_path', return_value='ffmpeg'), \
             patch.object(subprocess, 'Popen') as popen, patch.object(host.threading.Thread, 'start'):
            enc = host.H264Encoder(2560, 1600, fps=90, output_idx=0)
            args = popen.call_args.args[0]
            self.assertEqual(enc.pipeline, 'D3D11-NVENC')
            self.assertIn('ddagrab=output_idx=0:framerate=90', ' '.join(args))
            for bad in ('hwdownload', 'rawvideo', 'pipe:0', 'scale='):
                self.assertNotIn(bad, ' '.join(args))
            self.assertEqual(popen.call_args.kwargs['stdin'], subprocess.DEVNULL)
            enc = host.H264Encoder(1920, 1200, fps=60, output_idx=1, resize=True)
            graph = popen.call_args.args[0]
            self.assertIn('output_idx=1', ' '.join(graph))
            self.assertIn('scale=1920:1200', ' '.join(graph))
            self.assertNotIn('pipe:0', graph)

    def test_reject_truncation(self):
        with self.assertRaises(EOFError):
            list(host.avc_packets(io.BytesIO(b'FLV\x01\x01\x00\x00\x00\x09\x00\x00\x00\x00\x09')))
        with self.assertRaises(ValueError):
            host._avc_units(b'\x00\x00\x00\x09\x65\x12', 4)
