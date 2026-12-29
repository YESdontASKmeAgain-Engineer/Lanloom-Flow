import asyncio
import threading
import time
import unittest
from unittest.mock import patch, MagicMock
from aiohttp import web, WSMsgType
from aiohttp.test_utils import TestClient, TestServer
import host
import tailguard
from wanvideo import Picture, Window, is_idr
from tests.test_tailguard import status, PHONE

NAL=b'\0\0\0\1'
IDR=NAL+b'\x65'
P=NAL+b'\x41'

class FeedbackTests(unittest.TestCase):
    def test_direction_capacity_and_expiry(self):
        now=[0.];w=Window(lambda:now[0]);w.setup(85,False)
        sample=dict(route='direct',initial='direct',down=4,up=100,rtt=80,loaded=580)
        self.assertTrue(w.measure(sample,85));self.assertAlmostEqual(w.budget,2.4)
        w.setup(90,False);self.assertAlmostEqual(w.budget,2.4)
        for i in range(150):
            seq=w.sent(4000);now[0]+=.08;w.pong(seq);w.adapt(False)
        self.assertLessEqual(w.budget,2.4)
        now[0]=121;self.assertIsNone(w.measured_cap(False))
        self.assertTrue(w.measure(dict(sample,down=40,loaded=85),85));self.assertEqual(w.budget,28)
        self.assertIsNone(w.measured_cap(True));self.assertIsNone(w.measured_cap(False))
        for patch in [dict(route='relay'),dict(initial='lan',route='lan'),dict(down=None),dict(down=0),dict(down=float('nan'))]:
            self.assertFalse(w.measure(dict(sample,**patch),85))
        self.assertTrue(w.measure(dict(sample,rtt=None,loaded=None),85));self.assertAlmostEqual(w.budget,2.8)
        self.assertIsNone(Window().measurement)

    def test_calibrated_idr_bursts_and_expiry(self):
        from collections import deque
        for capacity in (2,4,8,12,25,40,80):
            now=[0.];w=Window(lambda:now[0]);pending=deque();last=0
            w.measure(dict(initial='direct',route='direct',down=capacity,rtt=85,loaded=560 if capacity<=4 else 140),85)
            for n in range(900):
                now[0]=max(now[0],n/60)
                while pending and pending[0][0]<=now[0]:w.pong(pending.popleft()[1])
                if n%30==0:w.adapt(False)
                key=n%30==0;size=int(w.budget*125000*(4.2 if key else .89)/60)
                if w.accept(Picture(None,n/60,bytes(size),key,False)):
                    now[0]+=w.pace(size);last=max(now[0],last)+size*8e-6/capacity
                    pending.append((last+.085,w.sent(size)))
            self.assertLess(w.dropped,15,capacity);self.assertLess(w.rtt,.18)
            before=w.budget;now[0]=121;w.adapt(False)
            self.assertIsNone(w.measurement)
            if capacity<=4:self.assertTrue(w.emergency);self.assertEqual(before,w.budget)

    def test_continuous_pressure_can_escape_old_minimum(self):
        now=[0.];w=Window(lambda:now[0]);w.setup(85,False)
        for i in range(28):
            marker=w.sent(29000);now[0]+=.48;w.pong(marker);w.pressure.append(now[0]);w.adapt(False)
        self.assertLess(w.budget,7);self.assertGreaterEqual(w.budget,1)
        for i in range(180):
            marker=w.sent(4000);now[0]+=.08;w.pong(marker)
        rate,fps=w.rate_stats();self.assertAlmostEqual(rate,.4,places=2);self.assertAlmostEqual(fps,12.5,places=1)
        now[0]+=5;self.assertEqual(w.rate_stats(),(0.,0.))

    def test_nal_boundaries(self):
        self.assertTrue(is_idr(NAL+b'\x09\x10'+NAL+b'\x06\x07'+IDR+b'abc'))
        self.assertFalse(is_idr(P+b'abc'))
        self.assertFalse(is_idr(b''))
        self.assertFalse(is_idr(NAL))

    def test_stall_gap_and_recovery(self):
        now=[0.0]; w=Window(lambda:now[0]);w.setup(80,False)
        def picture(i):return Picture(None,now[0],(IDR if i%30==0 else P)+b'x'*16000,i%30==0,False)
        marks=[]; delivered=[]
        for i in range(150):
            now[0]=i/60; item=picture(i)
            if w.accept(item):
                delivered.append(i);marks.append(w.sent(len(item.data)))
        self.assertLessEqual(len(delivered),15)
        self.assertLess(w.inflight,250000)
        w.pong(b'bad');self.assertGreater(w.inflight,0)
        w.pong(marks[-1]);self.assertEqual(w.inflight,0)
        self.assertFalse(w.accept(picture(151)))
        self.assertTrue(w.accept(picture(180)))
        self.assertTrue(w.accept(picture(181)))
        self.assertFalse(w.accept(Picture(None,0,IDR,True,False)))
        self.assertFalse(w.accept(picture(182)))
        print('2.5 s without feedback:', len(delivered),'sent,',150-len(delivered),'suppressed; next IDR resumes')

    def test_jitter_does_not_lock_low_profile(self):
        now=[0.];w=Window(lambda:now[0]);w.setup(80,False)
        for i in range(145):
            marker=w.sent(8000);now[0]+=.31 if i%23==0 else .078;w.pong(marker)
            if i in (5,14,29):w.pressure.append(now[0])
            w.adapt(False)
            self.assertGreaterEqual(w.budget,8)
        self.assertGreater(w.budget,8)

    def test_direct_floor_and_relay_recovery(self):
        now=[0.];w=Window(lambda:now[0]);w.setup(85,False)
        for i in range(64):
            marker=w.sent(28000);now[0]+=.36;w.pong(marker);w.adapt(False)
        self.assertEqual(w.budget,7)
        for i in range(45):
            marker=w.sent(8000);now[0]+=.08;w.pong(marker);w.adapt(True)
        self.assertEqual(w.budget,3)
        for i in range(65):
            marker=w.sent(8000);now[0]+=.08;w.pong(marker);w.adapt(False)
        self.assertGreaterEqual(w.budget,6)

    def test_slow_then_stable(self):
        now=[0.0];w=Window(lambda:now[0]);w.setup(80,False)
        for i in range(10):
            token=w.sent(18000);now[0]+=.36;w.pong(token)
        self.assertTrue(w.adapt(False));self.assertLess(w.budget,8)
        low=w.budget
        for i in range(360):
            token=w.sent(12000);now[0]+=.08;w.pong(token)
        self.assertTrue(w.adapt(False));self.assertGreater(w.budget,low)
        w.setup(90,True);self.assertEqual(w.budget,2)
        self.assertTrue(w.accept(Picture(None,now[0],b'X'*198000,True,False)))
        key=w.sent(198000);w.reset_stream();self.assertEqual(w.inflight,198000)
        w.pong(key);self.assertEqual(w.inflight,0)

class AndroidFeedback(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(__import__('os').environ.get('LANLOOM_TEST_WAN_JAVA')=='1','Needs existing controller classes and JDK')
    async def test_actual_client(self):
        import os,subprocess,tempfile
        from pathlib import Path
        from android.build_apk import find_toolchain
        from tests.test_avc_stream import FakeScreen
        j,_,jar=find_toolchain()
        classes=max(Path('android').glob('.apk-1.0.41-*/classes.jar'),key=lambda p:p.stat().st_mtime)
        srv=host.HostServer(host.Settings('501922',discovery=False))
        @web.middleware
        async def session(req,handler):
            req[tailguard.EPOCH]=srv.tail.epoch
            return await handler(req)
        srv.app.middlewares.insert(0,session)
        with tempfile.TemporaryDirectory(dir='.build') as tmp,patch('tailguard.read_status',return_value=status()),patch.object(host.mouse,'Controller'),patch.object(host.keyboard,'Controller'),patch.object(srv,'screens',return_value=[dict(index=0,width=2160,height=1350)]),patch.object(host,'direct_output',return_value=None),patch('dxcam.create',side_effect=lambda **kw:FakeScreen()):
            cp=os.pathsep.join(map(str,[tmp,classes,'.build/android-test/json.jar',jar]))
            subprocess.run([j/'bin/javac.exe','-cp',cp,'-d',tmp,'tests/WanFeedbackHarness.java'],check=True)
            await srv.tail.refresh();await srv.tail.configure(PHONE)
            async with TestServer(srv.app,host='127.0.0.1') as server:
                proc=await asyncio.create_subprocess_exec(str(j/'bin/java.exe'),'-cp',cp,'com.lanloom.flow.WanFeedbackHarness',str(server.port),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                out,err=await asyncio.wait_for(proc.communicate(),20)
                print(out.decode());self.assertEqual(proc.returncode,0,err)

class PrivateWebsocket(unittest.IsolatedAsyncioTestCase):
    async def test_stalled_receiver_input_switch_and_resume(self):
        srv=host.HostServer(host.Settings('501922',discovery=False))
        @web.middleware
        async def session(req,handler):
            req[tailguard.EPOCH]=srv.tail.epoch
            return await handler(req)
        srv.app.middlewares.insert(0,session)
        stops=[]
        def create(w,h,**args):
            stop=threading.Event();stops.append(stop)
            enc=MagicMock(width=w,height=h,pipeline='test');enc.proc.poll.return_value=None
            enc.proc.terminate.side_effect=stop.set;enc.close.side_effect=stop.set
            def packets():
                seq=0
                while not stop.wait(.012):
                    # Three fill the 227 KB startup window; the fourth must be held
                    # even if the client is descheduled while awaiting its RTT reply.
                    yield ((b'sps',b'pps') if seq==0 else None),(IDR if seq%12==0 else P)+seq.to_bytes(4,'big')+b'x'*65000
                    seq+=1
            enc.packets.side_effect=packets
            return enc
        screens=[dict(index=0,width=2560,height=1600),dict(index=1,width=2240,height=1400)]
        with patch('tailguard.read_status',return_value=status()),patch.object(host,'wg_backend_available',return_value=True),patch.object(host,'h264_available',return_value=True),patch.object(host,'direct_output',return_value=0),patch.object(host,'H264Encoder',side_effect=create),patch.object(srv,'screens',return_value=screens),patch.object(host.mouse,'Controller'),patch.object(host.keyboard,'Controller'):
            await srv.tail.refresh();await srv.tail.configure(PHONE)
            async with TestClient(TestServer(srv.app,host='127.0.0.1')) as client:
                ws=await client.ws_connect('/ws',autoping=False)
                await ws.send_json({'t':'pair','pin':'501922'});await ws.receive_json(timeout=3)
                await ws.send_json({'t':'stream','on':True,'codec':host.AVC_STREAM})
                self.assertEqual((await ws.receive_json(timeout=4))['t'],'video')
                marks=[]
                for i in range(3):
                    pkt=await ws.receive_bytes(timeout=3)
                    self.assertEqual(is_idr(pkt),i==0)
                    msg=await ws.receive(timeout=2);self.assertEqual(msg.type,WSMsgType.PING);marks.append(msg.data)
                await ws.send_json({'t':'rtt','n':678});self.assertEqual((await ws.receive_json(timeout=2))['n'],678)
                await ws.pong(marks[-1]);pkt=await ws.receive_bytes(timeout=3)
                if not is_idr(pkt):
                    self.assertEqual(int.from_bytes(pkt[5:9],'big'),3)
                await ws.pong((await ws.receive(timeout=2)).data)
                await ws.send_json({'t':'screen','index':1})
                async with asyncio.timeout(4):
                    while True:
                        msg=await ws.receive()
                        if msg.type==WSMsgType.PING:await ws.pong(msg.data)
                        if msg.type==WSMsgType.TEXT and msg.json()['t']=='screen': break
                self.assertEqual((await ws.receive_json(timeout=2))['width'],2240)
                self.assertTrue(is_idr(await ws.receive_bytes(timeout=3)))
                await ws.close()
            self.assertTrue(all(stop.is_set() for stop in stops))
