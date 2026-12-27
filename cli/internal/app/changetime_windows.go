package app

import "time"

// changeTime isn't available: files are fingerprinted when first compared instead.
func changeTime(string) (time.Time, bool) { return time.Time{}, false }
