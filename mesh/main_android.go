package main

/*
#include <stdlib.h>
*/
import "C"
import (
	"encoding/json"
	"io"
	"log"
	"net"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"tailscale.com/net/netmon"
	"tailscale.com/paths"
)

var networkMu sync.RWMutex
var interfaces []netmon.Interface

func init() {
	log.SetOutput(io.Discard)
	netmon.RegisterInterfaceGetter(func() ([]netmon.Interface, error) {
		networkMu.RLock()
		defer networkMu.RUnlock()
		return interfaces, nil
	})
}
func platformNetwork(q request) {
	if q.Interfaces == nil {
		return
	}
	var items []netmon.Interface
	for _, v := range q.Interfaces {
		flags := net.FlagUp | net.FlagRunning | net.FlagMulticast
		if v.Name == "lo" {
			flags |= net.FlagLoopback
		}
		x := netmon.Interface{Interface: &net.Interface{Index: v.Index, Name: v.Name, MTU: v.MTU, Flags: flags}, AltAddrs: []net.Addr{}}
		for _, s := range v.Addresses {
			if ip, n, e := net.ParseCIDR(s); e == nil {
				n.IP = ip
				x.AltAddrs = append(x.AltAddrs, n)
			}
		}
		items = append(items, x)
	}
	networkMu.Lock()
	interfaces = items
	networkMu.Unlock()
	netmon.UpdateLastKnownDefaultRouteInterface(q.Default)
}

//export meshCommand
func meshCommand(input *C.char) (result *C.char) {
	// Never propagate a synchronous Go panic across the JNI boundary. Return
	// only a module function name, never input, auth URLs or panic text.
	defer func() {
		if recover() != nil {
			pc := make([]uintptr, 24)
			frames := runtime.CallersFrames(pc[:runtime.Callers(2, pc)])
			fn := "unknown"
			for {
				f, more := frames.Next()
				if strings.HasPrefix(f.Function, "tailscale.com/") || strings.HasPrefix(f.Function, "main.") {
					fn = f.Function
					break
				}
				if !more {
					break
				}
			}
			b, _ := json.Marshal(reply{"error": "panic", "origin": fn})
			result = C.CString(string(b))
		}
	}()
	raw := []byte(C.GoString(input))
	var q request
	if json.Unmarshal(raw, &q) != nil {
		return C.CString(`{"error":"invalid"}`)
	}
	if q.Op == "start" {
		if !filepath.IsAbs(q.Dir) {
			return C.CString(`{"error":"storage"}`)
		}
		dirs := map[string]string{"HOME": q.Dir, "XDG_CACHE_HOME": filepath.Join(q.Dir, "cache"), "XDG_CONFIG_HOME": filepath.Join(q.Dir, "config"), "TMPDIR": filepath.Join(q.Dir, "tmp")}
		for key, dir := range dirs {
			if os.MkdirAll(dir, 0700) != nil || os.Setenv(key, dir) != nil {
				return C.CString(`{"error":"storage"}`)
			}
		}
		paths.AppSharedDir.Store(q.Dir)
	}
	return C.CString(string(handle(raw, true)))
}
func main() {}
