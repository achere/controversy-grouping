"""Python copy of the embed stage's input building, so the explainer can show
the text the model actually reads. Ported from ingest/internal/embed/stripper.go
and contentHash in runner.go; build check 5 (spec §11) proves the copy exact by
recomputing each row's stored content_hash."""
import hashlib
import re

CORP_SUFFIXES = {
    "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LLC", "LLP",
    "LP", "LTD", "LIMITED", "PLC", "GROUP", "HOLDINGS", "HOLDING", "SA", "AG",
    "NV", "GMBH", "SE", "AB", "CLASS", "TRUST",
}
LEADING_ARTICLES = {"THE"}
CORE_STOPWORDS = {"THE", "AND", "OF"}
_WS_RUN = re.compile(r"[ \t]{2,}")
_INPUT_VERSION = re.compile(r'^const inputVersion = "([^"]*)"', re.M)


def _phrase(tokens):
    return r"[\s.,]+".join(re.escape(t) for t in tokens)


def _use_core(core, full):
    if not core or len(core) == len(full):
        return False
    if len(core) == 1 and (len(core[0]) < 2 or core[0].upper() in CORE_STOPWORDS):
        return False
    return True


def _matcher(name):
    full = name.split()
    if not full:
        return None
    core = full
    while core and core[0].upper() in LEADING_ARTICLES:
        core = core[1:]
    while core and core[-1].upper() in CORP_SUFFIXES:
        core = core[:-1]
    variants = [_phrase(full)]
    if _use_core(core, full):
        variants.append(_phrase(core))
    return re.compile(r"\b(?:" + "|".join(variants) + r")(?:['’]s)?\b\.?", re.I)


def clean(text, name):
    """Remove the business-group name from text, as the Go entity stripper does."""
    m = _matcher(name)
    if m is not None:
        text = m.sub(" ", text)
    return _WS_RUN.sub(" ", text).strip()


def build_input(title, body, name, max_tokens):
    """buildInput in ingest/internal/embed/runner.go: the text the model reads.
    Python slices code points, as Go's []rune does."""
    s = clean(title, name or "") + "\n\n" + clean(body, name or "")
    return s[:max_tokens * 4]


def content_hash(input_version, model, dims, embed_input):
    """contentHash in ingest/internal/embed/runner.go."""
    raw = "\x00".join([input_version, model, str(dims), embed_input])
    return hashlib.sha256(raw.encode()).hexdigest()


def parse_input_version(go_source):
    """The inputVersion constant from runner.go's source text."""
    m = _INPUT_VERSION.search(go_source)
    if not m:
        raise ValueError("no `const inputVersion = \"...\"` in the Go source")
    return m.group(1)
