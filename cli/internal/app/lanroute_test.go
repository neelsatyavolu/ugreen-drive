package app

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"testing"
)

func (d *fakeDrive) lanSaw(path string) bool {
	d.mu.Lock()
	defer d.mu.Unlock()
	return slices.Contains(d.lanPaths, path)
}

// On the home network, downloads and uploads go to the Drive's LAN address.
func TestGetAndPutUseTheHomeNetwork(t *testing.T) {
	h := newHarness(t)
	h.drive.put("movie.mp4", "frames")
	h.drive.withLAN(t)
	dest := filepath.Join(t.TempDir(), "movie.mp4")
	h.mustRun(t, "get", "movie.mp4", dest)
	if data, _ := os.ReadFile(dest); string(data) != "frames" {
		t.Fatalf("get wrote %q", data)
	}
	if !h.drive.lanSaw("/api/download") {
		t.Fatalf("download didn't use the LAN; LAN saw %v", h.drive.lanPaths)
	}
	src := filepath.Join(t.TempDir(), "notes.txt")
	os.WriteFile(src, []byte("hello"), 0o644)
	h.mustRun(t, "--route", "lan", "put", src, "notes.txt")
	if f := h.drive.files["notes.txt"]; f == nil || string(f.data) != "hello" {
		t.Fatal("upload didn't land")
	}
	if !h.drive.lanSaw("/api/upload") {
		t.Fatalf("upload didn't use the LAN; LAN saw %v", h.drive.lanPaths)
	}
	var me map[string]any
	json.Unmarshal([]byte(h.mustRun(t, "--json", "whoami")), &me)
	if me["route"] != "lan" {
		t.Fatalf("whoami route = %v", me["route"])
	}
}

// Off the home network (the LAN address doesn't answer) everything still
// works over the internet, and --route lan says why it can't.
func TestFallsBackWhenTheHomeNetworkIsUnreachable(t *testing.T) {
	h := newHarness(t)
	h.drive.put("a.txt", "a")
	h.drive.withLAN(t).Close()
	dest := filepath.Join(t.TempDir(), "a.txt")
	h.mustRun(t, "get", "a.txt", dest)
	if data, _ := os.ReadFile(dest); string(data) != "a" {
		t.Fatalf("get wrote %q", data)
	}
	if out := h.mustRun(t, "whoami"); !strings.Contains(out, "route: internet") {
		t.Fatalf("whoami: %s", out)
	}
	if code := h.run("--route", "lan", "cat", "a.txt"); code != ExitError || !strings.Contains(h.stderr.String(), "isn't reachable") {
		t.Fatalf("--route lan off the home network: exit %d, %s", code, h.stderr)
	}
}

// A host at the LAN address that isn't this Drive never gets a token, and
// isn't used.
func TestNeverSendsATokenToAnUnverifiedHost(t *testing.T) {
	h := newHarness(t)
	h.drive.put("a.txt", "secret")
	var mu sync.Mutex
	var sawAuth []string
	impostor := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		if a := r.Header.Get("Authorization"); a != "" {
			sawAuth = append(sawAuth, r.URL.Path+" "+a)
		}
		mu.Unlock()
		switch r.URL.Path {
		case "/api/health":
			writeJSON(w, 200, map[string]any{"status": "ok"})
		case "/api/lan/proof":
			writeJSON(w, 200, map[string]any{"proof": "forged"})
		default:
			writeJSON(w, 200, map[string]any{})
		}
	}))
	defer impostor.Close()
	h.drive.mu.Lock()
	h.drive.lanURL = impostor.URL
	h.drive.mu.Unlock()

	if out := h.mustRun(t, "cat", "a.txt"); out != "secret" {
		t.Fatalf("cat = %q", out)
	}
	if out := h.mustRun(t, "whoami"); !strings.Contains(out, "route: internet") {
		t.Fatalf("whoami: %s", out)
	}
	if code := h.run("--route", "lan", "cat", "a.txt"); code == ExitOK {
		t.Fatal("--route lan used an unverified host")
	}
	mu.Lock()
	defer mu.Unlock()
	if len(sawAuth) > 0 {
		t.Fatalf("the impostor got credentials: %v", sawAuth)
	}
}

// --route internet (or UGD_ROUTE=internet) never touches the LAN.
func TestRouteInternetSkipsTheHomeNetwork(t *testing.T) {
	h := newHarness(t)
	h.drive.put("a.txt", "a")
	h.drive.withLAN(t)
	dest := filepath.Join(t.TempDir(), "a.txt")
	h.mustRun(t, "--route", "internet", "get", "a.txt", dest)
	h.env.Getenv = func(k string) string {
		if k == "UGD_ROUTE" {
			return "internet"
		}
		return ""
	}
	if out := h.mustRun(t, "whoami"); !strings.Contains(out, "route: internet") {
		t.Fatalf("whoami: %s", out)
	}
	if h.drive.lanHits != 0 {
		t.Fatalf("LAN used %d times: %v", h.drive.lanHits, h.drive.lanPaths)
	}
	if code := h.run("--route", "wifi", "ls"); code != ExitUsage {
		t.Fatalf("bad --route: exit %d", code)
	}
}
