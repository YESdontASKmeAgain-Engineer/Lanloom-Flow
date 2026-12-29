"""Per-connection video flow control for Tailscale. No Android protocol change."""
from collections import deque
from dataclasses import dataclass
import time


def is_idr(frame):
    # The host FLV parser normalizes every NAL to a four-byte Annex B prefix.
    at = frame.find(b'\0\0\0\1')
    while at >= 0 and at + 4 < len(frame):
        kind = frame[at + 4] & 31
        if kind in (1, 5):
            return kind == 5
        at = frame.find(b'\0\0\0\1', at + 5)
    return False


@dataclass(frozen=True)
class Picture:
    generation: object
    created: float
    data: bytes
    key: bool
    jpeg: bool


class Window:
    """Send only a short window ahead of the receiver, not the OS TCP buffer."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.pending = deque()
        self.serial = self.inflight = self.dropped = 0
        self.wait_idr = True
        self.budget = 6
        self.ceiling = 8
        self.rtt = None
        self.baseline = .12
        self.started = self.last_change = clock()
        self.floor = 4
        self.samples = deque(maxlen=720)
        self.pressure = deque(maxlen=96)
        self.acked = 0
        self.relay_since = None
        self.probe_after = 0.0
        self.measurement = None
        self.quality = 80
        self.delivery = deque(maxlen=720)
        self.next_send = 0.0
        self.emergency = False
        self.mode=0
        self.manual=15
        self.udp=False
        self.udp_sample=None
        self.tcp_measurement=None
        self.encoded=deque(maxlen=720)
        self.transmitted=deque(maxlen=720)
        self.received=None

    def configure(self,mode,manual):
        old=self.mode,self.manual
        self.mode=mode if type(mode) is int and mode in range(4) else 0
        self.manual=max(5,min(80,manual)) if type(manual) is int else 15
        return old!=(self.mode,self.manual)

    def rates(self):
        now=self.clock()
        def speed(samples):
            seq=samples.copy()
            while seq and now-seq[0][0]>4:seq.popleft()
            if len(seq)<2:return 0.
            return round((sum(size for _,size in seq)-seq[0][1])*8e-6/max(.25,now-seq[0][0]),2)
        return speed(self.encoded),speed(self.transmitted)

    def measure(self, result, quality):
        """A measurement belongs to this connection only. Never use reverse throughput."""
        down = result.get('down')
        route = result.get('route')
        if (route not in ('direct','relay') or result.get('initial') != route or
                type(down) not in (int,float) or not 0 < down <= 100000):
            return False
        idle, loaded = result.get('rtt'), result.get('loaded')
        extra = loaded-idle if loaded is not None and idle is not None else None
        noisy = (result.get('loss') or 0) >= 5 or (result.get('jitter') or 0) > 30
        reserve = .60 if noisy or (extra is not None and extra > 100) else .78 if extra is not None else .70
        # Reserve space for control, keyframes and short-lived arrival-rate changes.
        self.measurement = (self.clock()+120, route, max(.45,round(down*reserve,2)), down)
        self.tcp_measurement=self.measurement
        self.udp_sample=None
        self.udp=False
        self.rtt = None
        if idle is not None and 0 < idle <= 500:
            self.baseline = max(.025,min(.20,idle/1000))
        self.setup(quality, route=='relay')
        return True

    def measured_cap(self, relay):
        if self.measurement is not None:
            until, route, cap, _ = self.measurement
            if self.clock() >= until or route != ('relay' if relay else 'direct'):
                self.measurement = None
            else:
                return cap
        return None

    def rate_stats(self):
        now = self.clock()
        while self.delivery and now-self.delivery[0][0]>4:
            self.delivery.popleft()
        if len(self.delivery)<2:
            return 0.,0.
        span = max(.25, now-self.delivery[0][0])
        return (sum(p[1] for p in self.delivery)-self.delivery[0][1])*8e-6/span, (len(self.delivery)-1)/span

    def pace(self, size):
        # Space out bursts without blocking input or waiting a full RTT per picture.
        now = self.clock()
        delay = min(.024,max(0.,self.next_send-now))
        self.next_send = now+delay+min(.030,size*8e-6/(self.budget*1.15))
        return delay

    def setup(self, quality, relay):
        self.quality = quality
        self.floor, start, self.ceiling = ((4, 6, 8) if quality <= 60 else
                                           (6, 8, 14) if quality <= 80 else (7, 11, 18))
        cap = self.measured_cap(relay)
        self.emergency = False
        self.budget = 2 if relay else start
        if cap is not None:
            self.ceiling = (10 if quality <= 60 else 22 if quality <= 80 else 40)
            self.budget = min(self.ceiling, cap, 3 if relay else 28)
            self.budget = round(self.budget,2)
        if self.udp and not relay:
            self.ceiling=(40,50,80,self.manual)[self.mode]
            if self.mode==3:
                self.floor=min(5,self.manual);self.budget=self.manual
            elif cap is not None:
                self.budget=min(self.ceiling,cap,(15,18,25)[self.mode])
                self.floor=min(self.floor,self.budget)
            else:
                self.budget=(12,15,20)[self.mode]
        self.last_change = self.clock()
        self.relay_since = self.last_change if relay else None
        self.probe_after = self.last_change + 8
        self.reset_stream()

    def reset_stream(self):
        # Do not forget bytes already sitting in TCP on a screen/codec switch.
        self.wait_idr = True
        self.samples.clear()
        self.delivery.clear()
        self.received=None
        self.transmitted.clear()
        self.encoded.clear()
        self.next_send = 0.0
        self.pressure.clear()
        self.acked = 0
        self.started = self.clock()

    def restore_tcp_limit(self,relay=False):
        self.udp=False
        self.measurement=self.tcp_measurement
        self.setup(self.quality,relay)
        self.budget=min(self.budget,3 if relay else 6)

    def udp_capacity(self,result):
        if result.get('initial','direct')!='direct' or result.get('route','direct')!='direct':return False
        rate=result.get('udpRate');loss=result.get('burstLoss')
        if not rate or loss is None or not .1<=rate<=100.1 or not 0<=loss<=100:return
        self.udp_sample=(self.clock()+120,rate,loss)
        self.use_udp(False)
        return True

    def use_udp(self,relay):
        self.udp=True
        if not relay and self.udp_sample and self.clock()<self.udp_sample[0]:
            until,rate,loss=self.udp_sample
            # Single-flow TCP is not an upper bound on a datagram path.
            reserve=(.72,.78,.83,.78)[self.mode] if loss<3 else .62 if loss<8 else .52
            self.measurement=(until,'direct',max(.45,round(rate*reserve,2)),rate)
        elif not relay:self.measurement=None
        else:self.udp_sample=None
        self.setup(self.quality,relay)

    def age(self):
        return self.clock() - self.pending[0][1] if self.pending else 0.0

    def accept(self, item):
        now = self.clock()
        if not item.jpeg and self.wait_idr and not item.key:
            self.dropped += 1
            return False
        # RTT + a small jitter allowance, capped even on high latency relays.
        horizon = min(.32, max(.12, self.baseline + .075))
        # A full IDR can be several times the mean frame size. Reserve two
        # frame intervals on calibrated fast links; the age limit still applies.
        headroom = .035 if self.measurement and self.budget >= 6 else 0.
        cap = max(48000, int(self.budget * 125000 * (horizon + headroom)))
        congested = self.pending and (self.age() > horizon + .08 or len(self.pending) >= 20
                                      or self.inflight + len(item.data) > cap + 32000)
        # Always let one large IDR through on an empty link. Never split a frame.
        if now - item.created > .14 or congested:
            if not item.jpeg:
                self.wait_idr = True
            self.dropped += 1
            # A single blocked burst may contain many frames. Count the
            # episode, not every dropped frame, and let old episodes expire.
            if congested and (not self.pressure or now - self.pressure[-1] >= .35):
                self.pressure.append(now)
            return False
        if not item.jpeg:
            self.wait_idr = False
        return True

    def sent(self, size):
        self.serial += 1
        marker = b'LL' + self.serial.to_bytes(8, 'big')
        self.pending.append((marker, self.clock(), size))
        self.inflight += size
        return marker

    def pong(self, marker):
        if not self.pending or not any(p[0] == marker for p in self.pending):
            return
        now = self.clock()
        while self.pending:
            key, stamp, size = self.pending.popleft()
            self.inflight -= size
            if key == marker:
                break
        sample = max(.001, now - stamp)
        self.baseline = min(.20, sample, self.baseline + .0003)
        self.rtt = sample if self.rtt is None else .8*self.rtt + .2*sample
        self.acked += 1
        if stamp >= self.started:
            self.samples.append((now, sample))
            self.delivery.append((now,size))

    def adapt(self, relay, path_known=True):
        now = self.clock()
        had_sample = self.measurement is not None
        if not path_known or relay:
            self.udp_sample=None
            if not path_known:self.measurement=None
            if self.tcp_measurement and (not path_known or self.tcp_measurement[1]!='relay'):
                self.tcp_measurement=None
        cap = self.measured_cap(relay)
        if cap is None:
            if had_sample and self.budget < self.floor:
                # Expiry removes the cap; do not jump back to 7 Mbps in one step.
                self.emergency = True
                self.probe_after = now + 8
            if self.udp:
                self.ceiling=(40,50,80,self.manual)[self.mode]
                if had_sample:self.probe_after=now+12
            else:self.ceiling = 8 if self.quality <= 60 else 14 if self.quality <= 80 else 18
        if self.udp and not path_known:
            self.ceiling=3
        elif self.udp and self.mode==3 and not relay:
            cap=None
            self.ceiling=self.manual
        if not relay:
            self.relay_since = None
        elif self.relay_since is None:
            self.relay_since = now
        confirmed = self.relay_since is not None and now - self.relay_since >= 3
        while self.samples and self.samples[0][0] < now - 6:
            self.samples.popleft()
        while self.pressure and self.pressure[0] < now - 6:
            self.pressure.popleft()
        if (now - self.started < 3 or now - self.last_change < 3 or self.age() > .65
                or not self.samples or now - self.samples[-1][0] > .9):
            return False
        short = [(t, s) for t, s in self.samples if t >= now - 3.5]
        if not short:
            return False
        span = short[-1][0] - short[0][0]
        slow = sum(s > max(.24, self.baseline + .13) for _, s in short)
        episodes = sum(t >= now - 3.5 for t in self.pressure)
        sustained = span >= 1.8 and ((len(short) >= 6 and slow >= len(short)*.40)
                                      or (episodes >= 4 and self.rtt > .17))
        # A high image-quality preference must not force an unusable minimum.
        # Require repeated stalls AND slow acknowledgements before bypassing
        # the ordinary floor without a measured sample. Idle desktops don't count.
        hard = span >= 1.6 and episodes >= 3 and slow >= 3 and self.rtt > .30
        if hard:
            self.emergency = True
        floor = 1.5 if confirmed else self.floor
        limit = min(3, self.ceiling) if confirmed else self.ceiling
        if cap is not None:
            limit = min(limit,cap)
            floor = min(floor, max(.45, round(limit*.55,2)),limit)
        if self.emergency:
            floor = min(floor,1.0)
        value = self.budget
        if value > limit:
            value = limit
        elif (hard or sustained) and value > floor:
            value = max(floor, round(value * (.68 if hard else .84), 2))
        elif (not relay and value < floor and span >= 2 and self.rtt < .18
              and not self.emergency and not self.pressure):
            value = min(floor, round(value * 2,2) if value >= 3 else round(value * 1.4,2))
        elif (not relay and now >= self.probe_after and len(self.samples) >= 40
              and (not self.udp or self.rates()[0]>=value*.68 or self.mode==3)
              and self.samples[-1][0] - self.samples[0][0] >= 4
              and self.rtt < .16 and self.age() < .18 and len(self.pressure) <= 2
              and sum(s > .21 for _, s in self.samples) <= .10*len(self.samples)):
            value = min(limit, max(floor, round(value * 1.4, 1)))
        if value == self.budget:
            return False
        # Limited probing: a failed upshift should not cause frequent decoder restarts.
        self.probe_after = now + (20 if value < self.budget and now-self.last_change < 7
                                  and self.budget > 8 else 8 if value < self.budget else 14)
        self.budget = value
        self.last_change = now
        self.reset_stream()
        return True
