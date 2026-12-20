package app

import (
	"bytes"
	"context"
	"errors"
	"io"
	"math/rand"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"github.com/neelsatyavolu/ugreen-drive/cli/internal/api"
)

// fakeRanges serves byte ranges of data and can fail chosen requests.
type fakeRanges struct {
	mu       sync.Mutex
	data     []byte
	version  func(call int) string
	failCall func(call int, off int64) error
	calls    int
	inFlight int
	maxConc  int
}

func (f *fakeRanges) DownloadRange(ctx context.Context, p string, off, n int64) ([]byte, string, error) {
	f.mu.Lock()
	f.calls++
	call := f.calls
	f.inFlight++
	if f.inFlight > f.maxConc {
		f.maxConc = f.inFlight
	}
	f.mu.Unlock()
	defer func() { f.mu.Lock(); f.inFlight--; f.mu.Unlock() }()
	time.Sleep(time.Millisecond) // let streams overlap
	if f.failCall != nil {
		if err := f.failCall(call, off); err != nil {
			return nil, "", err
		}
	}
	v := "v1"
	if f.version != nil {
		v = f.version(call)
	}
	return append([]byte(nil), f.data[off:off+n]...), v, nil
}

// memAt is an io.WriterAt over a byte slice.
type memAt struct{ b []byte }

func (m *memAt) WriteAt(p []byte, off int64) (int, error) { return copy(m.b[off:], p), nil }

func randomData(t *testing.T, n int) []byte {
	t.Helper()
	b := make([]byte, n)
	rand.New(rand.NewSource(1)).Read(b)
	return b
}

func instantBackoff(t *testing.T) {
	t.Helper()
	old := pgetBackoff
	pgetBackoff = func(int) time.Duration { return 0 }
	t.Cleanup(func() { pgetBackoff = old })
}

func TestDownloadParallelAssemblesPiecesInOrder(t *testing.T) {
	size := 3*pgetPieceSize + 12345 // last piece is short
	src := &fakeRanges{data: randomData(t, size)}
	out := &memAt{b: make([]byte, size)}
	if err := downloadParallel(context.Background(), src, "a.bin", int64(size), out, 4); err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(out.b, src.data) {
		t.Fatal("downloaded bytes differ from the source")
	}
	if src.maxConc < 2 {
		t.Fatalf("pieces never overlapped (max %d in flight)", src.maxConc)
	}
}

func TestDownloadParallelRetriesADroppedPiece(t *testing.T) {
	instantBackoff(t)
	size := 4 * pgetPieceSize
	drops := 0
	src := &fakeRanges{data: randomData(t, size)}
	src.failCall = func(call int, off int64) error {
		// The connection drops twice on the second piece, as on a network switch.
		if off == pgetPieceSize && drops < 2 {
			drops++
			return io.ErrUnexpectedEOF
		}
		return nil
	}
	out := &memAt{b: make([]byte, size)}
	if err := downloadParallel(context.Background(), src, "a.bin", int64(size), out, 4); err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(out.b, src.data) || drops != 2 {
		t.Fatalf("drops=%d, bytes equal=%v", drops, bytes.Equal(out.b, src.data))
	}
}

func TestDownloadParallelStopsOnAnswersRetryCantFix(t *testing.T) {
	instantBackoff(t)
	src := &fakeRanges{data: randomData(t, 2*pgetPieceSize)}
	src.failCall = func(int, int64) error { return &api.Error{Status: 403, Detail: "no access"} }
	err := downloadParallel(context.Background(), src, "a.bin", int64(len(src.data)), &memAt{b: make([]byte, len(src.data))}, 2)
	var apiErr *api.Error
	if !errors.As(err, &apiErr) || apiErr.Status != 403 {
		t.Fatalf("want the 403 back, got %v", err)
	}
	if src.calls > 2 {
		t.Fatalf("a 403 was retried (%d calls)", src.calls)
	}
}

func TestDownloadParallelGivesUpAfterTooManyFailures(t *testing.T) {
	instantBackoff(t)
	src := &fakeRanges{data: randomData(t, pgetPieceSize)}
	src.failCall = func(int, int64) error { return io.ErrUnexpectedEOF }
	err := downloadParallel(context.Background(), src, "a.bin", int64(len(src.data)), &memAt{b: make([]byte, len(src.data))}, 1)
	if !errors.Is(err, io.ErrUnexpectedEOF) || src.calls != pgetTries {
		t.Fatalf("err=%v calls=%d", err, src.calls)
	}
}

func TestDownloadParallelRefusesAFileThatChanged(t *testing.T) {
	src := &fakeRanges{data: randomData(t, 3*pgetPieceSize)}
	src.version = func(call int) string {
		if call >= 2 {
			return "v2"
		}
		return "v1"
	}
	err := downloadParallel(context.Background(), src, "a.bin", int64(len(src.data)), &memAt{b: make([]byte, len(src.data))}, 1)
	if err == nil {
		t.Fatal("pieces from two versions were stitched together")
	}
}

func TestDownloadParallelReportsNoRangeSupport(t *testing.T) {
	src := &fakeRanges{data: randomData(t, pgetPieceSize)}
	src.failCall = func(int, int64) error { return api.ErrNoRange }
	err := downloadParallel(context.Background(), src, "a.bin", int64(len(src.data)), &memAt{b: make([]byte, len(src.data))}, 2)
	if !errors.Is(err, errRangesUnsupported) {
		t.Fatalf("want errRangesUnsupported, got %v", err)
	}
}

func TestGetBigFileSurvivesADroppedConnection(t *testing.T) {
	instantBackoff(t)
	h := newHarness(t)
	data := randomData(t, pgetMinSize+3*pgetPieceSize/2)
	h.drive.put("big.bin", string(data))
	if h.drive.truncate == nil {
		h.drive.truncate = map[string]int{}
	}
	h.drive.truncate["big.bin"] = 1 << 20 // the first ranged read dies after 1 MiB
	h.drive.onRange = func() { delete(h.drive.truncate, "big.bin") }

	dest := filepath.Join(t.TempDir(), "big.bin")
	h.mustRun(t, "get", "big.bin", dest)
	got, err := os.ReadFile(dest)
	if err != nil || !bytes.Equal(got, data) {
		t.Fatalf("saved file differs (err %v, %d of %d bytes)", err, len(got), len(data))
	}
	want := (len(data) + pgetPieceSize - 1) / pgetPieceSize
	if h.drive.rangeReads != want+1 { // every piece once, plus the dropped one again
		t.Fatalf("%d ranged reads, want %d", h.drive.rangeReads, want+1)
	}
	if left, _ := filepath.Glob(filepath.Join(filepath.Dir(dest), ".ugd-*.partial")); len(left) != 0 {
		t.Fatalf("temp files left behind: %v", left)
	}
}
