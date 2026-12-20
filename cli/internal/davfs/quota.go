package davfs

import (
	"context"
	"encoding/xml"
	"net/http"
	"strconv"
	"sync"
	"time"

	"golang.org/x/net/webdav"

	"github.com/neelsatyavolu/ugreen-drive/cli/internal/api"
)

const (
	quotaTTL     = time.Minute     // macOS asks for the volume's size every few seconds
	quotaTimeout = 5 * time.Second // bounds one background refresh
	// quotaFirstWait: how long a request waits for the very first answer.
	quotaFirstWait = time.Second
)

var (
	quotaAvailable = xml.Name{Space: "DAV:", Local: "quota-available-bytes"}
	quotaUsed      = xml.Name{Space: "DAV:", Local: "quota-used-bytes"}
)

type cachedQuota struct {
	mu    sync.Mutex
	usage api.Usage
	at    time.Time     // last refresh started
	ok    bool          // usage holds an answer
	done  chan struct{} // closed when the last refresh finished
}

// topDir is the mount's top folder. It also answers the RFC 4331 quota
// properties, which macOS's WebDAV client reads for the volume's size and
// free space; without them the volume shows no capacity.
type topDir struct{ dirFile }

func (d *topDir) DeadProps() (map[xml.Name]webdav.Property, error) {
	u, ok := d.fs.capacity(d.ctx)
	if !ok {
		return nil, nil // unknown: the properties are simply missing (404)
	}
	return map[xml.Name]webdav.Property{
		quotaAvailable: {XMLName: quotaAvailable, InnerXML: []byte(strconv.FormatInt(max(u.Free, 0), 10))},
		quotaUsed:      {XMLName: quotaUsed, InnerXML: []byte(strconv.FormatInt(max(u.Used, 0), 10))},
	}, nil
}

// Patch refuses every change, as for any file without dead properties.
func (d *topDir) Patch(patches []webdav.Proppatch) ([]webdav.Propstat, error) {
	pstat := webdav.Propstat{Status: http.StatusForbidden}
	for _, patch := range patches {
		for _, p := range patch.Props {
			pstat.Props = append(pstat.Props, webdav.Property{XMLName: p.XMLName})
		}
	}
	return []webdav.Propstat{pstat}, nil
}

// capacity is the default share's storage use. It never waits on the Drive
// (every root request asks for it), except up to quotaFirstWait for the very
// first answer: it returns what it has and refreshes in the background, at
// most once per quotaTTL. On an error it keeps the last answer it had.
func (f *FS) capacity(ctx context.Context) (api.Usage, bool) {
	q := &f.quota
	q.mu.Lock()
	if q.at.IsZero() || time.Since(q.at) >= quotaTTL {
		q.at = time.Now() // a failure also waits quotaTTL before asking again
		q.done = make(chan struct{})
		go f.refreshCapacity(q.done)
	}
	done, usage, ok := q.done, q.usage, q.ok
	q.mu.Unlock()
	if ok {
		return usage, true
	}
	select {
	case <-done:
	case <-time.After(quotaFirstWait):
	case <-ctx.Done():
	}
	q.mu.Lock()
	defer q.mu.Unlock()
	return q.usage, q.ok
}

func (f *FS) refreshCapacity(done chan struct{}) {
	defer close(done)
	ctx, cancel := context.WithTimeout(context.Background(), quotaTimeout)
	defer cancel()
	u, err := f.client.Usage(ctx)
	if err != nil || u.Total <= 0 {
		return
	}
	f.quota.mu.Lock()
	f.quota.usage, f.quota.ok = u, true
	f.quota.mu.Unlock()
}

// The speed-test layer wraps the top folder (speedtest.go rootDir); pass the
// quota properties through it.
func (r *rootDir) DeadProps() (map[xml.Name]webdav.Property, error) {
	if dph, ok := r.File.(webdav.DeadPropsHolder); ok {
		return dph.DeadProps()
	}
	return nil, nil
}

func (r *rootDir) Patch(patches []webdav.Proppatch) ([]webdav.Propstat, error) {
	if dph, ok := r.File.(webdav.DeadPropsHolder); ok {
		return dph.Patch(patches)
	}
	return (&topDir{}).Patch(patches)
}
