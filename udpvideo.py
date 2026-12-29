"""Paired video only. Encrypted routing and node identity are provided by Tailscale.
One private ephemeral socket per streaming session, never a user-supplied destination.
"""
import asyncio
import secrets
import socket
import struct
import time
from collections import OrderedDict

HEADER=struct.Struct('!16sIIBHHI')
CHUNK=1100
MAX=2*1024*1024

class VideoPath(asyncio.DatagramProtocol):
    def __init__(self,peer,valid,flow):
        self.peer,self.valid,self.flow=peer,valid,flow
        self.token=secrets.token_bytes(16)
        self.challenge=secrets.token_bytes(16)
        self.ready=asyncio.Event()
        self.configured=asyncio.Event()
        self.resync=False
        self.endpoint=self.candidate=self.transport=self.sock=None
        self.cache=OrderedDict()
        self.epoch=self.seq=0
        self.failed=False
        self.started=self.last=self.requested=0.
        self.cached=0
        self.feedback=0
        self.losses=0

    bridge=None
    mapped=0
    bridge_port=0
    async def open(self,local,queue):
        try:
            self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
            self.sock.setblocking(False)
            self.sock.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,256*1024)
            self.sock.bind((local,0))
            self.transport,_=await asyncio.get_running_loop().create_datagram_endpoint(lambda:self,sock=self.sock)
            port=self.sock.getsockname()[1]
            if self.bridge:
                self.mapped=port;port=30000+secrets.randbelow(31000)
                self.bridge_port=await self.bridge.map(self.peer,self.mapped,port)
            await queue.put(dict(t='videoOffer',port=port,ticket=self.token.hex()))
            await asyncio.wait_for(self.ready.wait(),1.35)
            return self.valid() and not self.failed
        except (OSError,ValueError,asyncio.TimeoutError):
            return False

    def close(self):
        if self.bridge and self.mapped:self.bridge.release(self.mapped);self.mapped=0
        self.failed=True
        self.configured.set()
        self.cache.clear();self.cached=0
        if self.transport:self.transport.close()
        elif self.sock:self.sock.close()

    def reset(self):
        self.cache.clear();self.cached=0
        self.resync=False;self.losses=0;self.requested=0
        self.configured.clear()
        self.epoch+=1;self.seq=0;self.started=self.last=time.monotonic();self.feedback=0
        self.flow.pending.clear();self.flow.inflight=0
        self.flow.reset_stream()

    def datagram_received(self,data,addr):
        if self.bridge:
            if addr!=('127.0.0.1',self.bridge_port):return
        elif addr[0]!=self.peer:return
        if (self.failed or not self.valid() or len(data)<17
                or not secrets.compare_digest(data[:16],self.token)):return
        kind=data[16:17]
        if self.endpoint is None:
            if kind==b'H' and len(data)==33 and self.candidate in (None,addr):
                self.candidate=addr
                self.transport.sendto(self.token+b'C'+self.challenge,addr)
            elif kind==b'R' and addr==self.candidate and secrets.compare_digest(data[17:],self.challenge):
                self.endpoint=addr;self.ready.set()
            return
        if addr!=self.endpoint or len(data)<25 or len(data)>89:return
        epoch,seq=struct.unpack_from('!II',data,17)
        if epoch!=self.epoch:return
        now=time.monotonic()
        if kind==b'S' and seq==0:
            self.configured.set();return
        if kind==b'K' and now-self.requested>.25:
            if now-self.requested>3:self.losses=0
            self.requested=now;self.flow.wait_idr=True;self.losses+=1
            if self.losses>=3:self.resync=True
            if not self.flow.pressure or now-self.flow.pressure[-1]>.35:self.flow.pressure.append(now)
            return
        entry=self.cache.get(seq)
        if not entry:return
        stamp,marker,packets,resent,size=entry
        if kind==b'A' and len(data)==25 and seq>self.feedback:
            self.feedback=seq;self.last=now
            self.flow.pong(marker)
        elif kind in (b'N',b'F') and now-stamp<.24 and len(data)%2==1:
            indexes=range(min(32,len(packets))) if kind==b'F' else (v for v, in struct.iter_unpack('!H',data[25:]))
            for i in indexes:
                if i<len(packets) and i not in resent and len(resent)<48:
                    resent.add(i)
                    try:self.sock.sendto(packets[i],addr)
                    except OSError:break

    def stalled(self):
        return self.failed or (self.seq and time.monotonic()-self.last>1.6)

    async def send(self,item):
        if self.failed or not self.valid() or not self.endpoint or not self.configured.is_set():return
        n=len(item.data)
        if n>MAX or not n:
            self.failed=True;return
        now=time.monotonic()
        while self.cache and (len(self.cache)>=32 or self.cached+n>5*1024*1024 or now-next(iter(self.cache.values()))[0]>.35):
            self.cached-=self.cache.popitem(last=False)[1][-1]
        self.seq+=1
        count=(n+CHUNK-1)//CHUNK
        packets=[HEADER.pack(self.token,self.epoch,self.seq,int(item.key),i,count,n)+item.data[i*CHUNK:(i+1)*CHUNK] for i in range(count)]
        self.cache[self.seq]=(now,self.flow.sent(n),packets,set(),n);self.cached+=n
        try:
            for i,pkt in enumerate(packets):
                if i and i%12==0:
                    await asyncio.sleep(0)
                    if item.generation.is_set() or self.failed or not self.valid():return
                self.sock.sendto(pkt,self.endpoint)
            self.flow.transmitted.append((time.monotonic(),n))
        except OSError:
            self.failed=True
