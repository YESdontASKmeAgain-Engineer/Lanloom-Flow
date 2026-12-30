"""Private tsnet sidecar. No executable search, public control port, or shared system identity."""
import asyncio,json,os,secrets,subprocess,sys
from pathlib import Path
from urllib.parse import urlsplit
from aiohttp import web
from tailguard import tail_ip,EPOCH

BRIDGE=web.RequestKey('embedded_bridge',object)
ALLOWED=frozenset(('/ws','/file','/net/down','/net/up','/install/app.apk','/android-latest','/ui/v1/manifest','/ui/v1/style','/ui/v1/labels','/ui/v1/tools'))

class MeshRecovery:
    """Machine-local, opt-in. Never persist a bridge key, IP, PIN or session."""
    def __init__(self, engine, guard):
        self.engine, self.guard = engine, guard
        self.path = engine.folder.parent / 'mesh-recovery.json'
        self.lock = asyncio.Lock()
        self.auto = False
        self.device = ''
        self.worker = None
        self.problem = ''

    def load(self):
        self.auto, self.device = False, ''
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(data, dict) and data.get('version') == 1 and data.get('auto') is True:
                device = data.get('device', '')
                if isinstance(device, str) and (not device or (len(device)==64 and all(x in '0123456789abcdef' for x in device))):
                    self.auto, self.device = True, device
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            self.problem = 'settings'

    def store(self, auto, device=''):
        if not auto:device = ''
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.' + secrets.token_hex(8) + '.tmp')
        with tmp.open('x', encoding='utf-8') as f:
            json.dump(dict(version=1,auto=auto,device=device), f)
        os.replace(tmp, self.path)
        self.auto, self.device, self.problem = auto, device, ''

    @staticmethod
    def fingerprint(identity):
        import hashlib
        local, _, remote = identity
        return hashlib.sha256(json.dumps([local[2],local[0],remote],separators=(',',':')).encode()).hexdigest()

    def view(self):
        return dict(self.engine.view(), auto=self.auto, remembered=bool(self.device), problem=self.problem)

    async def tick(self):
        async with self.lock:
            m, g = self.engine, self.guard
            if not self.auto and g.mesh is not m:return
            if m.proc is None:
                if g.mesh is m:await m.stop(g)
                if not self.auto:return
                await m.enable(g,monitor_status=False)
            else:
                await g.refresh()
            self.problem = ''
            if self.auto and self.device and g.mesh is m and not g.grant and g.local:
                matches = [g.identity(ip) for ip in g.peers if self.fingerprint(g.identity(ip)) == self.device]
                if len(matches) == 1:
                    await g.configure(matches[0][1], expected=matches[0])

    def watch(self):
        if not self.worker or self.worker.done():
            self.worker = asyncio.create_task(self._run())

    async def _run(self):
        delay = 2
        while self.auto or self.guard.mesh is self.engine:
            try:
                await self.tick()
                delay = 5 if self.engine.state == 'Running' else 3
            except Exception:
                self.problem = 'retry'
                delay = min(delay*2, 30)
            await asyncio.sleep(delay)

    async def cleanup(self, app):
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker,return_exceptions=True)
            self.worker = None
        await self.guard.cleanup(app)

    async def action(self, action, value=None):
        async with self.lock:
            m, g = self.engine, self.guard
            if action == 'mesh_auto':
                if type(value) is not bool:raise ValueError('Expected on/off')
                if value and g.mesh is not m and (g.active or g.grant):raise ValueError('请先关闭外置授权 / Disable external access first')
                device = self.fingerprint(g.grant) if g.mesh is m and g.grant else self.device
                self.store(value,device)
                if value:self.watch()
            elif action == 'mesh_start':
                if self.auto and g.mesh is not m:raise ValueError('内置组网正在恢复 / Recovering')
                await m.enable(g,monitor_status=False)
                self.watch()
            elif action in ('mesh_stop','mesh_logout'):
                if g.mesh is not m and not self.auto:raise ValueError('Not enabled')
                try:
                    self.store(False)
                except OSError:
                    self.auto,self.device = False,''
                    raise
                finally:
                    if g.mesh is m:await m.stop(g,action=='mesh_logout')
            elif action == 'tail_refresh':
                if self.auto and g.mesh is not m:raise ValueError('内置组网正在恢复 / Recovering')
                await g.refresh()
            elif action == 'tail_allow':
                if value == '' and self.device:
                    try:self.store(self.auto)
                    finally:
                        self.device = ''
                        await g.configure('')
                    return
                if self.auto and g.mesh is not m:raise ValueError('内置组网正在恢复 / Recovering')
                await g.configure(value)
                if self.auto and g.mesh is m and value:
                    try:self.store(True,self.fingerprint(g.grant))
                    except OSError:
                        await g.configure('')
                        raise
            else:raise ValueError('Unknown network action')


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
            if not p or p.returncode is not None:
                self.proc=None;self.key='';self.login='';self.state='error'
                raise ValueError('内置网络未运行 / Engine offline')
            try:
                p.stdin.write((json.dumps(dict(Op=op,**args))+'\n').encode());await p.stdin.drain()
                result=json.loads(await asyncio.wait_for(p.stdout.readline(),15 if op in ('start','stop','logout') else 6))
            except BaseException:
                if p.returncode is None:p.kill()
                self.proc=None;self.key='';self.state='error';raise
            if result.get('error'):raise ValueError('内置网络 / Mesh: '+str(result['error']))
            return result

    async def status(self):
        try:
            data=await self.call('status')
        except Exception:
            self.state='offline';self.login=''
            raise
        self.state=data.get('BackendState','offline');self.login=data.get('login','')
        return data

    def view(self):
        return dict(enabled=self.proc is not None,state=self.state,login=bool(self.login))

    def authorize(self):
        u=urlsplit(self.login)
        if u.scheme!='https' or u.netloc not in ('login.tailscale.com','controlplane.tailscale.com'):raise ValueError('请稍后重试 / Login not ready')
        os.startfile(self.login)

    async def enable(self,guard,*,monitor_status=True):
        if self.proc is not None:return
        if guard.active or guard.grant:raise ValueError('请先关闭外置跨网授权 / Disable external access first')
        self.state='Starting';self.closing=False;self.login=''
        try:
            await self.call('start',Dir=str(self.folder));guard.mesh=self
            await guard.refresh()
            async def monitor():
                while guard.mesh is self and not self.closing:
                    await asyncio.sleep(2 if self.state!='Running' else 5)
                    if not self.closing:await guard.refresh()
            if monitor_status:self.task=asyncio.create_task(monitor())
        except (Exception,asyncio.CancelledError):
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
