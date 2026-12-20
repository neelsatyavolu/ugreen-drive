package davfs

import (
	"bytes"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"
	"time"
)

// openStream starts the whole-file GET macOS's WebDAV client sends on open.
func openStream(t *testing.T, dav *httptest.Server, name string) *http.Response {
	t.Helper()
	req, _ := http.NewRequest(http.MethodGet, dav.URL+"/V/S/"+name, nil)
	req.SetBasicAuth(User, "pw")
	res, err := dav.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { res.Body.Close() })
	return res
}

func patterned(size int) []byte {
	data := make([]byte, size)
	for i := range data {
		data[i] = byte(i * 7)
	}
	return data
}

func fetchedBytes(d *revDrive) int64 {
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.rangeBytes
}

// Quick Look opens a video and closes it a second later while the client
// takes all the download sends: only a little of the file is fetched.
func TestPreviewOfVideoFetchesLittle(t *testing.T) {
	d, _, dav := newRevDrive(t, "a.mov", patterned(64<<20))
	res := openStream(t, dav, "a.mov")
	go io.Copy(io.Discard, res.Body)
	time.Sleep(time.Second)
	res.Body.Close()
	time.Sleep(100 * time.Millisecond)
	// 1.25 MiB, ~8 MiB paced, a chunk or two in flight, the 2 MiB index prefetch.
	if n := fetchedBytes(d); n > 20<<20 {
		t.Fatalf("a 1 s preview fetched %d MiB", n>>20)
	}
}

// A copy still gets the whole file, intact.
func TestPacedVideoCopyIsComplete(t *testing.T) {
	data := patterned(40 << 20)
	_, _, dav := newRevDrive(t, "a.mov", data)
	got, err := io.ReadAll(openStream(t, dav, "a.mov").Body)
	if err != nil || !bytes.Equal(got, data) {
		t.Fatalf("copy: %v, %d of %d bytes", err, len(got), len(data))
	}
}

// Other files and bounded ranges are never paced.
func TestOnlyVideoDownloadsArePaced(t *testing.T) {
	data := patterned(40 << 20)
	d, _, dav := newRevDrive(t, "a.bin", data)
	if got, err := io.ReadAll(openStream(t, dav, "a.bin").Body); err != nil || !bytes.Equal(got, data) {
		t.Fatalf("read: %v", err)
	}
	// Unpaced, the third chunk is a full readChunk (paced ones are 1 MiB).
	third := fmt.Sprintf("bytes=%d-%d", chunkSize(0)+chunkSize(1), chunkSize(0)+chunkSize(1)+readChunk-1)
	d.mu.Lock()
	defer d.mu.Unlock()
	if !slices.Contains(d.ranges, third) {
		t.Fatalf("a non-video read was paced: ranges %v", d.ranges)
	}
}

func TestPaceDelay(t *testing.T) {
	for _, c := range []struct {
		ahead int64
		want  time.Duration
	}{
		{-1, 0}, {0, 0}, {paceRate / 2, 500 * time.Millisecond}, {paceRate, time.Second}, {100 * paceRate, paceFor},
	} {
		if got := paceDelay(c.ahead); got != c.want {
			t.Errorf("paceDelay(%d) = %v, want %v", c.ahead, got, c.want)
		}
	}
}
