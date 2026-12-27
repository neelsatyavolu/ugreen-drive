//go:build !windows

package app

import (
	"time"

	"golang.org/x/sys/unix"
)

// changeTime is when the file was last changed in any way. Unlike its modified
// date, programs can't set it back.
func changeTime(path string) (time.Time, bool) {
	var st unix.Stat_t
	if err := unix.Stat(path, &st); err != nil {
		return time.Time{}, false
	}
	return time.Unix(st.Ctim.Unix()), true
}
