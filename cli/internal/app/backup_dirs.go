package app

import (
	"context"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/neelsatyavolu/ugreen-drive/cli/internal/api"
)

// mkdirWorkers is how many folders are created at once. A first backup of a
// big folder makes tens of thousands of them; one at a time that took ~20 min.
const mkdirWorkers = 16

// ensureBackupDirs creates the Drive folders the uploads need, a level at a
// time with folders of one level in parallel. A folder that can't be made
// fails only the files inside it. progress (may be nil) gets done/total.
func ensureBackupDirs(ctx context.Context, client *api.Client, jobs []uploadJob, index map[string]api.Entry,
	progress func(done, total int)) ([]uploadJob, []failedUpload) {
	known := map[string]bool{"": true}
	for p, e := range index {
		if e.IsDir {
			known[p] = true
		}
	}
	levels := missingDirLevels(jobs, known)
	total := 0
	for _, level := range levels {
		total += len(level)
	}
	var done atomic.Int64
	stopReport := reportEvery(250*time.Millisecond, func() {
		if progress != nil {
			progress(int(done.Load()), total)
		}
	})
	broken := map[string]error{}
	for _, level := range levels {
		var todo []string
		for _, dir := range level {
			if brokenAncestor(dir, broken) == nil {
				todo = append(todo, dir)
			} else {
				done.Add(1)
			}
		}
		for dir, err := range mkdirParallel(ctx, client, todo, &done) {
			broken[dir] = err
		}
	}
	stopReport()

	var ready []uploadJob
	var failed []failedUpload
	for _, job := range jobs {
		dir, _ := api.SplitPath(job.file.Remote)
		if err := brokenAncestor(dir, broken); err != nil {
			failed = append(failed, failedUpload{job.file.Remote, err.Error()})
			continue
		}
		ready = append(ready, job)
	}
	return ready, failed
}

// missingDirLevels: every folder the jobs need that isn't known yet (with its
// missing parents), grouped by depth, shallowest first.
func missingDirLevels(jobs []uploadJob, known map[string]bool) [][]string {
	need := map[string]bool{}
	for _, job := range jobs {
		dir, _ := api.SplitPath(job.file.Remote)
		for p := api.CleanPath(dir); p != "" && !known[p] && !need[p]; p, _ = api.SplitPath(p) {
			need[p] = true
		}
	}
	byDepth := map[int][]string{}
	maxDepth := 0
	for p := range need {
		d := strings.Count(p, "/")
		byDepth[d] = append(byDepth[d], p)
		if d > maxDepth {
			maxDepth = d
		}
	}
	var levels [][]string
	for d := 0; d <= maxDepth; d++ {
		if len(byDepth[d]) > 0 {
			sort.Strings(byDepth[d])
			levels = append(levels, byDepth[d])
		}
	}
	return levels
}

// brokenAncestor returns the error of dir or the nearest parent that failed.
func brokenAncestor(dir string, broken map[string]error) error {
	for p := api.CleanPath(dir); p != ""; p, _ = api.SplitPath(p) {
		if err, ok := broken[p]; ok {
			return err
		}
	}
	return nil
}

// mkdirParallel creates dirs (all with existing parents) several at a time
// and returns the ones that failed.
func mkdirParallel(ctx context.Context, client *api.Client, dirs []string, done *atomic.Int64) map[string]error {
	var mu sync.Mutex
	failed := map[string]error{}
	work := make(chan string)
	var wg sync.WaitGroup
	for i := 0; i < mkdirWorkers && i < len(dirs); i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for dir := range work {
				err := ctx.Err()
				if err == nil {
					_, err = withRetry(ctx, func() (struct{}, error) { return struct{}{}, mkdirOne(ctx, client, dir) })
				}
				if err != nil {
					mu.Lock()
					failed[dir] = err
					mu.Unlock()
				}
				done.Add(1)
			}
		}()
	}
	for _, dir := range dirs {
		work <- dir
	}
	close(work)
	wg.Wait()
	return failed
}

// reportEvery calls report now and then every interval until the returned
// stop runs (which reports a last time).
func reportEvery(interval time.Duration, report func()) (stop func()) {
	quit := make(chan struct{})
	finished := make(chan struct{})
	go func() {
		defer close(finished)
		t := time.NewTicker(interval)
		defer t.Stop()
		report()
		for {
			select {
			case <-t.C:
				report()
			case <-quit:
				report()
				return
			}
		}
	}()
	return func() { close(quit); <-finished }
}

// folderProgress reports a count (folders created, files compared) to the Mac
// app (with --progress).
func (r *runner) folderProgress() func(done, total int) {
	if !r.progressEvents {
		return nil
	}
	var mu sync.Mutex
	return func(done, total int) {
		mu.Lock()
		defer mu.Unlock()
		writeEvent(r.env.Stderr, map[string]any{"event": "progress", "files_done": done, "files_total": total,
			"bytes_done": 0, "bytes_total": 0, "current": ""})
	}
}
