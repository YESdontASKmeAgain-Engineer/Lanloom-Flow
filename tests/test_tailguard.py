import unittest
from unittest.mock import patch, MagicMock, AsyncMock
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import host
import tailguard

PC='100.70.0.1'
PHONE='100.90.12.2'

def status():
    return {'BackendState':'Running', 'Self':{'TailscaleIPs':[PC], 'UserID':8, 'ID':'pc1'},
            'Peer':{'one':{'UserID':8,'ID':'phone1','TailscaleIPs':[PHONE],'HostName':'Test','Active':True,'CurAddr':'direct'},
                    'two':{'UserID':9,'ID':'guest','TailscaleIPs':['100.90.12.3']}}}

class Req(dict):
    def __init__(self, ip=PHONE, dest=PC, path='/ws'):
        super().__init__()
        self.remote=ip
        self.path=path
        self.transport=MagicMock()
        self.transport.get_extra_info.return_value=(dest,8765)

class GuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.g=tailguard.TailGuard()
        self.data=status()
        p=patch('tailguard.read_status', return_value=self.data)
        self.read=p.start()
        self.addCleanup(p.stop)
        self.addAsyncCleanup(self.g.revoke)

    async def test_peer_restricted(self):
        self.assertFalse(host.HostServer.is_lan(PHONE))
        with self.assertRaises(web.HTTPForbidden):await self.g.check(Req())
        self.read.assert_not_called()
        await self.g.refresh()
        self.assertEqual(list(self.g.peers), [PHONE])
        for bad in ['100.90.12.3','100.63.0.0','100.128.0.1','8.8.8.8',None]:
            with self.assertRaises(ValueError):await self.g.configure(bad)
        await self.g.configure(PHONE)
        for req in [Req(dest='192.168.0.1'),Req('100.90.12.3'),Req('8.8.8.8'),Req(path='/host/action'),Req(path='/desktop/abc'),Req(path='/')]:
            with self.assertRaises(web.HTTPForbidden):await self.g.check(req)
        for path in ['/ws','/ui/v1/manifest','/ui/v1/style','/ui/v1/tools','/ui/v1/labels','/install/app.apk','/file','/android-latest']:
            req=Req(path=path);await self.g.check(req);self.assertTrue(self.g.valid(req))
        self.assertEqual(self.g.view(8765)['route'],'direct')
        await self.g.configure('');self.assertFalse(self.g.valid(req))

    async def test_reassignment_or_disconnect_revokes(self):
        await self.g.refresh();await self.g.configure(PHONE)
        ws=MagicMock();ws.close=AsyncMock();self.g.active.add(ws)
        self.data['Peer']['one']['ID']='reassigned'
        with self.assertRaises(web.HTTPForbidden):await self.g.check(Req())
        ws.close.assert_awaited_once(); self.assertIsNone(self.g.grant)
        await self.g.configure(PHONE)
        self.read.side_effect=FileNotFoundError();await self.g.refresh()
        self.assertIsNone(self.g.grant);self.assertEqual(self.g.state,'missing')

    async def test_pair_and_revoke_with_simulated_socket(self):
        server=host.HostServer(host.Settings('301984',discovery=False));server.tail=self.g
        await self.g.refresh();await self.g.configure(PHONE)
        @web.middleware
        async def simulate(request,handler):
            if request.path=='/ws' and request.headers.get('Simulated'):
                probe=Req();await self.g.check(probe);request[tailguard.EPOCH]=probe[tailguard.EPOCH]
            return await handler(request)
        server.app.middlewares.insert(0,simulate)
        with patch.object(host.mouse,'Controller'),patch.object(host.keyboard,'Controller'),patch.object(host,'wg_backend_available',return_value=False),patch.object(server,'screens',return_value=[]):
            async with TestClient(TestServer(server.app,host='127.0.0.1')) as client:
                self.assertEqual((await client.post('/host/action',json={'action':'tail_allow','value':PHONE})).status,403)
                lan=await client.ws_connect('/ws');await lan.send_json({'t':'pair','pin':'301984'});await lan.receive_json(timeout=3)
                ws=await client.ws_connect('/ws',headers={'Simulated':'test'})
                await ws.send_json({'t':'pair','pin':'123123'});self.assertEqual((await ws.receive_json(timeout=3))['code'],'PIN')
                await ws.send_json({'t':'pair','pin':'301984'});self.assertEqual((await ws.receive_json(timeout=3))['t'],'paired')
                await ws.send_json({'t':'settings','fps':120,'resolution':2160});self.assertEqual((await ws.receive_json(timeout=3))['fps'],60)
                await ws.send_json({'t':'rtt','n':123});self.assertEqual(await ws.receive_json(timeout=3),{'t':'rtt','n':123,'route':'direct'})
                import asyncio
                task=asyncio.create_task(self.g.configure(''));await ws.receive(timeout=4);await task
                self.assertTrue(ws.closed);self.assertFalse(lan.closed);await lan.close()

    async def test_direct_middleware_with_simulated_transport(self):
        from aiohttp.test_utils import make_mocked_request
        server=host.HostServer(host.Settings('301984', discovery=False))
        await server.tail.refresh();await server.tail.configure(PHONE)
        self.addAsyncCleanup(server.tail.revoke)
        middleware=server.app.middlewares[0]
        for src,dst,ok in [(PHONE,PC,True),('100.90.12.3',PC,False),(PHONE,'192.168.1.10',False),('8.8.8.8',PC,False),('192.168.1.5',PC,False),('192.168.1.5','192.168.1.10',True)]:
            transport=MagicMock()
            transport.get_extra_info.side_effect=lambda key,*args: {'sockname':(dst,8765),'peername':(src,33112)}.get(key)
            req=make_mocked_request('GET','/android-latest',transport=transport).clone(remote=src)
            if ok:
                self.assertEqual((await middleware(req,server.android_latest)).status,200)
            else:
                with self.assertRaises(web.HTTPForbidden):await middleware(req,server.android_latest)

    def test_bitrate(self):
        with patch.object(host,'ffmpeg_path',return_value='ffmpeg'),patch('host.subprocess.Popen') as popen:
            for bitrate,peak in [(55000000,'90000000'),(15000000,'18000000')]:
                host.H264Encoder(1920,1080,bitrate=bitrate,output_idx=0)
                args=popen.call_args.args[0];self.assertEqual(args[args.index('-maxrate')+1],peak)
            for rate in (5,15,55,80):
                host.H264Encoder(1920,1200,bitrate=rate*1000000,output_idx=0,hevc=True,remote=True)
                args=popen.call_args.args[0];self.assertEqual(args[args.index('-b:v')+1],str(rate*1000000))
                self.assertEqual(args[args.index('-maxrate')+1],str(rate*1200000))
                self.assertIn('p4',args)
