"""Check actual PC routes and Java sync logic against isolated temporary content."""
import asyncio
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from aiohttp.test_utils import TestServer
import host
from android import publish_ui
from android.build_apk import find_toolchain

ROOT=Path(__file__).resolve().parents[1]

@unittest.skipUnless(os.getenv('LANLOOM_TEST_UI_SYNC')=='1','local JDK and release signer required')
class UiSyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_sync(self):
        j,_,jar=find_toolchain()
        harness=ROOT/'.build/android-test'
        from android.build_apk import VERSION_NAME
        classes=max((ROOT/'android').glob(f'.apk-{VERSION_NAME}-*/classes.jar'),key=lambda f:f.stat().st_mtime)
        with tempfile.TemporaryDirectory(dir=ROOT/'.build') as tmp:
            work=Path(tmp)
            cp=os.pathsep.join(map(str,[classes,work,harness/'json.jar',jar]))
            compiler=await asyncio.create_subprocess_exec(str(j/'bin/javac.exe'),'-encoding','UTF-8','-cp',cp,'-d',tmp,str(ROOT/'tests/SyncHarness.java'))
            self.assertEqual(await asyncio.wait_for(compiler.wait(),30),0)
            release=work/'lanloom-ui.json'
            data=json.loads(publish_ui.SOURCE.read_bytes());data['style']['idleSeconds']=4
            first=publish_ui.bundle(data,1);data['style']['idleSeconds']=7;second=publish_ui.bundle(data,2)
            api=host.HostServer(host.Settings('001928',discovery=False))
            requests=[]
            async def run(address,expected):
                p=await asyncio.create_subprocess_exec(str(j/'bin/java.exe'),'-cp',cp,'com.lanloom.flow.SyncHarness',tmp,address,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                out,err=await asyncio.wait_for(p.communicate(),12)
                self.assertEqual(p.returncode,0,err);self.assertEqual(out.decode().strip(),expected,err)
            async def capture(request,response):requests.append(request.path.rsplit('/',1)[-1])
            api.app.on_response_prepare.append(capture)
            with patch.object(host,'ui_path',return_value=release):
                async with TestServer(api.app,host='127.0.0.1') as server:
                    addr='127.0.0.1:'+str(server.port)
                    release.write_bytes(publish_ui.encode(first));await run(addr,'updated:1:4');self.assertEqual(requests,['manifest','style','tools','labels']);requests.clear()
                    await run(addr,'unchanged:1:4');self.assertEqual(requests,['manifest']);requests.clear()
                    release.write_bytes(publish_ui.encode(second));await run(addr,'updated:2:7');self.assertEqual(requests,['manifest','style']);requests.clear()
                    broken=publish_ui.bundle(data,3);broken['manifest']['signature']='AA=='
                    data['style']['idleSeconds']=8;missing=publish_ui.bundle(data,3);missing['sections']['style']='e30='
                    bad=copy.deepcopy(data);bad['style']['idleSeconds']=0
                    for packet in [first, broken, missing, publish_ui.bundle(bad,3)]:
                        release.write_bytes(publish_ui.encode(packet));await run(addr,'failed:2:7')
                    release.write_bytes(publish_ui.encode(publish_ui.bundle(data,3,34)));await run(addr,'native:2:7')
                    release.write_bytes(b'{');await run(addr,'failed:2:7')
                    await run('offline','cached:2:7');await run('reject','cached:1:4')
                    release.write_bytes(publish_ui.encode(second));await run(addr,'updated:2:7')
                    (work/'interface-v1.json').write_bytes(b'broken');await run('offline','cached:1:4')
                    print('Initial + manifest only + one-section delta; bad signature, wrong hash, old version, invalid values, native requirement, offline and recovery OK')
