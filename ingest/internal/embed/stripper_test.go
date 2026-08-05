package embed

import "testing"

// The fake seed can't validate matching (hash embeddings, synthetic names), so
// these input->output pairs are the real acceptance criterion for the strip.
func TestEntityStripperClean(t *testing.T) {
	cases := []struct {
		name string // bg_rmpm_name
		in   string
		want string
	}{
		{"TESLA INC", "Tesla recalled 2M cars", "recalled 2M cars"},
		{"TESLA INC", "Tesla, Inc. announced a recall", "announced a recall"},
		{"TESLA INC", "Tesla's Autopilot probe", "Autopilot probe"},
		{"TESLA INC", "Tesla’s Autopilot probe", "Autopilot probe"}, // curly apostrophe
		// Non-suffixed multi-word name: stripped only as the full phrase,
		// never as a loose token, so "general" survives.
		{"GENERAL MOTORS", "the general mood soured", "the general mood soured"},
		{"GENERAL MOTORS", "General Motors faces a probe", "faces a probe"},
		// Degenerate name: core derives to empty -> full-phrase-only guard, so
		// the generic words "the"/"company" are not stripped.
		{"THE CO", "the company issued a statement", "the company issued a statement"},
		// Empty name: nothing to strip (still trims/collapses).
		{"", "Acme did X", "Acme did X"},
	}

	s := newEntityStripper()
	for _, c := range cases {
		if got := s.clean(c.in, c.name); got != c.want {
			t.Errorf("clean(%q, name=%q) = %q; want %q", c.in, c.name, got, c.want)
		}
	}
}
