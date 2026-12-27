package app

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/neelsatyavolu/ugreen-drive/cli/internal/api"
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
			forgetFingerprints(t, state)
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

// forgetFingerprints makes state look like an older version saved it.
func forgetFingerprints(t *testing.T, file string) {
	t.Helper()
	editState(t, file, func(f *transfer.BackupFile) { f.Fingerprint = "" })
}

func editState(t *testing.T, file string, edit func(*transfer.BackupFile)) {
	t.Helper()
	st := readState(t, file)
	for rel, f := range st.Files {
		edit(&f)
		st.Files[rel] = f
	}
	if err := st.Save(file); err != nil {
		t.Fatal(err)
	}
}

func readState(t *testing.T, file string) (st transfer.BackupState) {
	t.Helper()
	data, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, &st); err != nil {
		t.Fatal(err)
	}
	return st
}

// A file this backup sent or compared before is compared again without the
// Drive reading its copy, whether its content changed or only its date.
func TestBackupComparesFromItsOwnRecord(t *testing.T) {
	h := newHarness(t)
	root := localTree(t, map[string]string{"same.txt": "aaa", "new.txt": "bbb"})
	if _, ok := changeTime(root); !ok {
		t.Skip("no change time here: uploads aren't fingerprinted")
	}
	setChangeTimeSlack(t, 0) // nothing touches the files while they're sent
	state := filepath.Join(t.TempDir(), "state.json")
	now := time.Unix(1_800_000_000, 0)
	h.backup(t, now, root, state)
	for i, args := range [][]string{nil, {"--verify"}} {
		at := now.Add(time.Duration(i+1) * time.Hour)
		touch(t, filepath.Join(root, "same.txt"), "aaa", at)
		touch(t, filepath.Join(root, "new.txt"), fmt.Sprintf("c%02d", i), at)
		out := h.backup(t, at, root, state, args...)
		if out.Uploaded != 1 || out.Unchanged != 1 || h.data(t, "Backups/Mac/new.txt") != fmt.Sprintf("c%02d", i) {
			t.Fatalf("%v: %+v", args, out)
		}
	}
	h.backup(t, now.Add(3*time.Hour), root, state, "--verify") // unchanged files keep theirs
	for rel, f := range readState(t, state).Files {
		if f.Fingerprint == "" {
			t.Fatalf("%s lost its fingerprint", rel)
		}
	}
	if h.drive.fpBatches+h.drive.fpCalls != 0 {
		t.Fatalf("asked the Drive for %d fingerprints", h.drive.fpBatches+h.drive.fpCalls)
	}
}

// The Drive copy was replaced since: the record says nothing about it.
func TestBackupAsksAgainWhenTheDriveCopyChanged(t *testing.T) {
	h := newHarness(t)
	root := localTree(t, map[string]string{"a.txt": "aaa"})
	state := filepath.Join(t.TempDir(), "state.json")
	now := time.Unix(1_800_000_000, 0)
	h.backup(t, now, root, state)
	h.drive.put("Backups/Mac/a.txt", "zzz")
	touch(t, filepath.Join(root, "a.txt"), "aaa", now.Add(time.Hour))
	out := h.backup(t, now.Add(time.Hour), root, state, "--verify")
	if h.drive.fpBatches != 1 || out.Uploaded != 1 || h.data(t, "Backups/Mac/a.txt") != "aaa" {
		t.Fatalf("%+v, %d batches", out, h.drive.fpBatches)
	}
}

func setChangeTimeSlack(t *testing.T, d time.Duration) {
	old := changeTimeSlack
	changeTimeSlack = d
	t.Cleanup(func() { changeTimeSlack = old })
}

func TestSentFingerprintsSkipsAFileTouchedWhileSending(t *testing.T) {
	root := localTree(t, map[string]string{"a": "a", "b": "b", "huge": ""})
	if err := os.Truncate(filepath.Join(root, "huge"), backupFingerprintMax+1); err != nil {
		t.Fatal(err)
	}
	var jobs []uploadJob
	uploaded := map[string]api.Entry{}
	for _, name := range []string{"a", "b", "huge"} {
		info, err := os.Stat(filepath.Join(root, name))
		if err != nil {
			t.Fatal(err)
		}
		jobs = append(jobs, uploadJob{file: transfer.File{Local: filepath.Join(root, name), Remote: name,
			Size: info.Size(), ModTime: info.ModTime().UnixNano()}})
		uploaded[name] = api.Entry{}
	}
	setChangeTimeSlack(t, 50*time.Millisecond)
	time.Sleep(100 * time.Millisecond)
	sending := time.Now()
	// Other content, but the same size and date as when it was scanned.
	touch(t, filepath.Join(root, "b"), "B", time.Unix(0, jobs[1].file.ModTime))
	sent := sentFingerprints(context.Background(), jobs, uploaded, sending)
	if _, ok := changeTime(filepath.Join(root, "a")); ok != (sent["a"] != "") || sent["b"] != "" || sent["huge"] != "" {
		t.Fatalf("%v", sent)
	}
}
