"""Short-lived, single-peer link test. All control messages require a paired WebSocket."""
import asyncio
import math
import secrets
import socket
import time
from aiohttp import web

LIMIT = 16 * 1024 * 1024
COUNT = 40


class Echo(asyncio.DatagramProtocol):
    def __init__(self, owner):
        self.owner = owner
        self.seen = set()

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, packet, endpoint):
        o = self.owner
        peer=o.peer
        if getattr(o,'bridge_port',0) and isinstance(o.bridge_port,int):
            if endpoint!=('127.0.0.1',o.bridge_port):return
            peer='127.0.0.1'
        if (len(packet)==49 and o.phase=='down' and o.valid() and endpoint[0]==peer
                and packet[:32]==o.token.encode('ascii') and 'burst' not in o.used
                and getattr(self,'challenge',None)==(endpoint,packet[32:48])):
            level=packet[48]
            if level!=len(o.trials) or level>=4 or getattr(self,'busy',False):return
            self.busy=True
            job=asyncio.create_task(self.burst(endpoint,packet[:32],level))
            o.jobs.add(job);job.add_done_callback(o.jobs.discard)
            return
        if (len(packet)==48 and o.phase=='down' and o.valid() and endpoint[0]==peer
                and packet[:32]==o.token.encode('ascii') and 'burst' not in o.used and not o.trials and not getattr(self,'busy',False)):
            # Validate the return endpoint before any larger transmission.
            if packet[32:]==bytes(16) and 'challenge' not in o.used:
                o.used.add('challenge')
                self.challenge=(endpoint,secrets.token_bytes(16))
                self.transport.sendto(packet[:32]+self.challenge[1],endpoint)
            elif getattr(self,'challenge',None)==(endpoint,packet[32:]) and not o.trials:
                o.used.add('burst')
                job=asyncio.create_task(self.burst(endpoint,packet[:32]))
                o.jobs.add(job);job.add_done_callback(o.jobs.discard)
            return
        if (o.phase not in ('udp','down') or not o.valid() or endpoint[0] != peer or len(packet) != 96
                or packet[:32] != o.token.encode('ascii') or packet[32] >= COUNT*2
                or (packet[32] >= COUNT) != (o.phase == 'down') or packet[32] in self.seen):
            return
        self.seen.add(packet[32])
        self.transport.sendto(packet, endpoint)


    async def burst(self,endpoint,prefix,level=None):
        o=self.owner
        legacy=level is None
        duration=1.6 if legacy else 1.2
        mbps=24 if legacy else (12,24,50,100)[level]
        pps=mbps*125000/1100
        limit=int(pps*duration)
        tag=0 if legacy else (level+1)<<24
        start=time.monotonic();seq=0
        payload=secrets.token_bytes(1064)
        try:
            while o.valid() and o.phase=='down' and o.token.encode('ascii')==prefix:
                elapsed=time.monotonic()-start
                if elapsed>=duration or seq>=limit:break
                for _ in range(min(208,limit-seq,int(elapsed*pps)+1-seq)):
                    try:o.sock.sendto(prefix+(tag+seq).to_bytes(4,'big')+payload,endpoint)
                    except BlockingIOError:break
                    seq+=1
                await asyncio.sleep(.002)
            if not o.valid() or o.token.encode('ascii')!=prefix:return
            if legacy:o.offered=seq
            else:
                o.trials.append(seq)
                for _ in range(2):o.sock.sendto(prefix+(tag+seq).to_bytes(4,'big'),endpoint)
        except (OSError,RuntimeError):
            pass
        finally:self.busy=False


class LinkTest:
    def __init__(self):
        self.devices = {}
        self.owner = self.timer = self.udp = None
        self.phase = 'idle'
        self.result = None
        self.token = ''
        self.jobs = set()
        self.last = -100.0
        self.serial = 0
        self.rates = {}

    def add(self, ws, request, queue, route, valid):
        if ws not in self.devices:
            self.devices[ws] = (secrets.token_hex(6), request, queue, route, valid)

    def remove(self, ws):
        if self.owner is ws:
            self.finish('disconnected')
        self.devices.pop(ws, None)
        self.rates.pop(ws,None)

    def view(self):
        return {'phase':self.phase,'serial':self.serial,'result':self.result,
                'devices':[{'id':k,'ip':r.remote,'route':route(),'stream':self.rates.get(ws)}
                           for ws,(k,r,_,route,ok) in self.devices.items() if ok()],
                'active':self.devices[self.owner][0] if self.owner else ''}

    def valid(self):
        return self.owner in self.devices and self.devices[self.owner][4]() and not self.owner.closed

    def send(self, phase, **props):
        if self.owner in self.devices:
            queue = self.devices[self.owner][2]
            packet = dict(t='net',phase=phase,id=self.serial,**props)
            try:
                queue.put_nowait(packet)
            except asyncio.QueueFull:
                asyncio.create_task(self._defer(queue, packet))

    async def _defer(self, queue, packet):
        try:
            await asyncio.wait_for(queue.put(packet), 2)
        except asyncio.TimeoutError:
            pass

    def start(self, device):
        if self.owner is not None or time.monotonic()-self.last < 2:
            raise ValueError('测速中或刚结束，请稍后再试 / Busy, retry shortly')
        ws = next((w for w,d in self.devices.items() if d[0]==device and not w.closed and d[4]()),None)
        if ws is None:
            raise ValueError('请先连接新版 Android / Connect the updated Android app first')
        _, req, _, route, _ = self.devices[ws]
        from meshhost import BRIDGE
        self.bridge=req.get(BRIDGE);self.bridge_port=0;self.mapped=0
        self.local = req.transport.get_extra_info('sockname')[0]
        self.peer = req.remote
        self.serial += 1
        self.last = time.monotonic()
        self.owner = ws
        self.phase = 'prepare'
        self.result = None
        self.token = secrets.token_hex(16)
        self.used = set()
        self.up = None
        self.down_bytes = self.offered = 0
        self.trials=[]
        self.route = route()
        self.label = self.peer
        self.timer = asyncio.get_running_loop().call_later(32,self.finish,'timeout')
        self.send('prepare',route=self.route)

    async def ready(self, ws, ticket):
        if self.owner is not ws or self.phase!='prepare' or self.serial!=ticket or not self.valid():
            return
        port = 0
        sock = socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        try:
            sock.setblocking(False)
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,256*1024)
            sock.bind((self.local,0 if self.bridge else self.devices[ws][1].transport.get_extra_info('sockname')[1]))
            if self.bridge:
                self.mapped=sock.getsockname()[1]
                self.bridge_port=await self.bridge.map(self.peer,self.mapped,8765)
            transport,_ = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda:Echo(self),sock=sock)
            self.sock=sock
            if self.owner is not ws or self.serial!=ticket:
                transport.close()
                return
            self.udp = transport
            port = 8765 if self.bridge else transport.get_extra_info('sockname')[1]
        except (OSError,ValueError):
            sock.close()  # TCP measurements still work when UDP is unavailable.
        if self.owner is not ws or self.serial!=ticket:
            return
        self.phase = 'udp'
        self.send('udp',port=port,token=self.token,route=self.route,extended=True,ladder=1)

    def finish(self, state, result=None):
        if self.owner is None:
            return
        if self.timer:
            self.timer.cancel()
        if self.bridge and self.mapped:
            self.bridge.release(self.mapped);self.mapped=0
        if self.udp:
            self.udp.close()
            self.udp = None
        for task in tuple(self.jobs):
            task.cancel()
        self.jobs.clear()
        self.phase = state
        self.result = result
        self.send(state,result=result)
        self.owner = None
        self.token = ''
        self.last = time.monotonic()

    def complete(self, data):
        def num(key, maximum):
            x = data.get(key)
            return round(x,2) if type(x) in (int,float) and 0 <= x <= maximum and math.isfinite(x) else None
        received = data.get('received')
        if type(received) is not int or received not in range(COUNT+1):
            received = 0
        down = num('down',100000)
        route = self.devices[self.owner][3]()
        result = dict(peer=self.label,down=down,up=self.up,received=received,total=COUNT,
                      rtt=num('rtt',60000) if received else None,
                      loaded=num('loaded',60000) if received else None,
                      jitter=num('jitter',60000) if received>1 else None,
                      loss=round((COUNT-received)*100/COUNT,1) if received else None,
                      route=route,initial=self.route,at=time.strftime('%H:%M:%S'))
        burst=data.get('burstCount')
        ok=type(burst) is int and 0<burst<=self.offered
        result.update(extended='lane0' in self.used or 'burst' in self.used,
                      multi=num('multi',100000) if all('lane'+str(i) in self.used for i in range(4)) else None,
                      offered=round(self.offered*1100*8e-6/1.6,2) if self.offered else None,
                      udpRate=round(burst*1100*8e-6/1.6,2) if ok else None,
                      burstLoss=round(100*(1-burst/self.offered),2) if ok else None)
        counts=data.get('trials');trials=[]
        if isinstance(counts,list):
            for target,sent,got in zip((12,24,50,100),self.trials,counts):
                if type(got) is not int or not 0<=got<=sent or not sent:break
                trials.append(dict(tier=target,offered=round(sent*8800/1.2e6,2),
                                   udpRate=round(got*8800/1.2e6,2),burstLoss=round(100*(1-got/sent),2)))
                if got<sent*.97:break
        result['trials']=trials
        if trials:
            # A failed higher step must not overwrite the last usable step.
            usable=[t for t in trials if t['burstLoss']<=3]
            best=max(usable or trials[:1],key=lambda t:t['udpRate'])
            if best['udpRate']>0:result.update(best)
            result['extended']=True
        self.finish('done' if down is not None and self.up is not None and received>1 else 'partial',result)

    async def http(self, request):
        part = request.match_info['part']
        supplied = request.headers.get('X-Lanloom-Test','')
        from meshhost import BRIDGE
        if (not self.valid() or request.get(BRIDGE) is not self.bridge or self.phase not in ('udp','down','up') or request.remote != self.peer
                or request.transport.get_extra_info('sockname')[0]!=self.local or not self.token
                or not supplied.isascii() or not secrets.compare_digest(self.token,supplied)):
            raise web.HTTPForbidden()
        if part not in ('down','up') or request.method != ('GET' if part=='down' else 'POST'):
            raise web.HTTPNotFound()
        lane=request.headers.get('X-Lanloom-Lane')
        if lane is not None and (lane not in ('0','1','2','3') or part!='down' or 'down' not in self.used):
            raise web.HTTPConflict()
        key=part if lane is None else 'lane'+lane
        if key in self.used or (part=='down' and 'up' in self.used):
            raise web.HTTPConflict()
        self.used.add(key)
        self.phase = part
        if lane is None:self.send(part)
        job = asyncio.current_task()
        self.jobs.add(job)
        try:
            async with asyncio.timeout(8):
                if part == 'down':
                    response=web.StreamResponse(headers={'Cache-Control':'no-store','Content-Type':'application/octet-stream'})
                    await response.prepare(request)
                    chunk = secrets.token_bytes(32768)
                    deadline=time.monotonic()+(2.5 if lane is not None else 3)
                    for _ in range((LIMIT//4 if lane is not None else LIMIT)//len(chunk)):
                        if time.monotonic()>=deadline or not self.valid():break
                        await response.write(chunk)
                        if lane is None:self.down_bytes += len(chunk)
                        await asyncio.sleep(0)
                    await response.write_eof()
                    return response
                if request.headers.get('Content-Encoding','identity')!='identity':
                    raise web.HTTPBadRequest()
                total=first=0
                started=last=None
                async for chunk in request.content.iter_chunked(32768):
                    if not self.valid():raise web.HTTPForbidden()
                    total+=len(chunk)
                    if total>LIMIT:raise web.HTTPRequestEntityTooLarge(max_size=LIMIT,actual_size=total)
                    last=time.monotonic()
                    if started is None:started,first=last,total
                if started is not None and last>started and total>first:
                    self.up=round((total-first)*8e-6/(last-started),2)
                return web.json_response({'accepted':total},headers={'Cache-Control':'no-store'})
        except TimeoutError:
            raise web.HTTPRequestTimeout()
        finally:
            self.jobs.discard(job)
