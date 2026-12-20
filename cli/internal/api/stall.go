package api

import (
	"context"
	"errors"
	"io"
	"sync/atomic"
	"time"
)

// ErrStalled: a transfer made no progress for StallTimeout. Seen on a home
// network as a TCP connection that stops moving (the Drive holds out-of-order
// data, the Mac never resends the hole) and would otherwise wait forever.
var ErrStalled = errors.New("the connection stopped moving")

// StallTimeout is how long an upload body may go without being read, or wait
// for the Drive's answer after its last byte, before the request is dropped
// and retried on a fresh connection. A var so tests can shorten it.
var StallTimeout = 30 * time.Second

// LANStallTimeout replaces StallTimeout on the home network, where nothing
// buffers in between and a healthy piece answers within seconds: a stalled
// one (seen on Wi-Fi to the NAS, recovering only after ~100 s) is resent
// sooner.
var LANStallTimeout = 10 * time.Second

// stallLimit is the stall timeout for a request this client sends now.
func (c *Client) stallLimit() time.Duration {
	if c.LAN.Get() != nil {
		return LANStallTimeout
	}
	return StallTimeout
}

// watchStall returns a context that is cancelled with ErrStalled once body
// has not been read for limit, the reader to send instead of body, and a stop
// function to call when the request is over.
func watchStall(parent context.Context, body io.Reader, limit time.Duration) (context.Context, io.Reader, func()) {
	ctx, cancel := context.WithCancelCause(parent)
	r := &touchReader{r: body}
	r.touch()
	done := make(chan struct{})
	go func() {
		tick := time.NewTicker(max(limit/8, 10*time.Millisecond))
		defer tick.Stop()
		for {
			select {
			case <-done:
				return
			case <-ctx.Done():
				return
			case <-tick.C:
				if time.Since(time.Unix(0, r.last.Load())) >= limit {
					cancel(ErrStalled)
					return
				}
			}
		}
	}()
	return ctx, r, func() { close(done); cancel(nil) }
}

// stalled turns a request error caused by the watchdog into ErrStalled.
func stalled(ctx context.Context, err error) error {
	if err != nil && errors.Is(context.Cause(ctx), ErrStalled) {
		return ErrStalled
	}
	return err
}

type touchReader struct {
	r    io.Reader
	last atomic.Int64 // unix nanos of the last read
}

func (t *touchReader) touch() { t.last.Store(time.Now().UnixNano()) }

func (t *touchReader) Read(p []byte) (int, error) {
	n, err := t.r.Read(p)
	t.touch()
	return n, err
}
