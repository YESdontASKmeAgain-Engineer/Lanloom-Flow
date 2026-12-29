import asyncio,os,subprocess,threading,tempfile,unittest,struct
from pathlib import Path
from unittest.mock import patch,MagicMock
from aiohttp.test_utils import TestServer,TestClient
from aiohttp import web
import host,tailguard,udpvideo,wanvideo
from tests.test_tailguard import status,PHONE

class UdpTest(unittest.IsolatedAsyncioTestCase):
    def test_real_direction_and_profiles(self):
        now=[1.];w=wanvideo.Window(lambda:now[0])
        sample=dict(initial='direct',route='direct',down=3.37,udpRate=23.68,burstLoss=.99,rtt=77.64,loaded=78.96)
        self.assertTrue(w.measure(sample,85));self.assertEqual(w.budget,2.63)
        self.assertTrue(w.udp_capacity(sample));self.assertEqual(w.budget,15)
        self.assertEqual(w.measured_cap(False),17.05)
        for mode,target,expect in [(1,15,18),(2,15,19.65),(3,0,5),(3,17,17),(3,100,80)]:
            w.configure(mode,target);w.use_udp(False);self.assertEqual(w.budget,expect)
        w.restore_tcp_limit();self.assertEqual(w.budget,2.63)
        w.configure(0,15);w.use_udp(False);self.assertEqual(w.budget,15)
        now[0]+=121;w.adapt(False);self.assertEqual(w.budget,15);self.assertIsNone(w.measurement)
        self.assertFalse(w.udp_capacity(dict(sample,route='relay')))

    def test_idle_avoids_encoder_churn(self):
        now=[0.];w=wanvideo.Window(lambda:now[0]);w.use_udp(False)
        for i in range(180):
            p=w.sent(500);w.encoded.append((now[0],500));now[0]+=.08;w.pong(p);w.adapt(False)
        self.assertEqual(w.budget,12)
        w.configure(3,15);w.use_udp(False)
        for i in range(160):
            p=w.sent(500);now[0]+=.08;w.pong(p);w.adapt(False)
        self.assertEqual(w.budget,15)

    def test_limits(self):
        flow=wanvideo.Window();flow.measure(dict(route='direct',initial='direct',down=3,rtt=71,loaded=79),85)
        flow.udp_capacity(dict(udpRate=23,burstLoss=1));self.assertEqual(flow.budget,15)
        p=udpvideo.VideoPath('127.0.0.1',lambda:True,flow);p.transport=MagicMock()
        p.datagram_received(p.token+b'H'+bytes(16),('127.0.0.2',9080));self.assertFalse(p.transport.sendto.called)
        p.datagram_received(bytes(16)+b'H'+bytes(16),('127.0.0.1',9080));self.assertFalse(p.transport.sendto.called)
        p.datagram_received(p.token+b'H'+bytes(16),('127.0.0.1',9080));self.assertTrue(p.transport.sendto.called)
        p.datagram_received(p.token+b'R'+bytes(16),('127.0.0.1',9080));self.assertFalse(p.ready.is_set())
        p.datagram_received(p.token+b'R'+p.challenge,('127.0.0.1',9080));self.assertTrue(p.ready.is_set())
        p.reset();p.datagram_received(p.token+b'S'+bytes(8),p.endpoint);self.assertFalse(p.configured.is_set())
        p.close()

    @unittest.skipUnless(os.getenv('LANLOOM_TEST_NET_JAVA')=='1','needs Android build')
    async def test_java_loss(self):
        from android.build_apk import find_toolchain
        j,_,jar=find_toolchain();classes=max(Path('android').glob('.apk-1.0.41-*/classes.jar'),key=lambda p:p.stat().st_mtime)
        with tempfile.TemporaryDirectory(dir='.build') as tmp:
            cp=os.pathsep.join(map(str,[tmp,classes,'.build/android-test/json.jar',jar]))
            subprocess.run([j/'bin/javac.exe','-cp',cp,'-d',tmp,'tests/UdpHarness.java'],check=True)
            loop=asyncio.get_running_loop();q=asyncio.Queue();flow=wanvideo.Window();flow.setup(85,False)
            path=udpvideo.VideoPath('127.0.0.1',lambda:True,flow);self.addCleanup(path.close)
            opening=asyncio.create_task(path.open('127.0.0.1',q));offer=await asyncio.wait_for(q.get(),3)
            proc=await asyncio.create_subprocess_exec(str(j/'bin/java.exe'),'-cp',cp,'com.lanloom.flow.UdpHarness',str(offer['port']),offer['ticket'],stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
            try:
                self.assertTrue(await opening);path.reset();proc.stdin.write(b'1\n');await proc.stdin.drain()
                await asyncio.wait_for(path.configured.wait(),2)
                original=path.sock;lost=set();retries=[]
                def inject(pkt,addr):
                    _,_,seq,_,i,_,_=udpvideo.HEADER.unpack_from(pkt)
                    if (seq==2 and i==3) or seq==3:
                        if (seq,i) not in lost:lost.add((seq,i));return
                        retries.append((seq,i))
                    return original.sendto(pkt,addr)
                path.sock=MagicMock();path.sock.sendto.side_effect=inject
                for i in range(1,5):
                    item=wanvideo.Picture(threading.Event(),loop.time(),bytes([i])*9201,i==1,False)
                    await path.send(item)
                out,err=await asyncio.wait_for(proc.communicate(),9);print(out.decode());self.assertEqual(proc.returncode,0,err)
                self.assertIn((2,3),retries);self.assertIn((3,0),retries)
            finally:
                if proc.returncode is None:proc.kill();await proc.wait()

    @unittest.skipUnless(os.getenv('LANLOOM_TEST_NVENC')=='1' and os.getenv('LANLOOM_TEST_NET_JAVA')=='1','needs Android build and GPU')
    async def test_full_stream(self):
        from android.build_apk import find_toolchain
        from tests.test_avc_stream import FakeScreen
        j,_,jar=find_toolchain();classes=max(Path('android').glob('.apk-1.0.41-*/classes.jar'),key=lambda p:p.stat().st_mtime)
        srv=host.HostServer(host.Settings('501922',discovery=False))
        @web.middleware
        async def private(req,handler):
            req[tailguard.EPOCH]=srv.tail.epoch
            return await handler(req)
        srv.app.middlewares.insert(0,private)
        screens=[dict(index=i,width=2160,height=1350) for i in range(2)]
        send=udpvideo.VideoPath.send
        with tempfile.TemporaryDirectory(dir='.build') as tmp,patch('tailguard.read_status',return_value=status()),patch.object(host.mouse,'Controller'),patch.object(host.keyboard,'Controller'),patch.object(srv,'screens',return_value=screens),patch.object(host,'direct_output',return_value=None),patch('dxcam.create',side_effect=lambda **kw:FakeScreen()):
            cp=os.pathsep.join(map(str,[tmp,classes,'.build/android-test/json.jar',jar]))
            subprocess.run([j/'bin/javac.exe','-cp',cp,'-d',tmp,'tests/VideoPathHarness.java'],check=True)
            await srv.tail.refresh();await srv.tail.configure(PHONE)
            async with TestServer(srv.app,host='127.0.0.1') as server:
                for mode in ('switch','stall','retry'):
                    paths=[];budgets=[];received=[];metrics=[]
                    async def inject(path,item):
                        if not paths or paths[-1] is not path:
                            paths.append(path);budgets.append(path.flow.budget)
                        if path.flow.received:
                            received.append(path.flow.received);metrics.append(path.flow.rates())
                        if mode!='switch' and len(paths)==1 and path.seq>=20:return
                        await send(path,item)
                    folder=Path(tmp)/mode;folder.mkdir()
                    with patch.object(udpvideo.VideoPath,'send',inject):
                        proc=await asyncio.create_subprocess_exec(str(j/'bin/java.exe'),'-cp',cp,'com.lanloom.flow.VideoPathHarness',str(server.port),str(folder),mode,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                        try:out,err=await asyncio.wait_for(proc.communicate(),21)
                        finally:
                            if proc.returncode is None:proc.kill();await proc.wait()
                        print(mode,out.decode(),err.decode()[:500]);self.assertEqual(proc.returncode,0)
                    self.assertEqual(budgets[0],17)
                    if mode=='retry':self.assertEqual(budgets,[17,17])
                    if mode=='switch':
                        self.assertTrue(received);self.assertGreater(received[-1][1],0)
                        self.assertGreater(min(metrics[-1]),0);print('target',budgets[0],'encoded/sent',metrics[-1],'received',received[-1][1:])
                    files=list(folder.glob('*.hevc'));self.assertGreaterEqual(len(files),2)
                    for file in files:
                        dec=subprocess.run([host.ffmpeg_path(),'-loglevel','error','-xerror','-f','hevc','-i',str(file),'-vf','scale=32:20,format=rgb24','-fps_mode','passthrough','-f','rawvideo','pipe:1'],capture_output=True,timeout=15)
                        print(file.name,'decoded',len(dec.stdout)//1920);self.assertEqual(dec.returncode,0,dec.stderr[:300]);self.assertTrue(dec.stdout)

    async def test_fallback(self):
        srv=host.HostServer(host.Settings('501922',discovery=False))
        @web.middleware
        async def private(req,handler):
            req[tailguard.EPOCH]=srv.tail.epoch
            return await handler(req)
        srv.app.middlewares.insert(0,private)
        def fake(w,h,**opts):
            if opts.get('hevc'):raise RuntimeError('HEVC unavailable')
            done=threading.Event();enc=MagicMock(width=w,height=h,pipeline='fake');enc.proc.poll.return_value=None
            enc.close.side_effect=enc.proc.terminate.side_effect=done.set
            def frames():
                yield (b'sps',b'pps'),host.NAL_PREFIX+b'\x65\x10'
                done.wait(5)
            enc.packets.side_effect=frames;return enc
        with patch('tailguard.read_status',return_value=status()),patch.object(host,'wg_backend_available',return_value=True),patch.object(host,'h264_available',return_value=True),patch.object(host,'direct_output',return_value=0),patch.object(host,'H264Encoder',side_effect=fake),patch.object(srv,'screens',return_value=[dict(width=1280,height=800,index=0)]),patch.object(host.mouse,'Controller'),patch.object(host.keyboard,'Controller'),patch('dxcam.create',side_effect=RuntimeError('unsupported')):
            await srv.tail.refresh();await srv.tail.configure(PHONE)
            async with TestClient(TestServer(srv.app,host='127.0.0.1')) as client:
                ws=await client.ws_connect('/ws');await ws.send_json({'t':'pair','pin':'501922'});await ws.receive_json(timeout=2)
                await ws.send_json(dict(t='stream',on=True,codec=host.AVC_STREAM,udpVideo=1,hevc=True))
                offer=await ws.receive_json(timeout=2);self.assertEqual(offer['t'],'videoOffer')
                await ws.send_json(dict(t='rtt',n=223));self.assertEqual((await ws.receive_json(timeout=1))['n'],223)
                cfg=await ws.receive_json(timeout=5);self.assertEqual(cfg['codec'],host.AVC_STREAM);self.assertNotIn('udpEpoch',cfg)
                self.assertEqual(await ws.receive_bytes(timeout=3),host.NAL_PREFIX+b'\x65\x10');await ws.close()
