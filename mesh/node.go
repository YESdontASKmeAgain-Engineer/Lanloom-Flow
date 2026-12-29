package main

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/netip"
	"net/url"
	"os"
	"strconv"
	"sync"
	"tailscale.com/ipn/ipnstate"
	"tailscale.com/tsnet"
	"tailscale.com/types/logger"
	"time"
)

type request struct {
	Op, Dir, Peer, ID, Key, Default string
	Port, Local                     int
	Interfaces                      []iface
}
type iface struct {
	Name       string
	Index, MTU int
	Addresses  []string
}
type reply map[string]any
type peer struct {
	ID, HostName   string
	UserID         uint64
	TailscaleIPs   []string
	Active, Online bool
	CurAddr, Relay string
}
type node struct {
	s                          *tsnet.Server
	mobile                     bool
	mu                         sync.RWMutex
	peers                      map[string]peer
	local, selected, id, token string
	generation                 uint64
	listener                   net.Listener
	pipes                      map[int]io.Closer
	cancel                     context.CancelFunc
	ctx                        context.Context
}

var current *node
var serial sync.Mutex
var pool = netip.MustParsePrefix("100.64.0.0/10")

func ip(p *ipnstate.PeerStatus) string {
	if p != nil {
		for _, a := range p.TailscaleIPs {
			if pool.Contains(a) {
				return a.String()
			}
		}
	}
	return ""
}
func details(p *ipnstate.PeerStatus) peer {
	r := peer{ID: string(p.ID), HostName: p.HostName, UserID: uint64(p.UserID), TailscaleIPs: []string{ip(p)}, Active: p.Active, Online: p.Online}
	if p.CurAddr != "" {
		r.CurAddr = "direct"
	} else if p.Relay != "" || p.PeerRelay != "" {
		r.Relay = "relay"
	}
	return r
}
func loginURL(raw string) bool {
	u, e := url.Parse(raw)
	return e == nil && u.Scheme == "https" && u.User == nil && (u.Host == "login.tailscale.com" || u.Host == "controlplane.tailscale.com")
}
func (n *node) status() reply {
	lc, err := n.s.LocalClient()
	if err != nil {
		return reply{"error": "engine"}
	}
	ctx, stop := context.WithTimeout(context.Background(), 4*time.Second)
	defer stop()
	st, err := lc.Status(ctx)
	if err != nil {
		return reply{"error": "offline"}
	}
	peers := map[string]peer{}
	out := reply{"BackendState": st.BackendState, "Peer": peers}
	if loginURL(st.AuthURL) && st.BackendState != "Running" {
		out["login"] = st.AuthURL
	}
	local := ""
	if st.BackendState == "Running" && st.Self != nil && st.Self.UserID != 0 && !st.Self.IsTagged() && !st.Self.Expired {
		local = ip(st.Self)
		out["Self"] = details(st.Self)
		for _, p := range st.Peer {
			a := ip(p)
			if a != "" && p.ID != "" && p.ID != st.Self.ID && p.UserID == st.Self.UserID && !p.Expired && !p.IsTagged() {
				peers[a] = details(p)
			}
		}
	}
	n.mu.Lock()
	defer n.mu.Unlock()
	if n.selected != "" && (local != n.local || peers[n.selected].ID != n.id) {
		n.clear()
	}
	n.peers = peers
	n.local = local
	return out
}
func (n *node) clear() {
	n.generation++
	n.selected = ""
	n.id = ""
	n.token = ""
	if n.cancel != nil {
		n.cancel()
	}
	if n.listener != nil {
		n.listener.Close()
		n.listener = nil
	}
	for _, v := range n.pipes {
		v.Close()
	}
	n.pipes = map[int]io.Closer{}
}
func (n *node) allowed(gen uint64, ip string) bool {
	n.mu.RLock()
	defer n.mu.RUnlock()
	return n.generation == gen && n.selected != "" && ip == n.selected && n.id != "" && n.peers[ip].ID == n.id
}
func validPort(p int) bool               { return p >= 1024 && p <= 65535 }
func endpoint(host string, p int) string { return net.JoinHostPort(host, strconv.Itoa(p)) }
func peerIP(s string) string             { h, _, _ := net.SplitHostPort(s); return h }
func permitted(r *http.Request) bool {
	if r.URL.IsAbs() || r.URL.RawPath != "" || r.Header.Get("Origin") != "" {
		return false
	}
	switch r.URL.Path {
	case "/ws":
		return r.Method == "GET" && r.Header.Get("Sec-WebSocket-Key") != ""
	case "/file", "/net/up":
		return r.Method == "POST"
	case "/net/down", "/android-latest", "/install/app.apk", "/ui/v1/manifest", "/ui/v1/style", "/ui/v1/labels", "/ui/v1/tools":
		return r.Method == "GET"
	}
	return false
}
func (n *node) bind(q request) reply {
	if n.status()["BackendState"] != "Running" {
		return reply{"error": "offline"}
	}
	n.mu.Lock()
	defer n.mu.Unlock()
	if q.ID == "" || n.peers[q.Peer].ID != q.ID || n.local == "" || q.Port != 8765 {
		return reply{"error": "identity"}
	}
	if !n.mobile && (!validPort(q.Local) || len(q.Key) != 64) {
		return reply{"error": "local"}
	}
	n.clear()
	n.selected = q.Peer
	n.id = q.ID
	n.ctx, n.cancel = context.WithCancel(context.Background())
	gen, ctx := n.generation, n.ctx
	var ln net.Listener
	var err error
	if n.mobile {
		ln, err = net.Listen("tcp4", "127.0.0.1:0")
	} else {
		ln, err = n.s.Listen("tcp", endpoint(n.local, q.Port))
	}
	if err != nil {
		n.clear()
		return reply{"error": "listen"}
	}
	n.listener = ln
	key := make([]byte, 32)
	rand.Read(key)
	n.token = hex.EncodeToString(key)
	token := n.token
	dest := endpoint("127.0.0.1", q.Local)
	if n.mobile {
		dest = endpoint(q.Peer, q.Port)
	}
	tr := &http.Transport{DisableCompression: true, DisableKeepAlives: true, ResponseHeaderTimeout: 35 * time.Second}
	tr.DialContext = func(c context.Context, network, address string) (net.Conn, error) {
		if address != dest || !n.allowed(gen, q.Peer) {
			return nil, errors.New("closed")
		}
		c, cancel := context.WithTimeout(c, 10*time.Second)
		defer cancel()
		if n.mobile {
			return n.s.Dial(c, "tcp", dest)
		}
		return (&net.Dialer{}).DialContext(c, "tcp4", dest)
	}
	proxy := &httputil.ReverseProxy{Transport: tr, FlushInterval: -1, ErrorLog: log.New(io.Discard, "", 0), Rewrite: func(p *httputil.ProxyRequest) {
		p.SetURL(&url.URL{Scheme: "http", Host: dest})
		p.Out.Host = dest
		for _, k := range []string{"X-Lanloom-Local", "X-Lanloom-Mesh", "X-Lanloom-Node", "X-Lanloom-Host-Token", "Cookie", "Authorization"} {
			p.Out.Header.Del(k)
		}
		if !n.mobile {
			p.Out.Header.Set("X-Lanloom-Mesh", q.Key)
			p.Out.Header.Set("X-Lanloom-Node", q.Peer)
		}
	}}
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		addr := peerIP(r.RemoteAddr)
		if n.mobile {
			if addr != "127.0.0.1" || subtle.ConstantTimeCompare([]byte(r.Header.Get("X-Lanloom-Local")), []byte(token)) != 1 {
				http.Error(w, "closed", 403)
				return
			}
			addr = q.Peer
		}
		if !n.allowed(gen, addr) || !permitted(r) {
			http.Error(w, "closed", 403)
			return
		}
		c, stop := context.WithCancel(r.Context())
		defer stop()
		end := context.AfterFunc(ctx, stop)
		defer end()
		proxy.ServeHTTP(w, r.WithContext(c))
	})
	srv := &http.Server{Handler: h, ReadHeaderTimeout: 8 * time.Second, MaxHeaderBytes: 32768, ErrorLog: log.New(io.Discard, "", 0)}
	go srv.Serve(ln)
	go func() { <-ctx.Done(); srv.Close(); tr.CloseIdleConnections() }()
	_, p, _ := net.SplitHostPort(ln.Addr().String())
	port, _ := strconv.Atoi(p)
	out := reply{"port": port}
	if n.mobile {
		out["key"] = token
	}
	return out
}
func (n *node) packet(q request) reply {
	n.mu.Lock()
	defer n.mu.Unlock()
	if n.selected == "" || q.Peer != n.selected || !validPort(q.Local) || !validPort(q.Port) || len(n.pipes) >= 12 {
		return reply{"error": "udp"}
	}
	if n.mobile && q.Port != 8765 && (q.Port < 30000 || q.Port > 60999) {
		return reply{"error": "port"}
	}
	if old := n.pipes[q.Local]; old != nil {
		old.Close()
		delete(n.pipes, q.Local)
	}
	source := &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: q.Local}
	sock, e := net.DialUDP("udp4", nil, source)
	if e != nil {
		return reply{"error": "loopback"}
	}
	sock.SetReadBuffer(2097152)
	sock.SetWriteBuffer(2097152)
	remote := n.selected
	gen := n.generation
	var pc net.PacketConn
	if n.mobile {
		pc, e = n.s.ListenPacket("udp", endpoint(n.local, 0))
	} else {
		pc, e = n.s.ListenPacket("udp", endpoint(n.local, q.Port))
	}
	if e != nil {
		sock.Close()
		return reply{"error": "datagram"}
	}
	c := &pipe{sock: sock, pc: pc}
	n.pipes[q.Local] = c
	var dst *net.UDPAddr
	if n.mobile {
		dst = &net.UDPAddr{IP: net.ParseIP(remote), Port: q.Port}
	}
	go c.run(n, gen, remote, dst, q.Local)
	return reply{"port": sock.LocalAddr().(*net.UDPAddr).Port}
}

type pipe struct {
	sock *net.UDPConn
	pc   net.PacketConn
	once sync.Once
}

func (p *pipe) Close() error { p.once.Do(func() { p.sock.Close(); p.pc.Close() }); return nil }
func (p *pipe) run(n *node, gen uint64, peer string, dst *net.UDPAddr, id int) {
	defer func() {
		p.Close()
		n.mu.Lock()
		if n.pipes[id] == p {
			delete(n.pipes, id)
		}
		n.mu.Unlock()
	}()
	var mu sync.Mutex
	go func() {
		defer p.Close()
		buf := make([]byte, 1500)
		for {
			p.sock.SetReadDeadline(time.Now().Add(45 * time.Second))
			l, e := p.sock.Read(buf)
			if e != nil || !n.allowed(gen, peer) {
				return
			}
			mu.Lock()
			a := dst
			mu.Unlock()
			if a != nil && l <= 1280 {
				if _, e = p.pc.WriteTo(buf[:l], a); e != nil {
					return
				}
			}
		}
	}()
	b := make([]byte, 1500)
	for {
		p.pc.SetReadDeadline(time.Now().Add(45 * time.Second))
		l, a, e := p.pc.ReadFrom(b)
		if e != nil || !n.allowed(gen, peer) {
			return
		}
		if peerIP(a.String()) != peer || l > 1280 {
			continue
		}
		ap, e := net.ResolveUDPAddr("udp4", a.String())
		if e != nil {
			continue
		}
		mu.Lock()
		if !n.mobile {
			dst = ap
		}
		ok := dst != nil && dst.Port == ap.Port
		mu.Unlock()
		if ok {
			if _, e = p.sock.Write(b[:l]); e != nil {
				return
			}
		}
	}
}
func command(q request, mobile bool) reply {
	serial.Lock()
	defer serial.Unlock()
	if q.Op == "version" {
		return reply{"engine": "tsnet", "protocol": 1}
	}
	if q.Op == "start" && current == nil {
		os.Setenv("TS_NO_LOGS_NO_SUPPORT", "true")
		if q.Dir == "" || os.MkdirAll(q.Dir, 0700) != nil {
			return reply{"error": "storage"}
		}
		name := "lanloom-pc"
		if mobile {
			name = "lanloom-mobile"
		}
		s := &tsnet.Server{Dir: q.Dir, Hostname: name, Logf: logger.Discard, UserLogf: logger.Discard}
		if s.Start() != nil {
			return reply{"error": "start"}
		}
		current = &node{s: s, mobile: mobile, pipes: map[int]io.Closer{}}
	}
	n := current
	if n == nil {
		return reply{"error": "off"}
	}
	switch q.Op {
	case "start", "status":
		return n.status()
	case "bind":
		return n.bind(q)
	case "udp":
		return n.packet(q)
	case "unmap":
		n.mu.Lock()
		if p := n.pipes[q.Local]; p != nil {
			p.Close()
			delete(n.pipes, q.Local)
		}
		n.mu.Unlock()
	case "unbind":
		n.mu.Lock()
		n.clear()
		n.mu.Unlock()
	case "stop", "logout":
		n.mu.Lock()
		n.clear()
		n.mu.Unlock()
		if q.Op == "logout" {
			lc, e := n.s.LocalClient()
			c, cancel := context.WithTimeout(context.Background(), 6*time.Second)
			defer cancel()
			if e != nil || lc.Logout(c) != nil {
				return reply{"error": "logout"}
			}
		}
		n.s.Close()
		current = nil
	default:
		return reply{"error": "operation"}
	}
	return reply{"ok": true}
}
func handle(raw []byte, mobile bool) []byte {
	var q request
	if json.Unmarshal(raw, &q) != nil {
		return []byte(`{"error":"invalid"}`)
	}
	if mobile {
		platformNetwork(q)
	}
	r, _ := json.Marshal(command(q, mobile))
	return r
}
