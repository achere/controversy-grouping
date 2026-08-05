package embed

import (
	"regexp"
	"strings"
)

// corpSuffixes are trailing tokens dropped when deriving a company's "core"
// name (e.g. "TESLA INC" -> core "TESLA").
var corpSuffixes = map[string]bool{
	"INC": true, "INCORPORATED": true, "CORP": true, "CORPORATION": true,
	"CO": true, "COMPANY": true, "LLC": true, "LLP": true, "LP": true,
	"LTD": true, "LIMITED": true, "PLC": true, "GROUP": true,
	"HOLDINGS": true, "HOLDING": true, "SA": true, "AG": true, "NV": true,
	"GMBH": true, "SE": true, "AB": true, "CLASS": true, "TRUST": true,
}

// leadingArticles are dropped from the front when deriving the core.
var leadingArticles = map[string]bool{"THE": true}

// coreStopwords are single-token cores too generic to strip on their own; for
// these we fall back to full-phrase-only matching.
var coreStopwords = map[string]bool{"THE": true, "AND": true, "OF": true}

// wsRun collapses the space runs left behind after removals (not newlines, so
// title/body structure survives).
var wsRun = regexp.MustCompile(`[ \t]{2,}`)

// entityStripper removes a group's business-group name from row text before
// embedding. Compiled matchers are cached by raw name. Construct once per run
// with newEntityStripper and use from a SINGLE goroutine — the cache is not
// synchronized.
type entityStripper struct {
	cache map[string]*regexp.Regexp
}

func newEntityStripper() *entityStripper {
	return &entityStripper{cache: make(map[string]*regexp.Regexp)}
}

// clean removes occurrences of name from text (case-insensitive, multi-word,
// possessive-aware) and collapses the spaces left behind. Always trims/collapses
// even when nothing matched, preserving prior buildInput trimming behavior.
func (s *entityStripper) clean(text, name string) string {
	if re := s.matcher(name); re != nil {
		text = re.ReplaceAllString(text, " ")
	}
	text = wsRun.ReplaceAllString(text, " ")
	return strings.TrimSpace(text)
}

// matcher returns the cached compiled regex for name, building it on first use.
// Returns nil when name yields no usable pattern (empty / whitespace only).
func (s *entityStripper) matcher(name string) *regexp.Regexp {
	if re, ok := s.cache[name]; ok {
		return re
	}
	re := buildMatcher(name)
	s.cache[name] = re
	return re
}

// buildMatcher compiles a case-insensitive regex that matches the full company
// name and — when distinctive — its suffix-stripped core, on word boundaries,
// consuming an optional possessive and a trailing abbreviation period.
func buildMatcher(name string) *regexp.Regexp {
	full := strings.Fields(name)
	if len(full) == 0 {
		return nil
	}

	// Derive the core: drop a leading article and trailing corporate suffixes.
	core := full
	for len(core) > 0 && leadingArticles[strings.ToUpper(core[0])] {
		core = core[1:]
	}
	for len(core) > 0 && corpSuffixes[strings.ToUpper(core[len(core)-1])] {
		core = core[:len(core)-1]
	}

	variants := []string{phrasePattern(full)} // full phrase first (longest)
	if useCore(core, full) {
		variants = append(variants, phrasePattern(core))
	}

	// \b anchors, optional possessive, optional trailing abbreviation period.
	pattern := `(?i)\b(?:` + strings.Join(variants, "|") + `)(?:['` + "’" + `]s)?\b\.?`
	return regexp.MustCompile(pattern)
}

// useCore reports whether the suffix-stripped core is distinctive enough to
// strip on its own (vs. only as part of the full phrase). A single-token core
// must be >=2 chars and not a stopword; this is the precision guard against
// over-stripping ("THE CO" -> empty core -> full-phrase-only).
func useCore(core, full []string) bool {
	if len(core) == 0 || len(core) == len(full) {
		return false // nothing was stripped, or core == full: no separate variant
	}
	if len(core) == 1 {
		if len(core[0]) < 2 || coreStopwords[strings.ToUpper(core[0])] {
			return false
		}
	}
	return true
}

// phrasePattern builds a regex fragment matching the given tokens in order,
// separated by whitespace/comma/period runs. Tokens are literal (escaped).
func phrasePattern(tokens []string) string {
	parts := make([]string, len(tokens))
	for i, t := range tokens {
		parts[i] = regexp.QuoteMeta(t)
	}
	return strings.Join(parts, `[\s.,]+`)
}
