package app

import (
	"context"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

func treeHarness(t *testing.T) *harness {
	h := newHarness(t)
	for _, dir := range []string{"Mac", "Mac/Docs", "Mac/Docs/Deep", "Mac/empty", "Mac/#recycle"} {
		h.drive.dir(dir)
	}
	h.drive.put("Mac/a.txt", "a")
	h.drive.put("Mac/Docs/Deep/b.txt", "bb")
	return h
}

func TestBackupChecksTheDriveInOneRequest(t *testing.T) {
	h := treeHarness(t)
	client := h.signedInClient(t)
	fast, err := remoteTree(context.Background(), client, "Mac")
	if err != nil {
		t.Fatal(err)
	}
	if h.drive.treeCalls != 1 || h.drive.listCalls != 0 {
		t.Fatalf("%d tree, %d folder requests", h.drive.treeCalls, h.drive.listCalls)
	}
	slow, err := parallelRemoteIndex(context.Background(), client, "Mac")
	if err != nil {
		t.Fatal(err)
	}
	if len(fast) != len(slow) {
		t.Fatalf("tree %d entries, folder by folder %d", len(fast), len(slow))
	}
	for p, want := range slow {
		want.Name, want.Mtime = "", "" // the backup uses neither
		if want.IsDir {
			want.MtimeNS = 0
		}
		if !reflect.DeepEqual(fast[p], want) {
			t.Fatalf("%s: tree %+v, folder by folder %+v", p, fast[p], want)
		}
	}
}

func TestBackupChecksAnOlderDriveFolderByFolder(t *testing.T) {
	h := treeHarness(t)
	h.drive.noTree = true
	index, err := remoteTree(context.Background(), h.signedInClient(t), "Mac")
	if err != nil || index["Mac/Docs/Deep/b.txt"].Size != 2 || h.drive.listCalls == 0 {
		t.Fatalf("%v, %d entries, %d listings", err, len(index), h.drive.listCalls)
	}
}

func TestBackupTreeMissingFolderIsEmpty(t *testing.T) {
	h := newHarness(t)
	if index, err := remoteTree(context.Background(), h.signedInClient(t), "Mac"); err != nil || len(index) != 0 {
		t.Fatalf("%v %v", index, err)
	}
}

// A listing that was cut off must never pass for a Drive missing those files.
func TestBackupAsksAgainWhenTheTreeIsCutOff(t *testing.T) {
	backupRetryDelays = []time.Duration{time.Millisecond}
	t.Cleanup(func() { backupRetryDelays = defaultBackupRetryDelays })
	h := treeHarness(t)
	h.drive.cutTree = 1
	index, err := remoteTree(context.Background(), h.signedInClient(t), "Mac")
	if err != nil || h.drive.treeCalls != 2 || index["Mac/Docs/Deep/b.txt"].Size != 2 {
		t.Fatalf("%v, %d requests, %d entries", err, h.drive.treeCalls, len(index))
	}
	h.drive.cutTree = 100
	if _, err := remoteTree(context.Background(), h.signedInClient(t), "Mac"); err == nil {
		t.Fatal("a cut-off listing passed as complete")
	}
}

func TestBackupStopsWhenTheDriveCannotReadAFolder(t *testing.T) {
	h := newHarness(t)
	h.drive.treeError = true
	h.drive.dir("Backups")
	h.drive.dir("Backups/Mac")
	root := localTree(t, map[string]string{"a.txt": "a"})
	h.env.Now = time.Now
	code := h.run("--json", "backup", root, "Backups/Mac", "--state", filepath.Join(t.TempDir(), "s.json"))
	if code == ExitOK || h.drive.uploads != 0 || !strings.Contains(h.stderr.String(), "Permission denied") {
		t.Fatalf("exit %d, %d uploads, %s", code, h.drive.uploads, h.stderr)
	}
}
