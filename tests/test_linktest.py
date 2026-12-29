"""Loopback only, no live desktop/input, external host or saved pairing data."""
import asyncio
import os
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
from aiohttp.test_utils import TestClient,TestServer
from aiohttp import WSMsgType
import host,linktest

class MeterTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.s=host.HostServer(host.Settings('501922',discovery=False))
        for p in (patch.object(host.mouse,'Controller'),patch.object(host.keyboard,'Controller'),
                  patch.object(host,'wg_backend_available',return_value=False),
                  patch.object(host,'lan_status',return_value={'addresses':[],'conflicts':[]}),
                  patch.object(self.s,'screens',return_value=[{'index':0,'width':800,'height':480}]),
                  patch.object(host,'capture_gdi',return_value=b'\xff\xd8preview')):
            p.start(); self.addCleanup(p.stop)
        self.c=TestClient(TestServer(self.s.app,host='127.0.0.1'));await self.c.start_server()
        self.addAsyncCleanup(self.c.close)
        self.headers={'X-Lanloom-Host-Token':self.s.host_token}

    async def pair(self,version=1):
        ws=await self.c.ws_connect('/ws')
        await ws.send_json({'t':'pair','pin':'501922','netTest':version})
        self.assertEqual((await ws.receive_json(timeout=3))['t'],'paired');return ws

    async def action(self,op,value):
        res=await self.c.post('/host/action',headers=self.headers,json={'action':'net_'+op,'value':value})
        self.assertEqual(res.status,200);return (await res.json())['meter']

    async def test_compat_and_auth(self):
        old=await self.pair(0)
        self.assertFalse(self.s.linktest.view()['devices'])
        self.assertEqual((await self.c.get('/net/down')).status,403)
        self.assertEqual((await self.c.post('/host/action',json={'action':'net_start'})).status,403)
        ws=await self.c.ws_connect('/ws');await ws.send_json({'t':'net','op':'start'})
        self.assertEqual((await ws.receive_json(timeout=2))['code'],'PAIR')
        self.assertIsNone(self.s.linktest.owner);await ws.close();await old.close()

    async def test_cancel_resume_and_isolation(self):
        ws=await self.pair();other=await self.pair()
        target=self.s.linktest.view()['devices'][0]['id']
        state=await self.action('start',target);self.assertEqual(state['active'],target)
        init=await ws.receive_json(timeout=2);ticket=init['id']
        await other.send_json({'t':'net','op':'start'});self.assertEqual((await other.receive_json(timeout=2))['phase'],'busy')
        await ws.send_json({'t':'net','op':'ready','id':ticket});ready=await ws.receive_json(timeout=2)
        self.assertEqual(ready['port'],self.c.server.port)
        self.assertNotIn('token',self.s.linktest.view());self.assertEqual((await self.c.get('/net/down')).status,403)
        self.assertEqual((await self.action('cancel',ticket-1))['phase'],'udp')
        self.assertEqual((await self.action('cancel',ticket))['phase'],'cancelled')
        self.assertEqual((await ws.receive_json(timeout=3))['phase'],'cancelled')
        self.assertIsNone(self.s.linktest.udp)
        self.assertEqual((await self.c.get('/net/down',headers={'X-Lanloom-Test':ready['token']})).status,403)
        await ws.send_json({'t':'stream','on':True,'codec':'jpeg'})
        self.assertEqual(await ws.receive_bytes(timeout=3),b'\xff\xd8preview')
        await ws.close();await other.close()

    async def test_udp_unavailable_and_serialization(self):
        ws=await self.pair();await ws.send_json({'t':'net','op':'start'})
        data=await ws.receive_json(timeout=2);ticket=data['id']
        with patch.object(asyncio.get_running_loop(),'create_datagram_endpoint',side_effect=OSError('blocked')):
            await ws.send_json({'t':'net','op':'ready','id':ticket});msg=await ws.receive_json(timeout=3)
        self.assertEqual(msg['port'],0)
        await ws.send_json({'t':'net','op':'result','id':ticket,'result':{'received':0}})
        res=await ws.receive_json(timeout=3);self.assertIsNone(res['result']['loss']);self.assertEqual(res['phase'],'partial')
        self.assertEqual(self.s.linktest.view()['result'],res['result']);await ws.close()

    async def test_mobile_cancel_and_repeated_test(self):
        ws=await self.pair()
        await ws.send_json({'t':'net','op':'start'});setup=await ws.receive_json(timeout=3)
        await ws.send_json({'t':'net','op':'cancel','id':setup['id']})
        self.assertEqual((await ws.receive_json(timeout=3))['phase'],'cancelled')
        self.s.linktest.last=-100
        await ws.send_json({'t':'net','op':'start'});new=await ws.receive_json(timeout=3)
        await ws.send_json({'t':'net','op':'cancel','id':setup['id']})
        await ws.send_json({'t':'net','op':'ready','id':new['id']})
        ready=await ws.receive_json(timeout=3);self.assertEqual(ready['phase'],'udp')
        self.s.linktest.finish('timeout');self.assertEqual((await ws.receive_json(timeout=3))['phase'],'timeout')
        self.assertFalse(self.s.linktest.valid());self.assertIsNone(self.s.linktest.udp)
        await ws.close()

    async def test_measured_loss_and_busy_link(self):
        ws=await self.pair();await ws.send_json({'t':'net','op':'start'})
        start=await ws.receive_json(timeout=3);await ws.send_json({'t':'net','op':'ready','id':start['id']})
        ready=await ws.receive_json(timeout=3)
        result={'down':17.2,'rtt':86.5,'jitter':4,'received':39,'loaded':560}
        await ws.send_json({'t':'net','op':'result','id':ready['id'],'result':result})
        result=(await ws.receive_json(timeout=3))['result']
        self.assertEqual(result['loss'],2.5);self.assertEqual(result['loaded'],560)
        self.assertEqual(result,self.s.host_snapshot()['meter']['result']);await ws.close()

    async def test_rate_applied_to_same_private_session_only(self):
        from tests.test_tailguard import status,PHONE
        import tailguard
        @host.web.middleware
        async def simulate(request,handler):
            if request.path=='/ws':request[tailguard.EPOCH]=server.tail.epoch
            return await handler(request)
        server=host.HostServer(host.Settings('501922',discovery=False));server.app.middlewares.insert(0,simulate)
        with patch('tailguard.read_status',return_value=status()),patch.object(server,'screens',return_value=[]):
            await server.tail.refresh();await server.tail.configure(PHONE)
            async with TestClient(TestServer(server.app,host='127.0.0.1')) as c:
                ws=await c.ws_connect('/ws');await ws.send_json({'t':'pair','pin':'501922','netTest':1});await ws.receive_json(timeout=3)
                await ws.send_json({'t':'net','op':'start'});setup=await ws.receive_json(timeout=3)
                await ws.send_json({'t':'net','op':'ready','id':setup['id']});event=await ws.receive_json(timeout=3)
                with patch.object(linktest,'LIMIT',131072):
                    response=await c.get('/net/down',headers={'X-Lanloom-Test':event['token']})
                    self.assertEqual(len(await response.read()),131072)
                self.assertEqual((await ws.receive_json(timeout=3))['phase'],'down')
                await ws.send_json({'t':'net','op':'result','id':setup['id'],'result':{'down':4,'rtt':80,'loaded':560,'received':40}})
                result=(await ws.receive_json(timeout=4))['result'];self.assertEqual(result['target'],2.4)
                self.assertEqual(server.linktest.view()['result']['target'],2.4);await ws.close()

    async def test_reject_bad_high_step(self):
        ws=await self.pair();test=self.s.linktest;test.start(test.view()['devices'][0]['id']);test.trials=[1620,3240,6818]
        test.complete(dict(down=3.37,trials=[1618,3208,4200],received=40))
        self.assertEqual(test.result['tier'],24);self.assertEqual(test.result['udpRate'],23.53)
        self.assertEqual(len(test.result['trials']),3);await ws.close()

    async def test_disconnect(self):
        ws=await self.pair();await ws.send_json({'t':'net','op':'start'});msg=await ws.receive_json(timeout=3)
        await ws.send_json({'t':'net','op':'ready','id':msg['id']});await ws.receive_json(timeout=3)
        await ws.close()
        await self.c.get('/health')
        self.assertIsNone(self.s.linktest.owner);self.assertIsNone(self.s.linktest.udp)
        self.assertFalse(self.s.linktest.token)

    def test_echo_bounded(self):
        owner=MagicMock(phase='udp',peer='127.0.0.1',token='a'*32);owner.valid.return_value=True
        echo=linktest.Echo(owner);t=MagicMock();echo.connection_made(t)
        packet=b'a'*32+bytes(64);address=(owner.peer,12345)
        echo.datagram_received(packet,('127.0.0.2',12345));echo.datagram_received(b'b'*96,address)
        echo.datagram_received(packet,address);echo.datagram_received(packet,address)
        loaded=b'a'*32+bytes([40])+bytes(63)
        echo.datagram_received(loaded,address)
        t.sendto.assert_called_once_with(packet,address)
        owner.phase='down';echo.datagram_received(loaded,address);echo.datagram_received(loaded,address)
        self.assertEqual(t.sendto.call_count,2)

    @unittest.skipUnless(os.getenv('LANLOOM_TEST_NET_JAVA')=='1','Needs JDK and compiled Android classes')
    async def test_android_protocol(self):
        from android.build_apk import find_toolchain
        j,_,jar=find_toolchain();classes=max(Path('android').glob('.apk-1.0.41-*/classes.jar'),key=lambda p:p.stat().st_mtime)
        with tempfile.TemporaryDirectory(dir='.build') as tmp:
            cp=os.pathsep.join(map(str,[tmp,classes,'.build/android-test/json.jar',jar]))
            subprocess.run([j/'bin/javac.exe','-encoding','UTF-8','-cp',cp,'-d',tmp,'tests/LinkMeterHarness.java'],check=True)
            for scenario in ['pc','android','blocked']:
                self.s.linktest.last=-100
                started=asyncio.Event();old=self.s.linktest.add
                def registered(*args):
                    old(*args);started.set()
                def echo_factory(o):return echo_type(o)
                echo_type=linktest.Echo
                with patch.object(self.s.linktest,'add',side_effect=registered),patch.object(linktest,'Echo',side_effect=echo_factory):
                    if scenario=='blocked':
                        class NoReply(echo_type):
                            def datagram_received(self,packet,endpoint):pass
                        echo_type=NoReply
                    proc=await asyncio.create_subprocess_exec(str(j/'bin/java.exe'),'-cp',cp,'com.lanloom.flow.LinkMeterHarness',str(self.c.server.port),scenario,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                    try:
                        if scenario=='pc':
                            await asyncio.wait_for(started.wait(),6)
                            await self.action('start',self.s.linktest.view()['devices'][0]['id'])
                        out,err=await asyncio.wait_for(proc.communicate(),28)
                    finally:
                        if proc.returncode is None:proc.kill();await proc.wait()
                    print(scenario,out.decode(errors='replace'))
                    self.assertEqual(proc.returncode,0,err.decode(errors='replace')[:800]);r=self.s.linktest.view()['result']
                    self.assertGreater(r['down'],0);self.assertGreater(r['up'],0)
                    self.assertGreater(r['multi'],0)
                    if scenario=='blocked':
                        self.assertIsNone(r['loss']);self.assertIsNone(r['udpRate'])
                    else:
                        self.assertGreaterEqual(r['received'],35)
                        self.assertIsNotNone(r['loaded'])
                        self.assertGreater(r['udpRate'],0);self.assertLessEqual(r['udpRate'],100.01)
                        self.assertTrue(r['trials']);self.assertLessEqual(r['udpRate'],r['offered'])
                    self.assertIsNone(self.s.linktest.udp)
