"""Host security, pairing, file, and stream smoke tests."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.parse import quote

from aiohttp import ClientSession
from aiohttp.test_utils import TestServer
from host import HostServer, Settings, VERSION
from android.build_apk import VERSION_NAME as APK_VERSION, VERSION_CODE
ANDROID_VERSION_CODE=int(VERSION_CODE)


class HostHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import host
        self.settings = Settings('481206', sleep_guard=False)
        self.app_server = HostServer(self.settings)
        self.previous_home = Path.home
        self.tmp = tempfile.TemporaryDirectory(prefix='lanloom-test-')
        home = Path(self.tmp.name)
        Path.home = lambda: home
        self.previous_html = host.HTML_PATH
        self.webfile = home / 'index.html'
        self.webfile.write_text('<!doctype html><title>Lanloom test</title>', encoding='utf-8')
        host.HTML_PATH = self.webfile
        self.app = self.app_server.app
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.session = ClientSession()

    async def asyncTearDown(self):
        import host
        await self.session.close()
        await self.server.close()
        Path.home = self.previous_home
        host.HTML_PATH = self.previous_html
        self.tmp.cleanup()

    async def test_page_and_health_are_available(self):
        response = await self.session.get(self.server.make_url('/'))
        self.assertEqual(response.status, 200)
        self.assertIn('Lanloom test', await response.text())
        data = await (await self.session.get(self.server.make_url('/health'))).json()
        self.assertEqual(data['name'], 'Lanloom Flow')
        self.assertEqual(data['version'], VERSION)
        self.assertIn('/ws', str(self.server.make_url('/ws')))

    async def test_pairing_then_frame_and_resolution_cap(self):
        ws_url = self.server.make_url('/ws')
        async with self.session.ws_connect(str(ws_url.with_scheme('ws'))) as ws:
            await ws.send_json({'t': 'pair', 'pin': '000000'})
            self.assertEqual((await ws.receive_json())['code'], 'PIN')
            await ws.send_json({'t': 'next'})
            self.assertEqual((await ws.receive_json())['code'], 'PAIR')
            await ws.send_json({'t': 'pair', 'pin': '481206'})
            self.assertEqual((await ws.receive_json())['t'], 'paired')
            await ws.send_json({'t': 'settings', 'resolution': 1440, 'fps': 90, 'quality': 72})
            self.assertEqual((await ws.receive_json())['resolution'], 1440)
            await ws.send_json({'t': 'next'})
            frame = await ws.receive()
            self.assertEqual(frame.type.name, 'BINARY')
            self.assertTrue(frame.data.startswith(b'\xff\xd8'))
            await ws.close()

    async def test_cross_origin_websocket_denied(self):
        remote = self.server.make_url('/').host
        request = type('Request', (), {'remote': remote, 'headers': {'Origin': 'http://other.example'}, 'host': '127.0.0.1:8765'})()
        with self.assertRaises(Exception):
            await self.app_server.ws(request)

    async def test_upload_requires_matching_six_digit_pair_code(self):
        data = b'lanloom-local-upload-test'
        bad = await self.session.post(self.server.make_url('/file'), data=data,
            headers={'X-Lanloom-Pin': '000000', 'X-Filename': quote('secure test.txt')})
        self.assertEqual(bad.status, 401)
        good = await self.session.post(self.server.make_url('/file'), data=data,
            headers={'X-Lanloom-Pin': self.settings.pin, 'X-Filename': quote('secure test.txt')})
        self.assertEqual(good.status, 200)
        result = await good.json()
        dest = Path(result['folder']) / result['name']
        self.assertEqual(dest.read_bytes(), data)
        dest.unlink()

    async def test_pointer_scroll_forwards_both_axes(self):
        import host
        calls = []

        class RecordingMouse:
            position = (0, 0)
            def scroll(self, dx, dy):
                calls.append((dx, dy))

        with patch.object(host.mouse, 'Controller', return_value=RecordingMouse()):
            async with self.session.ws_connect(self.server.make_url('/ws')) as ws:
                await ws.send_json({'t': 'pair', 'pin': '481206'})
                self.assertEqual((await ws.receive_json())['t'], 'paired')
                await ws.send_json({'t': 'mouse', 'x': .5, 'y': .5, 'kind': 'scroll', 'dx': 2, 'dy': -1})
                await ws.send_json({'t': 'settings', 'resolution': 1080, 'fps': 60, 'quality': 72})
                self.assertEqual((await ws.receive_json())['t'], 'settings')
        self.assertEqual(calls, [(2, -1)])

    async def test_desktop_page_and_host_state_require_local_token(self):
        url = str(self.server.make_url('/desktop/' + self.app_server.host_token + '/'))
        self.assertEqual((await self.session.get(self.server.make_url('/desktop/wrong'))).status, 404)
        page = await self.session.get(url)
        self.assertEqual(page.status, 200)
        self.assertIn('Lanloom test', await page.text())
        self.assertEqual((await self.session.get(self.server.make_url('/host/state'))).status, 403)
        headers = {'X-Lanloom-Host-Token': self.app_server.host_token}
        state = await self.session.get(self.server.make_url('/host/state'), headers=headers)
        self.assertEqual(state.status, 200)
        payload = await state.json()
        self.assertEqual(payload['pin'], self.settings.pin)
        self.assertFalse(payload['desktop_page_ready'])
        ready = await self.session.post(self.server.make_url('/host/ready'), headers=headers)
        self.assertEqual(ready.status, 200)
        health = await (await self.session.get(self.server.make_url('/health'))).json()
        self.assertTrue(health['desktop_page_ready'])

    async def test_host_settings_actions_are_validated_and_rotating_pin_disconnects_client(self):
        import host
        server = self.app_server
        headers = {'X-Lanloom-Host-Token': server.host_token}
        bad = await self.session.post(self.server.make_url('/host/action'), headers=headers,
                                      json={'action': 'set_sleep_guard', 'value': 'yes'})
        self.assertEqual(bad.status, 400)
        unknown = await self.session.post(self.server.make_url('/host/action'), headers=headers,
                                          json={'action': 'unknown_action'})
        self.assertEqual(unknown.status, 400)
        with patch.object(host, 'save_settings') as save, patch.object(host, 'set_autostart_enabled') as autostart:
            changed = await self.session.post(self.server.make_url('/host/action'), headers=headers,
                                              json={'action': 'set_sleep_guard', 'value': True})
            self.assertEqual(changed.status, 200)
            self.assertTrue((await changed.json())['sleep_guard'])
            self.assertTrue(save.called)
            changed = await self.session.post(self.server.make_url('/host/action'), headers=headers,
                                              json={'action': 'set_autostart', 'value': True})
            self.assertTrue((await changed.json())['autostart'])
            autostart.assert_called_once_with(True)
            old_pin = self.settings.pin
            async with self.session.ws_connect(self.server.make_url('/ws')) as ws:
                await ws.send_json({'t': 'pair', 'pin': old_pin})
                self.assertEqual((await ws.receive_json())['t'], 'paired')
                self.assertEqual(len(server.clients), 1)
                changed = await self.session.post(self.server.make_url('/host/action'), headers=headers,
                                                  json={'action': 'rotate_pin'})
                snapshot = await changed.json()
                self.assertEqual(changed.status, 200)
                self.assertNotEqual(snapshot['pin'], old_pin)
                self.assertEqual(snapshot['pin'], self.settings.pin)
                self.assertEqual(snapshot['clients'], 0)
                closing = await ws.receive()
                self.assertIn(closing.type.name, ('CLOSE', 'CLOSING', 'CLOSED'))
            scheduled = []
            class LoopStub:
                def call_later(self, delay, callback):
                    scheduled.append((delay, callback))
            previous_loop, previous_quit = server.loop, server.on_quit
            try:
                server.loop = LoopStub()
                server.on_quit = lambda: scheduled.append('closed')
                changed = await self.session.post(self.server.make_url('/host/action'), headers=headers,
                                                  json={'action': 'quit'})
                self.assertEqual(changed.status, 200)
                delay, callback = scheduled[0]
                self.assertEqual(delay, 0.2)
                callback()
            finally:
                server.loop, server.on_quit = previous_loop, previous_quit
            self.assertEqual(scheduled[-1], 'closed')

    async def test_windows_autostart_quotes_frozen_executable_and_source_entry(self):
        import host
        self.assertEqual(host.autostart_command(executable=r'C:\Apps\Lanloom Flow.exe', frozen=True),
                         '"C:\\Apps\\Lanloom Flow.exe"')
        source = host.autostart_command(executable=r'C:\Python\pythonw.exe', script=r'C:\Apps\host.py', frozen=False)
        self.assertIn('pythonw.exe"', source)
        self.assertTrue(source.endswith('host.py"'))

    async def test_unsigned_update_is_never_executed_or_accepted(self):
        response = await self.session.get(self.server.make_url('/update-manifest'))
        data = await response.json()
        self.assertFalse(data['update_available'])
        response = await self.session.post(self.server.make_url('/update-approve'), data=b'')
        self.assertEqual(response.status, 409)
        self.assertEqual((await response.json())['state'], 'not_configured')

    async def test_install_page_and_bundled_apk_are_served_on_the_lan(self):
        import host
        apk_file = host.apk_path()
        self.assertIsNotNone(apk_file, 'Android controller APK must be available to the host')
        page = await self.session.get(self.server.make_url('/install'))
        self.assertEqual(page.status, 200)
        html = await page.text()
        self.assertIn('/install/app.apk', html)
        self.assertIn('Lanloom Flow', html)
        self.assertIn('data-i="download"', html)
        download = await self.session.get(self.server.make_url('/install/app.apk'))
        self.assertEqual(download.status, 200)
        self.assertEqual(download.headers['Content-Type'], 'application/vnd.android.package-archive')
        self.assertIn('attachment', download.headers['Content-Disposition'])
        self.assertIn('Lanloom-Flow-Android.apk', download.headers['Content-Disposition'])
        body = await download.read()
        self.assertEqual(body[:4], b'PK\x03\x04')
        self.assertEqual(len(body), apk_file.stat().st_size)

    async def test_install_page_handles_a_missing_apk_gracefully(self):
        with patch('host.apk_path', return_value=None):
            page = await self.session.get(self.server.make_url('/install'))
            html = await page.text()
            self.assertIn('data-i="missing"', html)
            self.assertNotIn('/install/app.apk', html)
            download = await self.session.get(self.server.make_url('/install/app.apk'))
            self.assertEqual(download.status, 404)

    async def test_host_snapshot_exposes_install_url_and_qr_code(self):
        with patch('host.lan_status', return_value={'addresses': ['192.168.1.8', '10.0.0.5'], 'conflicts': []}):
            snapshot = HostServer(Settings('481206', sleep_guard=False)).host_snapshot()
        self.assertEqual(snapshot['install_url'], f'http://192.168.1.8:8765/install?v={APK_VERSION}')
        self.assertTrue(snapshot['install_qr'].startswith('<svg'), 'QR code is rendered as inline SVG')
        self.assertIn('viewBox="0 0 ', snapshot['install_qr'])
        self.assertTrue(snapshot['install_qr'].endswith('</svg>'))
        self.assertTrue(snapshot['apk_available'])
        self.assertEqual(snapshot['apk_version'], APK_VERSION)

    async def test_host_snapshot_without_lan_has_no_install_qr(self):
        with patch('host.lan_status', return_value={'addresses': [], 'conflicts': []}):
            snapshot = HostServer(Settings('481206', sleep_guard=False)).host_snapshot()
        self.assertEqual(snapshot['install_url'], '')
        self.assertEqual(snapshot['install_qr'], '')

    async def test_android_latest_manifest_is_served(self):
        response = await self.session.get(self.server.make_url('/android-latest'))
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertEqual(data['version_name'], APK_VERSION)
        self.assertEqual(data['version_code'], ANDROID_VERSION_CODE)
        self.assertEqual(data['apk_path'], '/install/app.apk')
        self.assertGreaterEqual(data['size'], 20_000)

    async def test_non_lan_address_is_not_accepted(self):
        self.assertTrue(HostServer.is_lan('127.0.0.1'))
        self.assertTrue(HostServer.is_lan('192.168.1.9'))
        self.assertFalse(HostServer.is_lan('8.8.8.8'))
        self.assertFalse(HostServer.is_lan('not-an-ip'))


class LanAddressTests(unittest.TestCase):
    """The recommended host address must be the reachable LAN card, not a virtual switch."""

    def test_physical_wifi_is_recommended_over_hyperv_and_tether(self):
        import host
        adapters = [
            {'name': 'vEthernet (Default Switch)', 'ip': '172.18.160.1', 'prefix': 20,
             'kind': 'virtual', 'wireless': False, 'ethernet': True},
            {'name': '以太网 4', 'ip': '192.168.0.2', 'prefix': 24,
             'kind': 'tether', 'wireless': False, 'ethernet': True},
            {'name': 'WLAN', 'ip': '192.168.0.3', 'prefix': 24,
             'kind': 'physical', 'wireless': True, 'ethernet': False},
        ]
        result = host.rank_lan_adapters(adapters, default_ip='192.168.0.2')
        self.assertEqual(result['addresses'], ['192.168.0.3', '192.168.0.2', '172.18.160.1'])
        self.assertEqual(result['conflicts'], [{
            'kind': 'tether', 'adapter': '以太网 4', 'address': '192.168.0.2', 'subnet': '192.168.0.0/24',
        }])

    def test_disjoint_virtual_switch_is_not_a_conflict(self):
        import host
        adapters = [
            {'name': 'vEthernet (Default Switch)', 'ip': '172.18.160.1', 'prefix': 20,
             'kind': 'virtual', 'wireless': False, 'ethernet': True},
            {'name': 'WLAN', 'ip': '192.168.0.3', 'prefix': 24,
             'kind': 'physical', 'wireless': True, 'ethernet': False},
        ]
        result = host.rank_lan_adapters(adapters, default_ip='192.168.0.3')
        self.assertEqual(result['addresses'][0], '192.168.0.3')
        self.assertEqual(result['conflicts'], [])

    def test_no_adapters_yields_empty_status(self):
        import host
        self.assertEqual(host.rank_lan_adapters([], default_ip=''), {'addresses': [], 'conflicts': []})

    def test_snapshot_uses_lan_status_and_exposes_conflicts(self):
        conflict = {'kind': 'tether', 'adapter': '以太网 4', 'address': '192.168.0.2', 'subnet': '192.168.0.0/24'}
        with patch('host.lan_status', return_value={'addresses': ['192.168.1.8'], 'conflicts': [conflict]}):
            snapshot = HostServer(Settings('481206', sleep_guard=False)).host_snapshot()
        self.assertEqual(snapshot['address'], 'http://192.168.1.8:8765')
        self.assertEqual(snapshot['address_conflicts'], [conflict])


class InstallQrDecodeTests(unittest.TestCase):
    """Optional independent decode check (needs the zxing-cpp wheel; skipped otherwise)."""

    def test_qr_svg_actually_decodes_to_the_install_url(self):
        import importlib.util
        if importlib.util.find_spec('zxingcpp') is None:
            self.skipTest('zxing-cpp is not installed')
        import re
        import zxingcpp
        from PIL import Image, ImageDraw
        import host
        url = 'http://192.168.0.3:8765/install?v=1.0.2'
        svg = host.qr_svg(url)
        dim = int(re.search(r'viewBox="0 0 (\d+) (\d+)"', svg).group(1))
        path = re.search(r'<path fill="#0b0e14" d="([^"]+)"', svg).group(1)
        scale = 4
        image = Image.new('L', (dim * scale + 120, dim * scale + 120), 255)
        draw = ImageDraw.Draw(image)
        for match in re.finditer(r'M(\d+),(\d+)h(\d+)v(\d+)h-\d+z', path):
            x, y, w, h = map(int, match.groups())
            draw.rectangle([60 + x * scale, 60 + y * scale, 60 + (x + w) * scale - 1,
                            60 + (y + h) * scale - 1], fill=0)
        result = zxingcpp.read_barcode(image)
        self.assertIsNotNone(result, 'QR image must be decodable')
        self.assertEqual(result.text, url)


if __name__ == '__main__':
    unittest.main(verbosity=2)
