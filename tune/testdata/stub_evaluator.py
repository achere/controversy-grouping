"""Deterministic stand-in for evaluate.sh in tests: lowers SIM_THRESHOLD by
0.10 per run and marks every new disagreement "ambiguous". Writes STOP when the
next value would fall below the bound's min.

Usage:  python tune/testdata/stub_evaluator.py <run_dir>
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import session as s  # noqa: E402

rd = Path(sys.argv[1]).resolve()
session, n = rd.parent.parent, int(rd.name)
cfg = s.load_config(session)
if (rd / "metrics.json").exists():
    s.append_reviews(session, [
        {"key": i["key"], "kind": i["kind"], "verdict": "ambiguous", "reason": "stub",
         "first_seen_run": n, "controversy_ids": s.item_ids(i)}
        for i in s.new_items(session, n, cfg["review_cap"])])
nxt = round(s.read_params_safe(session, n)["SIM_THRESHOLD"] - 0.10, 2)
if nxt < cfg["bounds"]["SIM_THRESHOLD"]["min"]:
    s.atomic_write(session / "STOP", "stub: SIM_THRESHOLD out of range\n")
else:
    s.atomic_write(s.params_path(session, s.next_param_number(session)),
                   json.dumps({"SIM_THRESHOLD": nxt, "proposed_by": "stub"}) + "\n")
