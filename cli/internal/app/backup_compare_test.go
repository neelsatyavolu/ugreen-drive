package app

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/neelsatyavolu/ugreen-drive/cli/internal/transfer"
)

// Files with a new date but the same content and size are compared in
// batches, not a request each, and a really changed one is still sent.
func TestBackupComparesTouchedFilesInBatches(t *testing.T) {
	for _, old := range []bool{false, true} {
		t.Run(fmt.Sprintf("older Drive %v", old), func(t *testing.T) {
			h := newHarness(t)
			h.drive.noBatch = old
			files := map[string]string{}
			for i := 0; i < backupCompareFiles+50; i++ {
				files[fmt.Sprintf("d/%03d.txt", i)] = fmt.Sprintf("%03d", i)
			}
			root := localTree(t, files)
			state := filepath.Join(t.TempDir(), "state.json")
			now := time.Unix(1_800_000_000, 0)
			h.backup(t, now, root, state)
			for rel, data := range files {
				if rel == "d/007.txt" {
					data = "new"
				}
				touch(t, filepath.Join(root, rel), data, now.Add(time.Hour))
			}
			out := h.backup(t, now.Add(time.Hour), root, state, "--verify", "--progress")
			if out.Uploaded != 1 || out.Unchanged != len(files)-1 || h.data(t, "Backups/Mac/d/007.txt") != "new" {
				t.Fatalf("%+v", out)
			}
			if old && h.drive.fpCalls != len(files) || !old && (h.drive.fpBatches != 2 || h.drive.fpCalls != 0) {
				t.Fatalf("%d batches, %d single requests", h.drive.fpBatches, h.drive.fpCalls)
			}
			if want := fmt.Sprintf(`"files_done":%d,"files_total":%d`, len(files), len(files)); !strings.Contains(h.stderr.String(), want) {
				t.Fatalf("no %s in the progress", want)
			}
		})
	}
}

func TestCompareBatchesKeepBigFilesApart(t *testing.T) {
	var jobs []uploadJob
	for _, size := range []int64{backupCompareBytes * 2, 1, 2, backupCompareBytes - 3, 4} {
		jobs = append(jobs, uploadJob{file: transfer.File{Size: size}})
	}
	var got []int
	for _, b := range compareBatches(jobs) {
		got = append(got, len(b))
	}
	if fmt.Sprint(got) != "[1 3 1]" || compareBatches(nil) != nil {
		t.Fatalf("%v", got)
	}
}

func TestMatchesFingerprintReportsAnUnreadableLocalFile(t *testing.T) {
	gone := transfer.File{Local: filepath.Join(t.TempDir(), "gone")}
	if _, err := matchesFingerprint(gone, "abc"); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("%v", err)
	}
}
