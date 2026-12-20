package app

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"sync"
	"time"

	"github.com/neelsatyavolu/ugreen-drive/cli/internal/api"
)

// Big files download as several byte ranges at once. One stream through
// Cloudflare tops out far below the line speed, and a piece that fails is
// fetched again on its own, so a dropped connection costs at most one piece
// instead of the whole download.
const (
	pgetMinSize   = 64 << 20 // smaller files: one stream
	pgetPieceSize = 16 << 20
	pgetStreams   = 4
	pgetTries     = 8
)

// pgetBackoff is how long to wait before try n (n >= 2) of a piece. A var so
// tests can make it instant.
var pgetBackoff = func(try int) time.Duration {
	d := time.Duration(1<<min(try-2, 5)) * time.Second // 1 s, 2 s, 4 s … 32 s
	return d
}

// errRangesUnsupported sends the caller back to a single stream.
var errRangesUnsupported = errors.New("byte ranges unsupported")

// rangeSource is the part of api.Client a parallel download uses.
type rangeSource interface {
	DownloadRange(ctx context.Context, p string, offset, length int64) ([]byte, string, error)
}

// downloadParallel writes size bytes of remote into out, fetching pieces on
// several streams and retrying each piece. It fails if the file changes while
// it is being read (the pieces would not belong together).
func downloadParallel(ctx context.Context, src rangeSource, remote string, size int64, out io.WriterAt, streams int) error {
	if streams < 1 {
		streams = 1
	}
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()

	pieces := int((size + pgetPieceSize - 1) / pgetPieceSize)
	jobs := make(chan int)
	var (
		mu      sync.Mutex
		version string
		first   error
	)
	fail := func(err error) {
		mu.Lock()
		if first == nil {
			first = err
		}
		mu.Unlock()
		cancel()
	}
	sameVersion := func(v string) bool {
		mu.Lock()
		defer mu.Unlock()
		if version == "" {
			version = v
		}
		return v == version
	}

	var wg sync.WaitGroup
	for w := 0; w < min(streams, pieces); w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for idx := range jobs {
				off := int64(idx) * pgetPieceSize
				n := min(int64(pgetPieceSize), size-off)
				buf, v, err := fetchPiece(ctx, src, remote, off, n)
				if err != nil {
					fail(err)
					return
				}
				if !sameVersion(v) {
					fail(fmt.Errorf("%s changed on the Drive during the download; try again", remote))
					return
				}
				if _, err := out.WriteAt(buf, off); err != nil {
					fail(err)
					return
				}
			}
		}()
	}
feed:
	for i := 0; i < pieces; i++ {
		select {
		case jobs <- i:
		case <-ctx.Done():
			break feed
		}
	}
	close(jobs)
	wg.Wait()
	if first != nil {
		return first
	}
	return ctx.Err()
}

// fetchPiece gets one range, retrying network failures with backoff.
func fetchPiece(ctx context.Context, src rangeSource, remote string, off, n int64) ([]byte, string, error) {
	var last error
	for try := 1; try <= pgetTries; try++ {
		if try > 1 {
			select {
			case <-time.After(pgetBackoff(try)):
			case <-ctx.Done():
				return nil, "", ctx.Err()
			}
		}
		buf, v, err := src.DownloadRange(ctx, remote, off, n)
		if err == nil {
			return buf, v, nil
		}
		if errors.Is(err, api.ErrNoRange) {
			return nil, "", errRangesUnsupported
		}
		if ctx.Err() != nil {
			return nil, "", ctx.Err()
		}
		if !retryablePieceError(err) {
			return nil, "", err
		}
		last = err
	}
	return nil, "", fmt.Errorf("bytes %d–%d failed %d times: %w", off, off+n, pgetTries, last)
}

// retryablePieceError is false for answers retrying can't change (not signed
// in, no access, gone); everything else (resets, timeouts, 5xx) is retried.
func retryablePieceError(err error) bool {
	var apiErr *api.Error
	if errors.As(err, &apiErr) {
		return apiErr.Status == 0 || apiErr.Status == 408 || apiErr.Status == 429 || apiErr.Status >= 500
	}
	return true
}

// saveParallel downloads remote into local through a temp file, with the same
// no-clobber rules as writeLocal.
func saveParallel(ctx context.Context, src rangeSource, remote string, size int64, local string, force bool) (int64, error) {
	return saveLocal(local, force, func(tmp *os.File) (int64, error) {
		if err := tmp.Truncate(size); err != nil {
			return 0, err
		}
		if err := downloadParallel(ctx, src, remote, size, tmp, pgetStreams); err != nil {
			return 0, err
		}
		return size, nil
	})
}
