"""Local, opt-in Tailscale access. No network discovery or system changes."""
import asyncio
import ipaddress
import json
from pathlib import Path
import subprocess
from aiohttp import web

EPOCH = web.RequestKey('tail_epoch', int)
POOL = ipaddress.IPv4Network('100.64.0.0/10')


def tail_ip(value):
    try:
        return isinstance(value, str) and ipaddress.IPv4Address(value) in POOL
    except ValueError:
        return False


def read_status():
    from win32com.shell import shell, shellcon
    base = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, 0, 0))
    exe = base / 'Tailscale' / 'tailscale.exe'
    if not exe.is_file():
        raise FileNotFoundError('Tailscale')
    result = subprocess.run([str(exe), 'status', '--json'], capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=4, check=True)
    return json.loads(result.stdout)


def snapshot(data):
    me = data.get('Self') or {}
    local = next((v for v in me.get('TailscaleIPs') or [] if tail_ip(v)), '')
    if (data.get('BackendState') != 'Running' or not local or not me.get('ID')
            or not me.get('UserID') or me.get('Expired') or me.get('Tags')):
        raise ValueError('Offline')
    peers = {}
    for peer in (data.get('Peer') or {}).values():
        if (not peer.get('ID') or peer.get('Expired') or peer.get('UserID') != me['UserID']
                or peer.get('ID') == me['ID'] or peer.get('Tags')):
            continue
        ip = next((v for v in peer.get('TailscaleIPs') or [] if tail_ip(v)), '')
        if not ip or ip == local:
            continue
        route = 'unknown'
        if peer.get('Active'):
            if peer.get('CurAddr'):
                route = 'direct'
            elif peer.get('PeerRelay') or peer.get('Relay'):
                route = 'relay'
        peers[ip] = (peer['ID'], str(peer.get('HostName') or ip)[:54], route)
    # Include the account in the live grant, even if both IPs stay the same.
    return (me['ID'], local, str(me['UserID'])), peers


class TailGuard:
    def __init__(self):
        self.local = None
        self.peers = {}
        self.grant = None
        self.mesh=None
        self.host_port=8765
        self.state = 'off'
        self.active = set()
        self.lock = asyncio.Lock()
        self.epoch = 0
        self.watch = None

    def view(self, port):
        ip = self.grant[1] if self.grant else ''
        return {'state': self.state, 'address': f'{self.local[1]}:{port}' if self.local else '',
                'peer': ip, 'route': self.peers[ip][2] if ip in self.peers else 'unknown',
                'choices': [{'ip': key, 'name': p[1]} for key, p in self.peers.items()]}

    async def revoke(self):
        self.epoch += 1
        self.grant = None
        if self.watch and self.watch is not asyncio.current_task():
            self.watch.cancel()
        self.watch = None
        sessions = tuple(self.active)
        self.active.clear()
        if self.mesh and self.mesh.key:
            try:await self.mesh.unbind()
            except Exception:self.mesh.key=''
        for ws in sessions:
            await ws.close(code=1008, message=b'Private link disabled')

    def identity(self, ip):
        if self.local and ip in self.peers:
            return self.local, ip, self.peers[ip][0]
        return None

    async def refresh(self):
        async with self.lock:
            try:
                data=await self.mesh.status() if self.mesh else await asyncio.to_thread(read_status)
                self.local,self.peers=snapshot(data)
                self.state = 'ready'
            except Exception as exc:
                self.local, self.peers = None, {}
                self.state = 'missing' if isinstance(exc, FileNotFoundError) else 'offline'
            if self.grant and self.identity(self.grant[1]) != self.grant:
                await self.revoke()

    async def configure(self, ip, *, expected=None):
        if ip == '':
            await self.revoke()
            return
        if not tail_ip(ip) or ip not in self.peers:
            raise ValueError('请先刷新并选择自己的设备 / Refresh and select your own device')
        original = self.identity(ip)
        if expected is not None and (self.mesh is None or not original or original != expected):
            raise ValueError('Trusted node changed')
        epoch = self.epoch
        await self.refresh()
        if original != self.identity(ip) or epoch != self.epoch:
            raise ValueError('设备已变化，请刷新 / Device changed, refresh')
        await self.revoke()
        if self.identity(ip) != original or epoch + 1 != self.epoch:
            raise ValueError('请重新确认 / Confirm again')
        if self.mesh:
            async with self.lock:
                if self.identity(ip)!=original or epoch+1!=self.epoch:raise ValueError('Refresh devices')
                await self.mesh.bind(ip,original[2],self.host_port)
                if epoch+1!=self.epoch:
                    await self.mesh.unbind();raise ValueError('Device changed')
                self.grant=original
            return
        self.grant = original
        self.watch = asyncio.create_task(self.monitor())

    async def monitor(self):
        while self.grant:
            await asyncio.sleep(12)
            await self.refresh()

    async def cleanup(self, app):
        if self.mesh:await self.mesh.stop(self)
        else:await self.revoke()

    async def check(self, request):
        # Local IP comes from the accepted socket, never Host or a forwarded header.
        peer = request.remote or ''
        sock = request.transport.get_extra_info('sockname') if request.transport else None
        epoch = self.epoch
        if (not self.grant or self.grant[1] != peer or not sock or self.grant[0][1] != sock[0]
                or request.path not in ('/ws','/file','/net/down','/net/up','/android-latest','/install/app.apk',
                                        '/ui/v1/manifest','/ui/v1/style','/ui/v1/labels','/ui/v1/tools')):
            raise web.HTTPForbidden(text='Private device not authorized')
        if request.path == '/ws':
            await self.refresh()
        if not self.grant or self.epoch != epoch or self.grant != self.identity(peer):
            raise web.HTTPForbidden(text='Private device changed')
        request[EPOCH] = epoch

    def valid(self, request):
        return self.grant is not None and request.get(EPOCH) == self.epoch
