import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import host
from meshhost import Mesh, MeshRecovery
from tailguard import TailGuard
from tests.test_tailguard import status, PHONE


class ResumeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'recovery.json'
        self.data = status()

    def create(self):
        g, m = TailGuard(), Mesh()
        m.status = AsyncMock(side_effect=lambda: self.data)
        m.bind = AsyncMock()
        m.unbind = AsyncMock()
        async def start(guard, **kw):
            guard.mesh = m
            m.proc = object()
            await guard.refresh()
        async def stop(guard, *args):
            await guard.revoke()
            guard.mesh = None
            m.proc = None
        m.enable = AsyncMock(side_effect=start)
        m.stop = AsyncMock(side_effect=stop)
        r = MeshRecovery(m,g)
        r.path = self.path
        r.load()
        return r

    async def approved(self):
        r = self.create()
        r.store(True)
        await r.tick()
        self.assertIsNone(r.guard.grant)
        await r.action('tail_allow', PHONE)
        self.assertTrue(r.device)
        self.assertNotIn(PHONE, self.path.read_text())
        await r.cleanup(None)
        return self.create()

    async def test_boot_then_network_recovers(self):
        r = await self.approved()
        self.data['BackendState'] = 'NeedsLogin'
        await r.tick()
        self.assertIsNone(r.guard.grant)
        self.data['BackendState'] = 'Running'
        await r.tick()
        r.engine.bind.assert_awaited_once_with(PHONE, 'phone1', 8765)
        await r.tick()
        self.assertEqual(r.engine.bind.await_count, 1)
        self.data['Peer']['one']['Expired'] = True
        await r.tick()
        self.assertIsNone(r.guard.grant)
        self.data['Peer']['one']['Expired'] = False
        self.data['Peer']['one']['TailscaleIPs'] = ['100.70.0.22']
        await r.tick()
        self.assertEqual(r.guard.grant[1], '100.70.0.22')

    async def test_reused_address_same_name_other_owner_or_tag_never_trusted(self):
        r = await self.approved()
        for field, value in [('ID','someone-else'), ('Tags',['service']),('UserID',9),('Expired',True)]:
            self.data = status()
            self.data['Peer']['one'][field] = value
            await r.tick()
            self.assertIsNone(r.guard.grant)
        self.data = status()
        self.data['Self']['ID'] = 'otherpc'
        await r.tick()
        self.data = status()
        self.data['Self']['UserID'] = self.data['Peer']['one']['UserID'] = 10
        await r.tick()
        r.engine.bind.assert_not_awaited()

    async def test_race_during_approval(self):
        r = await self.approved()
        other = status()
        other['Peer']['one']['ID'] = 'new'
        r.engine.status.side_effect = [status(), other]
        with self.assertRaises(ValueError):await r.tick()
        r.engine.bind.assert_not_awaited()

    async def test_revoke_stop_logout_and_no_restore(self):
        for action in ('tail_allow','mesh_stop','mesh_logout','mesh_auto'):
            r = await self.approved()
            await r.tick()
            await r.action(action, False if action=='mesh_auto' else '')
            fresh = self.create()
            await fresh.tick()
            self.assertIsNone(fresh.guard.grant)
            self.assertFalse(fresh.device)
            self.assertEqual(fresh.auto,action=='tail_allow')
            if not fresh.auto:fresh.engine.enable.assert_not_called()

    async def test_fails_closed_on_invalid_local_data(self):
        for raw in ('{', 'null', '{"auto":true,"version":1,"device":"bad"}', '{"auto":"yes","version":1}'):
            self.path.write_text(raw)
            r = self.create()
            await r.tick()
            r.engine.enable.assert_not_called()

    async def test_live_monitor_is_cancelled_and_engine_can_restart(self):
        r = self.create()
        await r.action('mesh_auto',True)
        await asyncio.sleep(0)
        self.assertTrue(r.engine.proc)
        r.engine.proc = None
        await r.tick()
        self.assertEqual(r.engine.enable.await_count, 2)
        await r.cleanup(None)
        self.assertIsNone(r.worker)
        self.assertFalse(r.engine.proc)

    async def test_external_is_not_remembered(self):
        r = self.create()
        with patch('tailguard.read_status',return_value=self.data):
            await r.action('tail_refresh')
            await r.action('tail_allow',PHONE)
            with self.assertRaises(ValueError):await r.action('mesh_auto',True)
            await r.cleanup(None)
        self.assertFalse(self.path.exists())

    def test_login_launch_and_disabled_entry(self):
        with patch.object(host,'autostart_command',return_value='"D:\\Apps\\Lanloom Flow.exe"'):
            self.assertEqual(host.login_command(),'"D:\\Apps\\Lanloom Flow.exe" --login')
            with patch('winreg.OpenKey'),patch('winreg.CloseKey'),patch('winreg.QueryValueEx',return_value=(host.login_command(),1)),patch.object(host,'startup_disabled',return_value=True):
                self.assertFalse(host.autostart_is_enabled())
            with patch('winreg.OpenKey'),patch('winreg.CloseKey'),patch('winreg.QueryValueEx',return_value=('"D:\\old\\Lanloom Flow.exe"',1)):
                self.assertFalse(host.autostart_is_enabled())
