"""Assertions for scripts/run_tuning_e2e.sh over a finished session."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import session as s  # noqa: E402

d = Path(sys.argv[1])
best = s.read_json(d / "best.json")["best"]
assert best and best["run"] == 2 and best["params"]["SIM_THRESHOLD"] == "0.85", best
assert best["recall"] == 1.0 and best["over_merged_pairs"] == 0, best
assert s.run_status(d, 1) == "scored", (s.run_dir(d, 1) / "failed.txt").read_text()
assert s.read_json(s.run_dir(d, 1) / "metrics.json")["recall"] == 0.75
m3 = s.read_json(s.run_dir(d, 3) / "metrics.json")
assert not m3["feasible"] and m3["over_merged_pairs"] == 3, m3
assert "converged" in (d / "STOP").read_text()
assert "over:g1|g2" in s.load_reviews(d)
assert "Points of contention" in (d / "report.md").read_text()
ids = {json.loads(line)["id"] for line in (d / "controversies.jsonl").read_text().splitlines()}
assert ids == {501, 502, 503, 504, 505, 506, 507}, ids
print("tuning e2e ok")
