package davfs

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func propfind(t *testing.T, dav *httptest.Server, path, body string) string {
	t.Helper()
	req, _ := http.NewRequest("PROPFIND", dav.URL+path, strings.NewReader(body))
	req.SetBasicAuth(User, "pw")
	req.Header.Set("Depth", "0")
	res, err := dav.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer res.Body.Close()
	out, _ := io.ReadAll(res.Body)
	if res.StatusCode != http.StatusMultiStatus {
		t.Fatalf("PROPFIND %s: %d %s", path, res.StatusCode, out)
	}
	return string(out)
}

const quotaQuery = `<?xml version="1.0"?><D:propfind xmlns:D="DAV:"><D:prop>` +
	`<D:quota-available-bytes/><D:quota-used-bytes/></D:prop></D:propfind>`

// macOS asks the mount root for RFC 4331 quotas to fill in the volume's
// size and free space (Finder, Disk Utility, menu bar disk meters).
func TestRootReportsDriveCapacity(t *testing.T) {
	d, fs := newSlowDrive(t)
	dav := httptest.NewServer(Handler(fs, "/V", "pw", t.Logf))
	t.Cleanup(dav.Close)

	out := propfind(t, dav, "/V/", quotaQuery)
	if !strings.Contains(out, "<D:quota-available-bytes>600</D:quota-available-bytes>") ||
		!strings.Contains(out, "<D:quota-used-bytes>400</D:quota-used-bytes>") {
		t.Fatalf("no quota in %s", out)
	}
	propfind(t, dav, "/V/", quotaQuery)
	if n := d.usageCalls.Load(); n != 1 {
		t.Fatalf("usage fetched %d times, want 1 (cached)", n)
	}

	// Folders below the root don't ask the Drive (Finder lists them constantly).
	propfind(t, dav, "/V/S/", quotaQuery)
	if n := d.usageCalls.Load(); n != 1 {
		t.Fatalf("usage fetched %d times for a share folder", n)
	}
}
