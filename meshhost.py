"""Private tsnet sidecar. No executable search, public control port, or shared system identity."""
import asyncio,json,os,secrets,subprocess,sys
from pathlib import Path
from urllib.parse import urlsplit
from aiohttp import web
from tailguard import tail_ip,EPOCH

BRIDGE=web.RequestKey('embedded_bridge',object)
ALLOWED=frozenset(('/ws','/file','/net/down','/net/up','/install/app.apk','/android-latest','/ui/v1/manifest','/ui/v1/style','/ui/v1/labels','/ui/v1/tools'))

class Mesh:
    def __init__(self):
        self.proc=None;self.lock=asyncio.Lock();self.key='';self.login='';self.task=None
        self.state='off';self.closing=False
        self.folder=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'LanloomFlow'/'embedded-v1'
        self.exe=Path(sys._MEIPASS,'mesh','lanloom-node.exe') if getattr(sys,'frozen',False) else Path(__file__).parent/'.build/mesh/lanloom-node.exe'

    async def call(self,op,**args):
        async with self.lock:
            if op=='start' and self.proc is None:
                if os.getenv('LANLOOM_LOCAL_ONLY')=='1':raise ValueError('Local tests only')
                env={k:v for k,v in os.environ.items() if not k.upper().startswith(('TS_','TSNET_','TAILSCALE_'))}
                env['TS_NO_LOGS_NO_SUPPORT']='true'
                self.proc=await asyncio.create_subprocess_exec(str(self.exe),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),limit=1024*1024)
            p=self.proc
            if not p or p.returncode is not None:raise ValueError('内置网络未运行 / Engine offline')
            try:
                p.stdin.write((json.dumps(dict(Op=op,**args))+'\n').encode());await p.stdin.drain()
                result=json.loads(await asyncio.wait_for(p.stdout.readline(),15 if op in ('start','stop','logout') else 6))
            except BaseException:
                if p.returncode is None:p.kill()
                self.proc=None;self.key='';self.state='error';raise
            if result.get('error'):raise ValueError('内置网络 / Mesh: '+str(result['error']))
            return result

    async def status(self):
        data=await self.call('status');self.state=data.get('BackendState','offline');self.login=data.get('login','')
        return data

    def view(self):
        return dict(enabled=self.proc is not None,state=self.state,login=bool(self.login))

    def authorize(self):
        u=urlsplit(self.login)
        if u.scheme!='https' or u.netloc not in ('login.tailscale.com','controlplane.tailscale.com'):raise ValueError('请稍后重试 / Login not ready')
        os.startfile(self.login)

    async def enable(self,guard):
        if self.proc is not None:return
        if guard.active or guard.grant:raise ValueError('请先关闭外置跨网授权 / Disable external access first')
        self.state='Starting';self.closing=False
        try:
            await self.call('start',Dir=str(self.folder));guard.mesh=self
            await guard.refresh()
            async def monitor():
                while guard.mesh is self and not self.closing:
                    await asyncio.sleep(2 if self.state!='Running' else 5)
                    if not self.closing:await guard.refresh()
            self.task=asyncio.create_task(monitor())
        except Exception:
            await self.stop(guard);raise

    async def bind(self,ip,node,port):
        secret=secrets.token_hex(32)
        await self.call('bind',Peer=ip,ID=node,Key=secret,Port=8765,Local=port)
        self.key=secret

    async def unbind(self):
        self.key=''
        if self.proc:await self.call('unbind')

    async def stop(self,guard,logout=False):
        self.closing=True;self.key=''
        try:
            if guard.mesh is self:
                async with guard.lock:
                    await guard.revoke();guard.mesh=None;guard.peers={};guard.local=None;guard.state='off'
            if self.proc:await self.call('logout' if logout else 'stop')
        finally:
            guard.mesh=None;self.login='';self.state='off'
            if self.task:self.task.cancel();self.task=None
            p=self.proc;self.proc=None
            if p:
                p.stdin.close()
                try:await asyncio.wait_for(p.wait(),3)
                except asyncio.TimeoutError:p.kill();await p.wait()

    def accept(self,req,guard):
        who=req.headers.get('X-Lanloom-Node','');token=req.headers.get('X-Lanloom-Mesh','')
        if (req.remote!='127.0.0.1' or req.path not in ALLOWED or guard.mesh is not self
            or not self.key or not token.isascii() or not secrets.compare_digest(self.key,token)
            or not tail_ip(who) or not guard.grant or guard.grant!=guard.identity(who)):
            raise web.HTTPForbidden()
        # Never expose the process-only proof to downstream request logging.
        headers=req.headers.copy();headers.popall('X-Lanloom-Mesh',None);headers.popall('X-Lanloom-Node',None)
        r=req.clone(remote=who,headers=headers);r[EPOCH]=guard.epoch;r[BRIDGE]=self
        return r

    async def map(self,peer,local,port):
        result=await self.call('udp',Peer=peer,Local=local,Port=port)
        return result['port']

    def release(self,local):
        async def close():
            try:await self.call('unmap',Local=local)
            except Exception:pass
        if self.proc and not self.closing:asyncio.create_task(close())
