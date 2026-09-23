package embed

import (
	"encoding/hex"
	"testing"
)

// A stored hash must change whenever anything that determines the vector
// changes, or the incremental embed would keep a stale vector.
func TestContentHash(t *testing.T) {
	base := contentHash("text-embedding-3-large", 1536, "recalled 2M cars")

	if got := contentHash("text-embedding-3-large", 1536, "recalled 2M cars"); got != base {
		t.Errorf("same inputs gave different hashes: %q vs %q", got, base)
	}
	if b, err := hex.DecodeString(base); err != nil || len(b) != 32 {
		t.Errorf("hash %q is not a 64-char hex sha256", base)
	}

	changed := map[string]string{
		"input":      contentHash("text-embedding-3-large", 1536, "recalled 3M cars"),
		"model":      contentHash("text-embedding-3-small", 1536, "recalled 2M cars"),
		"dimensions": contentHash("text-embedding-3-large", 1024, "recalled 2M cars"),
	}
	for what, h := range changed {
		if h == base {
			t.Errorf("changing the %s did not change the hash", what)
		}
	}
}
