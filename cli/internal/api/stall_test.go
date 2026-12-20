package api

import (
	"context"
	"encoding/json"
	"errors"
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

// A piece whose connection stops moving is dropped and resent, so the upload
// finishes instead of waiting forever (seen on a real home network).
func TestChunkUploadRetriesAStalledPiece(t *testing.T) {
	old := StallTimeout
	StallTimeout = 200 * time.Millisecond
	defer func() { StallTimeout = old }()

	var mu sync.Mutex
	tries := map[string]int{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/upload/init":
			json.NewEncoder(w).Encode(ChunkSession{UploadID: "u1", ChunkSize: 1 << 20, TotalChunks: 9})
		case "/api/upload/chunk":
			idx := r.URL.Query().Get("index")
			mu.Lock()
			tries[idx]++
			n := tries[idx]
			mu.Unlock()
			if idx == "3" && n == 1 {
				// The connection stops moving: never answer (bounded so the
				// server can shut down if the client never gives up).
				select {
				case <-r.Context().Done():
				case <-time.After(3 * time.Second):
				}
				return
			}
			io.Copy(io.Discard, r.Body)
			io.WriteString(w, `{"ok":true}`)
		case "/api/upload/complete":
			io.WriteString(w, `{"name":"big.bin","size":9437184}`)
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	path := filepath.Join(t.TempDir(), "big.bin")
	if err := os.WriteFile(path, make([]byte, 9<<20), 0o600); err != nil {
		t.Fatal(err)
	}
	f, _ := os.Open(path)
	defer f.Close()
	base, _ := url.Parse(srv.URL)
	c := &Client{Base: base, HTTP: srv.Client()}

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	start := time.Now()
	if _, err := c.UploadFile(ctx, "", "big.bin", f, UploadOptions{}); err != nil {
		t.Fatalf("upload: %v", err)
	}
	mu.Lock()
	sent := tries["3"]
	mu.Unlock()
	if sent != 2 {
		t.Fatalf("stalled piece sent %d times, want 2", sent)
	}
	if took := time.Since(start); took > 5*time.Second {
		t.Fatalf("took %s; the stall should be noticed after StallTimeout", took)
	}
}

func TestWatchStallCancelsOnlyWhenIdle(t *testing.T) {
	old := StallTimeout
	StallTimeout = 100 * time.Millisecond
	defer func() { StallTimeout = old }()

	pr, pw := io.Pipe()
	ctx, body, stop := watchStall(context.Background(), pr, StallTimeout)
	defer stop()
	go func() { // keeps moving for 3x the timeout, then goes quiet
		for i := 0; i < 15; i++ {
			pw.Write([]byte("x"))
			time.Sleep(20 * time.Millisecond)
		}
	}()
	buf := make([]byte, 1)
	for i := 0; i < 15; i++ {
		body.Read(buf)
	}
	if ctx.Err() != nil {
		t.Fatal("cancelled while data was still moving")
	}
	<-ctx.Done()
	if !errors.Is(stalled(ctx, ctx.Err()), ErrStalled) {
		t.Fatalf("cause = %v, want ErrStalled", context.Cause(ctx))
	}
}

func TestStallLimitIsShorterOnTheHomeNetwork(t *testing.T) {
	base, _ := url.Parse("https://drive.example")
	lanBase, _ := url.Parse("http://192.168.1.10:8790")
	c := &Client{Base: base, LAN: &LANRoute{}}
	if got := c.stallLimit(); got != StallTimeout {
		t.Fatalf("internet: %s, want %s", got, StallTimeout)
	}
	c.LAN.Set(&Route{Base: lanBase})
	if got := c.stallLimit(); got != LANStallTimeout {
		t.Fatalf("LAN: %s, want %s", got, LANStallTimeout)
	}
	if LANStallTimeout >= StallTimeout {
		t.Fatal("the LAN timeout should be the shorter one")
	}
}
