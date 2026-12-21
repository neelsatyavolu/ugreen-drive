package api

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"
)

// Over the internet a file is sent on more streams than on the home network,
// because each stream through the tunnel is slow.
func TestChunkUploadUsesMoreStreamsOverTheInternet(t *testing.T) {
	for _, tc := range []struct {
		name string
		lan  bool
		want int
	}{
		{"internet", false, chunkStreamsInternet},
		{"home network", true, chunkStreams},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if got := peakChunkRequests(t, tc.lan); got != tc.want {
				t.Fatalf("peak pieces in flight = %d, want %d", got, tc.want)
			}
		})
	}
}

func peakChunkRequests(t *testing.T, lan bool) int {
	t.Helper()
	const total = 16
	var mu sync.Mutex
	inFlight, peak := 0, 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/upload/init":
			json.NewEncoder(w).Encode(ChunkSession{UploadID: "u1", ChunkSize: 1 << 20, TotalChunks: total})
		case "/api/upload/chunk":
			mu.Lock()
			inFlight++
			peak = max(peak, inFlight)
			mu.Unlock()
			io.Copy(io.Discard, r.Body)
			time.Sleep(50 * time.Millisecond) // long enough for every stream to be busy at once
			mu.Lock()
			inFlight--
			mu.Unlock()
			io.WriteString(w, `{"ok":true}`)
		case "/api/upload/complete":
			io.WriteString(w, `{"name":"big.bin","size":16777216}`)
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	path := filepath.Join(t.TempDir(), "big.bin")
	if err := os.WriteFile(path, make([]byte, total<<20), 0o600); err != nil {
		t.Fatal(err)
	}
	f, _ := os.Open(path)
	defer f.Close()
	base, _ := url.Parse(srv.URL)
	c := &Client{Base: base, HTTP: srv.Client(), LAN: &LANRoute{}}
	if lan {
		c.LAN.Set(&Route{Base: base, Token: "ugl_x", Expires: time.Now().Add(time.Hour)})
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if _, err := c.UploadFile(ctx, "", "big.bin", f, UploadOptions{}); err != nil {
		t.Fatalf("upload: %v", err)
	}
	mu.Lock()
	defer mu.Unlock()
	return peak
}
