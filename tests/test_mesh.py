import asyncio,unittest,secrets,socket
from unittest.mock import patch,AsyncMock
from aiohttp.test_utils import TestClient,TestServer
from aiohttp import WSServerHandshakeError
import host,meshhost,udpvideo,wanvideo
from tests.test_tailguard import status,PHONE

class MeshTests(unittest.IsolatedAsyncioTestCase):
    async def test_embedded_channel(self):
        srv=host.HostServer(host.Settings('501922',discovery=False))
        g=srv.tail;m=srv.mesh;g.mesh=m
        async def rpc(op,**kw):
            if op=='status':return status()
            if op=='bind':self.assertEqual(kw['ID'],'phone1')
            return {'ok':True}
        with patch.object(m,'call',side_effect=rpc),patch('tailguard.read_status',side_effect=AssertionError('external call')),patch.object(host.mouse,'Controller'),patch.object(host.keyboard,'Controller'),patch.object(srv,'screens',return_value=[]),patch.object(host,'wg_backend_available',return_value=False):
            await g.refresh();await g.configure(PHONE)
            self.assertTrue(m.key);headers={'X-Lanloom-Node':PHONE,'X-Lanloom-Mesh':m.key}
            async with TestClient(TestServer(srv.app,host='127.0.0.1')) as client:
                self.assertEqual((await client.get('/host/state',headers=dict(headers,**{'X-Lanloom-Host-Token':srv.host_token}))).status,403)
                with self.assertRaises(WSServerHandshakeError):await client.ws_connect('/ws',headers={'X-Lanloom-Node':PHONE,'X-Lanloom-Mesh':'invalid'})
                ws=await client.ws_connect('/ws',headers=headers)
                await ws.send_json({'t':'pair','pin':'111111'});self.assertEqual((await ws.receive_json(timeout=3))['code'],'PIN')
                await ws.send_json({'t':'pair','pin':'501922','videoPath':1,'netTest':1});self.assertTrue((await ws.receive_json(timeout=3))['wanRate'])
                await ws.send_json({'t':'rtt','n':77});self.assertEqual((await ws.receive_json(timeout=3))['route'],'direct')
                self.assertEqual(srv.linktest.view()['devices'][0]['ip'],PHONE)
                await ws.close();await g.revoke()
                self.assertEqual((await client.get('/android-latest',headers=headers)).status,403)
                self.assertFalse(m.key)

    async def test_embedded_video(self):
        bridge=meshhost.Mesh();q=asyncio.Queue();flow=wanvideo.Window();path=udpvideo.VideoPath(PHONE,lambda:True,flow);path.bridge=bridge
        s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.setblocking(False);s.bind(('127.0.0.1',0));self.addCleanup(s.close);self.addCleanup(path.close)
        loop=asyncio.get_running_loop()
        with patch.object(bridge,'map',new=AsyncMock(return_value=s.getsockname()[1])):
            connect=asyncio.create_task(path.open('127.0.0.1',q));offer=await asyncio.wait_for(q.get(),2)
            self.assertTrue(30000<=offer['port']<=60999)
            hello=path.token+b'H'+bytes(16);path.datagram_received(hello,('127.0.0.1',1));self.assertIsNone(path.candidate)
            dest=('127.0.0.1',path.mapped);s.sendto(hello,dest);reply=await asyncio.wait_for(loop.sock_recv(s,96),2)
            s.sendto(path.token+b'R'+reply[17:],dest);self.assertTrue(await connect)

    def test_login_hidden(self):
        m=meshhost.Mesh();m.login='https://invalid.example/';self.assertNotIn(m.login,str(m.view()))
        with self.assertRaises(ValueError):m.authorize()
