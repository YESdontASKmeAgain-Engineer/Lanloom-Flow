"""Discovery and pairing checks using synthetic adapters and an isolated loopback app."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock

from aiohttp.test_utils import TestClient, TestServer
import host


class BeaconTests(unittest.TestCase):
    def test_migration_does_not_rotate_code(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(host, 'identity_path', return_value=Path(tmp) / 'settings.json'):
            host.identity_path().write_text(json.dumps({'pin': '001928', 'autostart': True}), encoding='utf-8')
            s = host.read_settings()
            self.assertEqual(s.pin, '001928')
            self.assertTrue(s.autostart and s.discovery)
            self.assertFalse(s.share_mac)
            self.assertEqual(len(s.device_id), 24)
            self.assertEqual(host.read_settings().device_id, s.device_id)
            s.share_mac = True
            host.save_settings(s)
            self.assertEqual(host.read_settings(), s)

    def test_only_advertises_local_application_and_optional_adapter_mac(self):
        settings = host.Settings('001928')
        adapter = dict(kind='physical', wireless=True, ip='192.168.3.29', prefix=24, mac='02:00:00:00:AB:19')
        others = [dict(adapter, kind='virtual'), dict(adapter, ip='203.0.113.20'), dict(adapter, prefix=32)]
        def packets():
            return list(host.announcements(settings, '我的电脑', 9876, others + [adapter, adapter]))
        self.assertEqual(len(packets()), 1)
        src, dest, raw = packets()[0]
        self.assertEqual((src, dest), ('192.168.3.29', ('192.168.3.255', 48765)))
        self.assertEqual(json.loads(raw), {'service': 'lanloom-flow/1', 'id': settings.device_id,
                                           'name': '我的电脑', 'port': 9876})
        settings.share_mac = True
        self.assertEqual(json.loads(packets()[0][2])['mac'], adapter['mac'])
        settings.discovery = False
        self.assertFalse(packets())
        with patch.object(host.socket, 'socket') as sock:
            host.announce_once(settings, 'PC', 8765)
            sock.assert_not_called()

    def test_announcement_uses_outbound_socket_only(self):
        adapter = dict(kind='tether', ethernet=True, ip='172.22.9.2', prefix=28)
        with patch.object(host, '_windows_lan_adapters', return_value=[adapter]), patch.object(host.socket, 'socket') as factory:
            host.announce_once(host.Settings('001928'), 'PC', 8765)
            sock = factory.return_value.__enter__.return_value
            sock.bind.assert_called_once_with(('172.22.9.2', 0))
            self.assertEqual(sock.sendto.call_args.args[1], ('172.22.9.15', 48765))
            self.assertNotIn('pin', json.loads(sock.sendto.call_args.args[0]))
            sock.recvfrom.assert_not_called()


class HostControls(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.api = host.HostServer(host.Settings('001928'))
        for obj in [patch.object(host, 'save_settings'), patch.object(host, 'lan_status', return_value={'addresses': [], 'conflicts': []}),
                    patch.object(host.mouse, 'Controller'), patch.object(host.keyboard, 'Controller'),
                    patch.object(self.api, 'screens', return_value=[]), patch.object(host, 'wg_backend_available', return_value=False)]:
            obj.start()
            self.addCleanup(obj.stop)
        self.client = TestClient(TestServer(self.api.app, host='127.0.0.1'))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def action(self, action, value):
        return await self.client.post('/host/action', headers={'X-Lanloom-Host-Token': self.api.host_token},
                                      json={'action': action, 'value': value})

    async def test_custom_code_validation_session_end_and_identity(self):
        denied = await self.client.post('/host/action', json={'action': 'set_pin', 'value': '035946'})
        self.assertEqual(denied.status, 403)
        for invalid in (None, True, 123456, '111', '1234567', 'a12345', '１２３４５６'):
            self.assertEqual((await self.action('set_pin', invalid)).status, 400)
        async with self.client.ws_connect('/ws') as ws:
            await ws.send_json({'t':'pair','pin':self.api.settings.pin})
            paired = await ws.receive_json(timeout=4)
            self.assertEqual(paired['device_id'], self.api.settings.device_id)
            self.assertEqual(paired['device_name'], self.api.device_name)
            self.assertNotIn('pin', paired)
            unchanged = await self.action('set_pin', self.api.settings.pin)
            self.assertEqual((await unchanged.json())['clients'], 1)
            updated = await self.action('set_pin', '035946')
            snapshot = await updated.json()
            self.assertEqual(snapshot['pin'], '035946')
            self.assertEqual(snapshot['clients'], 0)
            self.assertIn((await ws.receive(timeout=4)).type.name, ('CLOSED', 'CLOSING', 'CLOSE'))
        async with self.client.ws_connect('/ws') as ws:
            await ws.send_json({'t':'pair','pin':'035946'})
            self.assertEqual((await ws.receive_json(timeout=3))['t'], 'paired')

    async def test_discovery_options_and_atomic_save_failure(self):
        self.assertTrue((await (await self.action('set_share_mac', True)).json())['share_mac'])
        disabled = await (await self.action('set_discovery', False)).json()
        self.assertFalse(disabled['share_mac'] or disabled['discovery'])
        self.assertEqual((await self.action('set_share_mac', True)).status, 400)
        with patch.object(host, 'save_settings', side_effect=OSError('test disk full')), \
             patch.object(self.api, 'disconnect_clients', new_callable=AsyncMock) as disconnect:
            with self.assertRaises(OSError):
                await self.api.perform_host_action('set_pin', {'value':'876123'})
            disconnect.assert_not_called()
            self.assertEqual(self.api.settings.pin, '001928')

    async def test_app_icon(self):
        response = await self.client.get('/lanloom.ico')
        self.assertEqual(response.status, 200)
        self.assertTrue((await response.read()).startswith(b'\x00\x00\x01\x00'))
