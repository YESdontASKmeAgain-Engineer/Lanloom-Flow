package main

import (
	"context"
	"github.com/coder/websocket"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"tailscale.com/net/netns"
	"tailscale.com/tailcfg"
	"tailscale.com/tsnet"
	"tailscale.com/tstest/integration"
	"tailscale.com/tstest/integration/testcontrol"
	"tailscale.com/types/logger"
	"testing"
	"time"
)

func TestLocalNodes(t *testing.T) {
	netns.SetEnabled(false)
	defer netns.SetEnabled(true)
	ctrl := &testcontrol.Server{AllNodesSameUser: true, DERPMap: integration.RunDERPAndSTUN(t, logger.Discard, "127.0.0.1"), MagicDNSDomain: "lanloom.test.ts.net", DNSConfig: &tailcfg.DNSConfig{Proxied: true}, Logf: logger.Discard}
	ctrl.HTTPTestServer = httptest.NewUnstartedServer(ctrl)
	ctrl.HTTPTestServer.Start()
	defer ctrl.HTTPTestServer.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 35*time.Second)
	defer cancel()
	makeNode := func(name string, mobile bool) *node {
		s := &tsnet.Server{Dir: t.TempDir(), Hostname: name, ControlURL: ctrl.HTTPTestServer.URL, Ephemeral: true, UserLogf: logger.Discard, Logf: logger.Discard}
		if _, e := s.Up(ctx); e != nil {
			t.Fatal(e)
		}
		return &node{mobile: mobile, s: s, pipes: map[int]io.Closer{}}
	}
	pc := makeNode("lanloom-pc", false)
	defer pc.s.Close()
	mobile := makeNode("lanloom-mobile", true)
	defer mobile.s.Close()
	tick := time.NewTicker(100 * time.Millisecond)
	defer tick.Stop()
	for {
		pc.status()
		mobile.status()
		if len(pc.peers) == 1 && len(mobile.peers) == 1 {
			break
		}
		select {
		case <-ctx.Done():
			t.Fatalf("peer identities %d %d", len(pc.peers), len(mobile.peers))
		case <-tick.C:
		}
	}
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Lanloom-Mesh") != strings.Repeat("x", 64) || r.Header.Get("X-Lanloom-Node") != mobile.local || r.Header.Get("X-Lanloom-Local") != "" {
			http.Error(w, "denied", 403)
			return
		}
		if r.URL.Path == "/ws" {
			c, e := websocket.Accept(w, r, nil)
			if e != nil {
				return
			}
			defer c.CloseNow()
			kind, p, e := c.Read(ctx)
			if e == nil {
				c.Write(ctx, kind, p)
				c.Read(ctx)
			}
			return
		}
		io.WriteString(w, "paired")
	}))
	defer backend.Close()
	port := backend.Listener.Addr().(*net.TCPAddr).Port
	a := request{Peer: mobile.local, ID: pc.peers[mobile.local].ID, Port: 8765, Local: port, Key: strings.Repeat("x", 64)}
	if pc.bind(request{Peer: mobile.local, ID: "wrong", Port: 8765, Local: port, Key: a.Key})["error"] == nil {
		t.Fatal("accepted wrong identity")
	}
	if v := pc.bind(a); v["error"] != nil {
		t.Fatal(v)
	}
	b := mobile.bind(request{Peer: pc.local, ID: mobile.peers[pc.local].ID, Port: 8765})
	if b["error"] != nil {
		t.Fatal(b)
	}
	client := &http.Client{Timeout: 12 * time.Second, Transport: &http.Transport{}}
	for _, v := range []struct {
		path, token string
		code        int
	}{{"/net/down", "bad", 403}, {"/host/state", b["key"].(string), 403}, {"/net/down", b["key"].(string), 200}} {
		req, _ := http.NewRequest("GET", "http://127.0.0.1:"+strconv.Itoa(b["port"].(int))+v.path, nil)
		req.Header.Set("X-Lanloom-Local", v.token)
		r, e := client.Do(req)
		if e != nil {
			t.Fatal(e)
		}
		r.Body.Close()
		if r.StatusCode != v.code {
			t.Fatal(v.path, r.StatusCode)
		}
	}
	conn, _, err := websocket.Dial(ctx, "ws://127.0.0.1:"+strconv.Itoa(b["port"].(int))+"/ws", &websocket.DialOptions{HTTPClient: client, HTTPHeader: http.Header{"X-Lanloom-Local": []string{b["key"].(string)}}})
	if err != nil {
		t.Fatal(err)
	}
	if err = conn.Write(ctx, websocket.MessageText, []byte("control")); err != nil {
		t.Fatal(err)
	}
	_, payload, err := conn.Read(ctx)
	if err != nil || string(payload) != "control" {
		t.Fatal("WebSocket control", err)
	}
	conn.CloseNow()
	t.Log("WebSocket control round trip passed")
	bindUDP := func(n *node, other string) (*net.UDPConn, *net.UDPAddr) {
		s, e := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
		if e != nil {
			t.Fatal(e)
		}
		t.Cleanup(func() { s.Close() })
		v := n.packet(request{Peer: other, Port: 45500, Local: s.LocalAddr().(*net.UDPAddr).Port})
		if v["error"] != nil {
			t.Fatal(v)
		}
		return s, &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: v["port"].(int)}
	}
	x, xa := bindUDP(pc, mobile.local)
	y, ya := bindUDP(mobile, pc.local)
	for _, v := range []struct {
		src, dst *net.UDPConn
		a        *net.UDPAddr
	}{{y, x, ya}, {x, y, xa}} {
		buf := make([]byte, 1200)
		ok := false
		for range 10 {
			v.src.WriteToUDP([]byte("frame"), v.a)
			v.dst.SetReadDeadline(time.Now().Add(time.Second))
			l, _, e := v.dst.ReadFromUDP(buf)
			if e == nil && string(buf[:l]) == "frame" {
				ok = true
				break
			}
		}
		if !ok {
			t.Fatal("UDP delivery")
		}
	}
	pc.mu.Lock()
	pc.clear()
	pc.mu.Unlock()
	mobile.mu.Lock()
	mobile.clear()
	mobile.mu.Unlock()
	t.Log("same-account TCP, denied management routes, bidirectional UDP and shutdown passed")
}
