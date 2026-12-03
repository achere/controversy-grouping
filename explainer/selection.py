"""The format of a dataset's selection.json (spec 2026-12-03 §3): which records
the demo uses, their correct events, the story roles and the wording that
depends on the data. problems() checks the format only; check.py checks the
profile (sizes, similarities)."""
import json

KINDS = ("hlgd", "postgres")
WORDING_REQUIRED = ("record", "records", "subject", "grouped_by")
WORDING_OPTIONAL = ("records_described", "credit", "far_reason", "trap_reason")
COMPARE = ("anchor", "close", "far")


def load(path):
    return json.loads(path.read_text())


def _is_text(v):
    return isinstance(v, str) and v.strip() != ""


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def problems(sel):
    """Format problems, one line each; an empty list means well-formed."""
    out = []
    missing = [k for k in ("source", "wording", "events", "records", "roles") if k not in sel]
    if missing:
        return [f"selection.json lacks {', '.join(missing)}"]

    src = sel["source"]
    if src.get("kind") not in KINDS:
        out.append(f"source.kind must be one of {KINDS}, not {src.get('kind')!r}")
    elif src["kind"] == "postgres" and not _is_int(src.get("bg_rmpm_id")):
        out.append("source.bg_rmpm_id must be an integer for a postgres source")

    w = sel["wording"]
    for k in WORDING_REQUIRED:
        if not _is_text(w.get(k)):
            out.append(f"wording.{k} is required text")
    for k in w:
        if k not in WORDING_REQUIRED + WORDING_OPTIONAL:
            out.append(f"wording.{k} is not a known key ({', '.join(WORDING_REQUIRED + WORDING_OPTIONAL)})")
        elif k in WORDING_OPTIONAL and not _is_text(w[k]):
            out.append(f"wording.{k} must be text")

    keys = set()
    for i, e in enumerate(sel["events"]):
        if not (_is_text(e.get("key")) and _is_text(e.get("name")) and _is_int(e.get("color_slot"))):
            out.append(f"events[{i}] needs key, name (text) and color_slot (integer)")
        elif e["key"] in keys:
            out.append(f"duplicate event key {e['key']!r}")
        keys.add(e.get("key"))

    ids = set()
    for i, r in enumerate(sel["records"]):
        if not (_is_int(r.get("id")) and _is_text(r.get("event")) and _is_text(r.get("label"))):
            out.append(f"records[{i}] needs id (integer), event and label (text)")
            continue
        if r["id"] in ids:
            out.append(f"duplicate record id {r['id']}")
        ids.add(r["id"])
        if r["event"] not in keys:
            out.append(f"record {r['id']} has unknown event {r['event']!r}")

    roles = sel["roles"]
    for k in ("problem", "trap", "under_merge"):
        if roles.get(k) not in keys:
            out.append(f"roles.{k} must name an event, not {roles.get(k)!r}")
    compare = roles.get("compare")
    if not isinstance(compare, dict):
        out.append("roles.compare must be {anchor, close, far}")
    else:
        for k in COMPARE:
            if compare.get(k) not in ids:
                out.append(f"roles.compare.{k} must name a record id, not {compare.get(k)!r}")
    if "discussion" in roles:
        d = roles["discussion"]
        if not (isinstance(d, list) and len(d) == 2 and all(x in ids for x in d)):
            out.append("roles.discussion must be two record ids")
    return out
