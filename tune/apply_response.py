"""Validate the LLM's reply for one run and apply it to the session (spec §5):
append verdicts to reviews.jsonl, then write the next params file or STOP.
Nothing is written unless the whole reply is valid.

Usage:  <reply on stdin> | python apply_response.py <run_dir>
Env:    PROPOSED_BY — label stored in the params file (e.g. "pi:claude-sonnet-5")
"""
import json
import os
import re
import sys
from pathlib import Path

import session as s

VERDICTS = {
    "over_merge": {"unrelated", "curator_missed", "ambiguous"},
    "split": {"should_merge", "correctly_split", "ambiguous"},
}
FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


class ResponseError(ValueError):
    pass


def extract_json(text):
    m = FENCE.search(text)
    candidate = m.group(1) if m else None
    if candidate is None:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ResponseError("no JSON object in reply")
        candidate = text[start:end + 1]
    try:
        obj = json.loads(candidate)
    except json.JSONDecodeError as e:
        raise ResponseError(f"reply is not valid JSON: {e}") from None
    if not isinstance(obj, dict):
        raise ResponseError("reply JSON is not an object")
    return obj


def _reviews(obj, items, n):
    raw = obj.get("reviews") or []
    if not isinstance(raw, list):
        raise ResponseError("reviews must be a list")
    records, seen = [], set()
    for r in raw:
        if not isinstance(r, dict):
            raise ResponseError("each review must be an object")
        key = r.get("key")
        item = items.get(key)
        if item is None:
            raise ResponseError(f"review for {key!r}, which is not one of this run's new disagreements")
        if r.get("verdict") not in VERDICTS[item["kind"]]:
            raise ResponseError(f"{key}: verdict must be one of {sorted(VERDICTS[item['kind']])}")
        reason = str(r.get("reason", "")).strip()
        if not reason:
            raise ResponseError(f"{key}: reason is required")
        if key in seen:
            continue
        seen.add(key)
        records.append({"key": key, "kind": item["kind"], "verdict": r["verdict"], "reason": reason,
                        "first_seen_run": n, "controversy_ids": s.item_ids(item)})
    return records


def apply(session, n, reply, proposed_by):
    session = Path(session)
    cfg = s.load_config(session)
    obj = extract_json(reply)
    scored = (s.run_dir(session, n) / "metrics.json").exists()
    items = {i["key"]: i for i in s.new_items(session, n, cfg["review_cap"])} if scored else {}
    records = _reviews(obj, items, n)

    nxt, stop = obj.get("next_params"), obj.get("stop") is True
    if stop == (nxt is not None):
        raise ResponseError('exactly one of "next_params" (non-null) or "stop": true is required')
    rationale = str(obj.get("rationale", "")).strip()
    tuned = None
    if nxt is not None:
        if not isinstance(nxt, dict) or not nxt:
            raise ResponseError("next_params must be a non-empty object")
        if any(not k.isupper() for k in nxt):
            raise ResponseError("next_params may only contain parameter names")
        try:
            tuned = s.validate_params(nxt, cfg)
        except s.ParamError as e:
            raise ResponseError(str(e)) from None
        dup = s.find_duplicate(session, tuned, cfg)
        if dup is not None:
            raise ResponseError(f"that parameter set was already run as {dup:04d}; propose a different one")

    # Validation complete — only now touch the session.
    s.append_reviews(session, records)
    if tuned is None:
        s.atomic_write(session / "STOP", f"evaluator: {rationale}\n")
        return "stop"
    m = s.next_param_number(session)
    s.atomic_write(s.params_path(session, m), json.dumps(
        {**tuned, "rationale": rationale, "proposed_by": proposed_by}, indent=2) + "\n")
    return f"params:{m:04d}"


def main():
    rd = Path(sys.argv[1]).resolve()
    reply = sys.stdin.read()
    try:
        outcome = apply(rd.parent.parent, int(rd.name), reply, os.environ.get("PROPOSED_BY", "unknown"))
    except (ResponseError, s.ConfigError) as e:
        s.atomic_write(rd / "evaluator_error.txt", f"{e}\n\n--- reply ---\n{reply}")
        print(f"rejected: {e}", file=sys.stderr)
        sys.exit(1)
    (rd / "evaluator_error.txt").unlink(missing_ok=True)
    print(outcome)


if __name__ == "__main__":
    main()
