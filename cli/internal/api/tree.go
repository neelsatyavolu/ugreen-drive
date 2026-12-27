package api

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"path"
	"time"
)

// treeStallTimeout is how long a tree listing may go without another folder
// before it's dropped. The Drive sends some every moment; one huge folder on
// a busy disk can take a while.
const treeStallTimeout = 2 * time.Minute

// treeLine is one line of /api/tree: a folder, or how the listing ended.
type treeLine struct {
	Dir    string     `json:"dir"`
	Dirs   []string   `json:"dirs"`
	Files  []treeFile `json:"files"`
	Done   bool       `json:"done"`
	Error  string     `json:"error"`
	Status int        `json:"status"`
}

// treeFile is [name, size, mtime_ns].
type treeFile struct {
	name    string
	size    int64
	mtimeNS int64
}

func (f *treeFile) UnmarshalJSON(data []byte) error {
	return json.Unmarshal(data, &[]any{&f.name, &f.size, &f.mtimeNS})
}

// Tree lists everything under root in one request, keyed by full path, root
// included. Entries have only Path, IsDir and, for files, Size and MtimeNS.
// It fails unless the whole listing arrived. An older Drive answers 404, as
// for a missing folder.
func (c *Client) Tree(ctx context.Context, root string) (map[string]Entry, error) {
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	stall := time.AfterFunc(treeStallTimeout, func() { cancel(ErrStalled) })
	defer stall.Stop()
	index, err := c.readTree(ctx, root, func() { stall.Reset(treeStallTimeout) })
	if err != nil && errors.Is(context.Cause(ctx), ErrStalled) {
		return nil, ErrStalled // not "context canceled", which reads as the caller giving up
	}
	return index, err
}

func (c *Client) readTree(ctx context.Context, root string, onLine func()) (map[string]Entry, error) {
	req, err := c.newBulkRequest(ctx, http.MethodGet, "/api/tree", url.Values{"path": {CleanPath(root)}}, nil)
	if err != nil {
		return nil, err
	}
	res, err := c.do(req)
	if err != nil {
		return nil, err
	}
	defer res.Body.Close()
	index := map[string]Entry{}
	for dec := json.NewDecoder(res.Body); ; {
		var line treeLine
		if err := dec.Decode(&line); err != nil {
			if errors.Is(err, io.EOF) {
				err = io.ErrUnexpectedEOF
			}
			return nil, fmt.Errorf("the Drive's listing was cut off: %w", err)
		}
		onLine()
		switch {
		case line.Done:
			return index, nil
		case line.Error != "":
			return nil, &Error{Status: line.Status, Detail: line.Error}
		}
		if line.Dir != "" {
			index[line.Dir] = Entry{Path: line.Dir, IsDir: true}
		}
		for _, name := range line.Dirs {
			p := path.Join(line.Dir, name)
			index[p] = Entry{Path: p, IsDir: true}
		}
		for _, f := range line.Files {
			p := path.Join(line.Dir, f.name)
			index[p] = Entry{Path: p, Size: f.size, MtimeNS: f.mtimeNS}
		}
	}
}
