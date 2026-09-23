# Parameter-Tuning Harness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **Execution method (chosen):** Native. I implement the tasks myself in this session using superpowers:executing-plans, then one fresh reviewer on the most capable model checks the whole branch.
>
> **On approval:** copy this file verbatim to `docs/superpowers/plans/2026-09-23-param-tuning-harness.md` and commit it (`docs: implementation plan for parameter-tuning harness`) before Task 1.

**Goal:** A harness that runs the pipeline in a loop over one curated business group. Each run is scored deterministically against the curated grouping, and a headless LLM (`claude` or `pi`) proposes the next parameter set and reviews disagreements. The loop stops at the best recall that doesn't over-merge.

**Architecture:** Everything communicates through a session directory (`tuning/<session>/`). `harness.py` watches `params/`, runs `ingest -stage=graph` + `cluster.py` against a dedicated tuning DB, scores with `score.py`, and spawns `evaluate.sh <run_dir>` in the background. `evaluate.sh` pipes `build_prompt.py` → `$LLM` backend → `apply_response.py`, which writes the next `params/NNNN.json` or `STOP`. On stop, the harness writes `best.json` and runs `summarize.py` → `report.md`.

**Tech Stack:** Python 3.12 (uv, `package = false`, stdlib `unittest`), psycopg 3, bash, the existing Go `ingest` binary (`go run ./cmd/ingest`), `claude` / `pi` CLIs.

**Spec:** `docs/superpowers/specs/2026-09-23-param-tuning-harness-design.md`

**Deviations from the spec** (Task 9 records them in the spec):
- Evaluator modules sit flat in `tune/` (`tune/build_prompt.py`, `tune/apply_response.py`) instead of `tune/evaluator/`, so they can `import session`/`import score` without path hacks.
- The harness snapshots titles and bodies once, to `<session>/controversies.jsonl`. The evaluator and summariser read that file and **never connect to a database**. The spec had `build_prompt.py` fetching them from the tuning DB.

## Global Constraints

- Python `==3.12.*`; `tune/pyproject.toml` mirrors `cluster/pyproject.toml` (`[tool.uv] package = false`); the only third-party dependency is `psycopg[binary]`.
- Tests: stdlib `unittest`, run from `tune/` as `uv run python -m unittest -v` (same style as `cluster/test_stability.py`).
- Pipeline invocation follows `scripts/run_incremental.sh`: `(cd ingest && go run ./cmd/ingest -stage=…)`, `(cd cluster && uv run python cluster.py)`.
- Pipeline subprocesses always get `DATABASE_URL` **overwritten** from the tuning URL; it is never inherited.
- `LEIDEN_SEED` lives in `config.fixed` and is never tunable.
- `max_over_merged_pairs` (N) defaults to `0`.
- Over-merge item key: `over:<gA>|<gB>` (sorted curated-group pair). Split item key: `split:<group>`.
- Verdict enums: over_merge → `unrelated|curator_missed|ambiguous`; split → `should_merge|correctly_split|ambiguous`.
- Params files are `params/NNNN.json`, 4-digit zero-padded. UPPER_CASE keys are env vars; any other key is metadata.
- All writes to `params/`, `STOP`, `metrics.json`, `best.json` and `report.md` are atomic (write `.tmp`, then `os.replace`).
- Use the term **standalone** for a controversy alone in its cluster, in all prose.

## Review Focus

1. **A tunable set in the operator's shell** (e.g. `export KNN_K=50` left over) while the params file omits it. The run must use the pipeline default, not the shell value. → `pipeline_env` test in Task 8.
2. **An evaluator that exits 0 without writing params or `STOP`** (a custom or buggy evaluator). The harness must stop with a clear reason, not respawn it forever. → harness test in Task 7.
3. **A human drops a params file while the evaluator is still running.** The new file is run and the stale evaluator is killed, so its late proposal can't race. → harness test in Task 7.
4. **An LLM reply with prose around the JSON, a ```json fence, or nested objects.** It must still parse. → `extract_json` tests in Task 4.
5. **A curated CSV exported from Excel** (UTF-8 BOM, trailing spaces in the header or labels). It must load. → `read_curated` test in Task 1.

---

## File map

| File | Responsibility |
|---|---|
| `tune/pyproject.toml` | uv project for the harness |
| `tune/score.py` | Curated/cluster CSV IO + pure deterministic scoring |
| `tune/session.py` | Session-dir helpers: config, params validation, run listing, history, reviews, best run, stop rules, history table, texts, atomic write, `PipelineError` |
| `tune/build_prompt.py` | Evaluator prompt for one run |
| `tune/apply_response.py` | Validate LLM reply, append reviews, write next params / `STOP` |
| `tune/evaluate.sh` | The evaluator: build_prompt → `$LLM` → apply_response |
| `tune/llm/claude.sh`, `tune/llm/pi.sh` | Isolated headless LLM backends, stdin → stdout |
| `tune/summarize.py` | `report.md` (deterministic sections + optional LLM "Themes") |
| `tune/harness.py` | Watch loop, evaluator process management, stop, finish |
| `tune/tuning_db.py` | Preflight, reset, export clusters, snapshot texts (psycopg) |
| `tune/pipeline.py` | Real pipeline runner (`go run` + `uv run`) with env scrubbing |
| `tune/prepare.sh` | Build the tuning DB for one BG + embed |
| `tune/testdata/*` | Curated fixture, stub evaluator, fake LLM, e2e checker |
| `scripts/tuning_seed.sql`, `scripts/tuning_fixture_geometry.py`, `scripts/run_tuning_e2e.sh` | DEV-ONLY end-to-end run against compose Postgres + fake embedder |
| `tune/README.md` | Operator guide |

---

### Task 1: Scaffold `tune/` and the deterministic scorer

**Files:**
- Create: `tune/pyproject.toml`, `tune/score.py`, `tune/test_score.py`
- Modify: `.gitignore` (add `/tuning/`)

**Interfaces:**
- Produces:
  - `read_curated(path) -> dict[int, str]`, which raises `CuratedError`
  - `read_clusters(path) -> dict[int, int | None]`
  - `write_clusters(path, clusters: dict[int, int | None]) -> None`
  - `score(curated: dict[int, str], predicted: dict[int, int | None], max_over_merged: int) -> dict`. The returned dict has these keys: `precision, recall, over_merged_pairs, feasible, predicted_pairs, curated_pairs, true_pairs, predicted_clusters, curated_groups, unassigned: list[int], unknown: list[int], items: list[dict]`.
  - Each item is either `{"key","kind":"over_merge","pairs","groups":{g:[ids]}}` or `{"key","kind":"split","pairs","clusters":[[ids],…]}`, sorted by `(-pairs, key)`.

- [ ] **Step 1: Create the project**

`tune/pyproject.toml`:
```toml
[project]
name = "controversy-tune"
version = "0.1.0"
requires-python = "==3.12.*"
dependencies = [
    "psycopg[binary]",
]

[tool.uv]
package = false
```
Append `/tuning/` to `.gitignore`. Run `cd tune && uv lock`. Expected: `tune/uv.lock` is created.

- [ ] **Step 2: Write the failing tests** — `tune/test_score.py`

```python
"""Unit cover for the deterministic scorer. Standard library only.

Run from tune/:  uv run python -m unittest test_score -v
"""
import os
import tempfile
import unittest

from score import CuratedError, read_curated, read_clusters, score, write_clusters

# g1 = {1,2,3}, g2 = {4} standalone, g3 = {5,6}, g4 = {7} standalone
CURATED = {1: "g1", 2: "g1", 3: "g1", 4: "g2", 5: "g3", 6: "g3", 7: "g4"}


def keys(result):
    return [i["key"] for i in result["items"]]


class TestScore(unittest.TestCase):

    def test_identical_partition_is_perfect(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 11, 5: 12, 6: 12, 7: 13}
        r = score(CURATED, pred, 0)
        self.assertEqual((r["precision"], r["recall"]), (1.0, 1.0))
        self.assertEqual(r["over_merged_pairs"], 0)
        self.assertTrue(r["feasible"])
        self.assertEqual(r["items"], [])
        self.assertEqual((r["curated_pairs"], r["predicted_pairs"], r["true_pairs"]), (4, 4, 4))

    def test_pure_split_is_feasible_with_lower_recall(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 11, 5: 12, 6: 14, 7: 13}
        r = score(CURATED, pred, 0)
        self.assertEqual(r["precision"], 1.0)
        self.assertEqual(r["recall"], 0.75)
        self.assertTrue(r["feasible"])
        self.assertEqual(keys(r), ["split:g3"])
        self.assertEqual(r["items"][0]["pairs"], 1)
        self.assertEqual(r["items"][0]["clusters"], [[5], [6]])

    def test_pure_over_merge_is_infeasible_at_n0(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 10, 5: 12, 6: 12, 7: 13}
        r = score(CURATED, pred, 0)
        self.assertEqual(r["over_merged_pairs"], 3)
        self.assertEqual(r["precision"], 4 / 7)
        self.assertFalse(r["feasible"])
        self.assertEqual(keys(r), ["over:g1|g2"])
        self.assertEqual(r["items"][0]["groups"], {"g1": [1, 2, 3], "g2": [4]})

    def test_tolerance_n_makes_small_over_merge_feasible(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 10, 5: 12, 6: 12, 7: 13}
        self.assertTrue(score(CURATED, pred, 3)["feasible"])

    def test_split_and_over_merge_together(self):
        pred = {1: 10, 2: 10, 3: 11, 4: 11, 5: 12, 6: 12, 7: 13}
        r = score(CURATED, pred, 0)
        self.assertEqual(keys(r), ["split:g1", "over:g1|g2"])
        self.assertEqual(r["items"][0]["pairs"], 2)
        self.assertEqual(r["items"][1]["pairs"], 1)

    def test_three_group_blob_yields_three_pair_items(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 10, 5: 10, 6: 10, 7: 13}
        r = score(CURATED, pred, 0)
        overs = sorted(k for k in keys(r) if k.startswith("over:"))
        self.assertEqual(overs, ["over:g1|g2", "over:g1|g3", "over:g2|g3"])
        by_key = {i["key"]: i["pairs"] for i in r["items"]}
        self.assertEqual(by_key["over:g1|g3"], 6)
        self.assertEqual(r["over_merged_pairs"], 3 + 6 + 2)

    def test_keys_stable_when_cluster_ids_relabelled(self):
        a = {1: 10, 2: 10, 3: 10, 4: 10, 5: 12, 6: 14, 7: 13}
        b = {1: 99, 2: 99, 3: 99, 4: 99, 5: 7, 6: 8, 7: 3}
        self.assertEqual(score(CURATED, a, 0)["items"], score(CURATED, b, 0)["items"])

    def test_unassigned_ids_are_standalones(self):
        pred = {1: 10, 2: 10, 3: None, 4: 11, 5: 12, 6: 12, 7: 13}
        del pred[7]
        r = score(CURATED, pred, 0)
        self.assertEqual(r["unassigned"], [3, 7])
        self.assertEqual(keys(r), ["split:g1"])
        self.assertEqual(r["items"][0]["pairs"], 2)

    def test_unknown_ids_reported_and_ignored(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 11, 5: 12, 6: 12, 7: 13, 99: 10}
        r = score(CURATED, pred, 0)
        self.assertEqual(r["unknown"], [99])
        self.assertEqual(r["over_merged_pairs"], 0)

    def test_nothing_merged_has_precision_one(self):
        pred = {i: i for i in CURATED}
        r = score(CURATED, pred, 0)
        self.assertEqual(r["precision"], 1.0)
        self.assertEqual(r["recall"], 0.0)

    def test_all_standalone_curated_has_recall_one(self):
        cur = {1: "a", 2: "b"}
        self.assertEqual(score(cur, {1: 1, 2: 2}, 0)["recall"], 1.0)


class TestIO(unittest.TestCase):

    def write(self, text):
        fd, path = tempfile.mkstemp(suffix=".csv")
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        self.addCleanup(os.unlink, path)
        return path

    def test_read_curated(self):
        path = self.write("controversy_id,curated_group\n1,a\n2,a\n3,b\n")
        self.assertEqual(read_curated(path), {1: "a", 2: "a", 3: "b"})

    def test_read_curated_tolerates_excel_bom_and_spaces(self):
        path = self.write("﻿controversy_id , curated_group\n1, a \n2,a\n")
        self.assertEqual(read_curated(path), {1: "a", 2: "a"})

    def test_duplicate_curated_id_rejected(self):
        path = self.write("controversy_id,curated_group\n1,a\n1,b\n")
        with self.assertRaisesRegex(CuratedError, "more than once"):
            read_curated(path)

    def test_bad_header_rejected(self):
        path = self.write("id,group\n1,a\n")
        with self.assertRaisesRegex(CuratedError, "header"):
            read_curated(path)

    def test_empty_group_rejected(self):
        path = self.write("controversy_id,curated_group\n1,\n")
        with self.assertRaisesRegex(CuratedError, "empty"):
            read_curated(path)

    def test_clusters_round_trip_with_null(self):
        path = self.write("")
        write_clusters(path, {2: None, 1: 10})
        self.assertEqual(read_clusters(path), {1: 10, 2: None})


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 3: Run to verify failure**

Run: `cd tune && uv run python -m unittest test_score -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'score'`).

- [ ] **Step 4: Implement** — `tune/score.py`

```python
"""Deterministic scoring of one tuning run against the curated grouping.
Standard library only. See spec §4
(docs/superpowers/specs/2026-09-23-param-tuning-harness-design.md).

A pair of controversies is *predicted* if they share a cluster_id and
*curated* if they share a curated_group. Over-merging (predicted, not curated)
is the failure the tuning must avoid; splitting a curated group only costs
recall.
"""
import csv
from collections import defaultdict
from itertools import combinations


class CuratedError(ValueError):
    pass


def _pairs(n):
    return n * (n - 1) // 2


def _clean_header(reader):
    reader.fieldnames = [h.strip() for h in (reader.fieldnames or [])]


def read_curated(path):
    """controversy_id -> curated_group. utf-8-sig so an Excel export's BOM
    doesn't hide the first header."""
    out = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        _clean_header(reader)
        if not {"controversy_id", "curated_group"} <= set(reader.fieldnames):
            raise CuratedError(f"{path}: header must be controversy_id,curated_group")
        for row in reader:
            cid = int(row["controversy_id"])
            if cid in out:
                raise CuratedError(f"{path}: controversy {cid} appears more than once")
            group = (row["curated_group"] or "").strip()
            if not group:
                raise CuratedError(f"{path}: controversy {cid} has an empty curated_group")
            out[cid] = group
    return out


def read_clusters(path):
    """controversy_id -> cluster_id (None when the pipeline left it NULL)."""
    with open(path, newline="") as f:
        return {int(r["controversy_id"]): (int(r["cluster_id"]) if r["cluster_id"] else None)
                for r in csv.DictReader(f)}


def write_clusters(path, clusters):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["controversy_id", "cluster_id"])
        for cid in sorted(clusters):
            w.writerow([cid, "" if clusters[cid] is None else clusters[cid]])


def score(curated, predicted, max_over_merged):
    unknown = sorted(set(predicted) - set(curated))
    unassigned = sorted(c for c in curated if predicted.get(c) is None)

    # An unassigned controversy is its own predicted standalone.
    by_pred = defaultdict(lambda: defaultdict(list))   # predicted -> group -> ids
    by_group = defaultdict(lambda: defaultdict(list))  # group -> predicted -> ids
    for cid in sorted(curated):
        p = predicted.get(cid)
        label = ("c", p) if p is not None else ("u", cid)
        g = curated[cid]
        by_pred[label][g].append(cid)
        by_group[g][label].append(cid)

    predicted_pairs = sum(_pairs(sum(map(len, gs.values()))) for gs in by_pred.values())
    curated_pairs = sum(_pairs(sum(map(len, ps.values()))) for ps in by_group.values())
    true_pairs = sum(_pairs(len(ids)) for gs in by_pred.values() for ids in gs.values())
    over = predicted_pairs - true_pairs

    over_items = {}
    for gs in by_pred.values():
        for ga, gb in combinations(sorted(gs), 2):
            key = f"over:{ga}|{gb}"
            item = over_items.setdefault(
                key, {"key": key, "kind": "over_merge", "pairs": 0, "groups": {ga: [], gb: []}})
            item["pairs"] += len(gs[ga]) * len(gs[gb])
            item["groups"][ga].extend(gs[ga])
            item["groups"][gb].extend(gs[gb])
    for item in over_items.values():
        item["groups"] = {g: sorted(ids) for g, ids in item["groups"].items()}

    split_items = []
    for g, ps in by_group.items():
        if len(ps) > 1:
            n = sum(map(len, ps.values()))
            split_items.append({
                "key": f"split:{g}", "kind": "split",
                "pairs": _pairs(n) - sum(_pairs(len(v)) for v in ps.values()),
                "clusters": sorted(sorted(v) for v in ps.values()),
            })

    return {
        "precision": true_pairs / predicted_pairs if predicted_pairs else 1.0,
        "recall": true_pairs / curated_pairs if curated_pairs else 1.0,
        "over_merged_pairs": over,
        "feasible": over <= max_over_merged,
        "predicted_pairs": predicted_pairs,
        "curated_pairs": curated_pairs,
        "true_pairs": true_pairs,
        "predicted_clusters": len(by_pred),
        "curated_groups": len(by_group),
        "unassigned": unassigned,
        "unknown": unknown,
        "items": sorted([*over_items.values(), *split_items], key=lambda i: (-i["pairs"], i["key"])),
    }
```

- [ ] **Step 5: Run to verify pass**

Run: `cd tune && uv run python -m unittest test_score -v`
Expected: all tests pass.

- [ ] **Step 6: Commit**

```bash
git add .gitignore tune/pyproject.toml tune/uv.lock tune/score.py tune/test_score.py
git commit -m "feat: deterministic curated-grouping scorer for the tuning harness"
```

---

### Task 2: Session-directory helpers

**Files:**
- Create: `tune/session.py`, `tune/test_session.py`

**Interfaces:**
- Consumes: nothing (stdlib only).
- Produces (all used by later tasks):
  - `ConfigError`, `ParamError`, `PipelineError` (exception classes)
  - `load_config(session: Path) -> dict`, which fills in the defaults `max_over_merged_pairs=0`, `objective={"epsilon":0.005,"patience":5}`, `max_runs=40`, `fixed={}`, `review_cap=20` and `tuning_database_url_env="TUNING_DATABASE_URL"`
  - `curated_path(session, cfg) -> Path`
  - `validate_params(params: dict, cfg) -> dict[str, int|float]` and `effective_env(tuned, cfg) -> dict[str, str]`
  - `list_params(session) -> list[int]`, `params_path(session, n)`, `run_dir(session, n)`, `next_param_number(session) -> int`
  - `read_json(path)`, `read_params_safe(session, n) -> dict`, `atomic_write(path, text)`
  - `run_status(session, n) -> "pending"|"scored"|"failed"`
  - `history(session) -> list[dict]`. Each row is `{"run","params","status","metrics"?,"failed"?}`, and pending runs are excluded.
  - `find_duplicate(session, tuned, cfg, before=None) -> int | None`
  - `load_reviews(session) -> dict[str, dict]`, `append_reviews(session, records)`, `new_items(session, n, cap) -> list[dict]`, `item_ids(item) -> list[int]`
  - `best_run(rows) -> dict | None`, `runs_since_improvement(rows, epsilon) -> int | None`, `stop_reason(rows, cfg) -> str | None`
  - `history_table(rows, cfg) -> str`, `load_texts(session) -> dict[int, dict]`

- [ ] **Step 1: Write the failing tests** — `tune/test_session.py`

```python
"""Unit cover for session-directory helpers. Standard library only.

Run from tune/:  uv run python -m unittest test_session -v
"""
import json
import tempfile
import unittest
from pathlib import Path

import session as s

CONFIG = {
    "curated_csv": "curated.csv",
    "bg_rmpm_id": 500,
    "max_runs": 5,
    "objective": {"epsilon": 0.01, "patience": 2},
    "bounds": {
        "KNN_K": {"type": "int", "min": 5, "max": 100},
        "SIM_THRESHOLD": {"type": "float", "min": 0.3, "max": 0.95},
    },
    "fixed": {"LEIDEN_SEED": 42},
    "evaluator": {"cmd": ["true"]},
}


def make_session(config=CONFIG):
    d = Path(tempfile.mkdtemp())
    (d / "params").mkdir()
    (d / "config.json").write_text(json.dumps(config))
    return d


def scored(session, n, params, recall, feasible, items=()):
    s.atomic_write(s.params_path(session, n), json.dumps(params))
    s.atomic_write(s.run_dir(session, n) / "metrics.json", json.dumps({
        "precision": 1.0, "recall": recall, "over_merged_pairs": 0 if feasible else 3,
        "feasible": feasible, "items": list(items)}))


class TestConfigAndParams(unittest.TestCase):

    def test_defaults_filled(self):
        cfg = s.load_config(make_session({k: v for k, v in CONFIG.items()
                                          if k not in ("max_runs", "objective", "fixed")}))
        self.assertEqual(cfg["max_over_merged_pairs"], 0)
        self.assertEqual(cfg["max_runs"], 40)
        self.assertEqual(cfg["objective"], {"epsilon": 0.005, "patience": 5})
        self.assertEqual(cfg["review_cap"], 20)

    def test_missing_required_key(self):
        bad = dict(CONFIG); del bad["bounds"]
        with self.assertRaisesRegex(s.ConfigError, "bounds"):
            s.load_config(make_session(bad))

    def test_knob_both_tunable_and_fixed_rejected(self):
        bad = dict(CONFIG, fixed={"KNN_K": 25})
        with self.assertRaisesRegex(s.ConfigError, "both"):
            s.load_config(make_session(bad))

    def test_validate_params_types_and_metadata(self):
        cfg = s.load_config(make_session())
        out = s.validate_params({"KNN_K": 25.0, "SIM_THRESHOLD": 0.8, "rationale": "x"}, cfg)
        self.assertEqual(out, {"KNN_K": 25, "SIM_THRESHOLD": 0.8})
        self.assertIsInstance(out["KNN_K"], int)

    def test_validate_params_rejections(self):
        cfg = s.load_config(make_session())
        for params, msg in [({"KNN_K": 2}, "outside"), ({"KNN_K": 2.5}, "integer"),
                            ({"FOO": 1}, "not a tunable"), ({"LEIDEN_SEED": 1}, "fixed"),
                            ({"SIM_THRESHOLD": "0.8"}, "not a number"), ({"KNN_K": True}, "not a number")]:
            with self.subTest(params=params), self.assertRaisesRegex(s.ParamError, msg):
                s.validate_params(params, cfg)

    def test_effective_env_includes_fixed(self):
        cfg = s.load_config(make_session())
        self.assertEqual(s.effective_env({"KNN_K": 25}, cfg), {"LEIDEN_SEED": "42", "KNN_K": "25"})


class TestRunsAndHistory(unittest.TestCase):

    def test_list_params_ignores_tmp_and_junk(self):
        d = make_session()
        for name in ("0001.json", "0003.json", "0002.json.tmp", "notes.txt"):
            (d / "params" / name).write_text("{}")
        self.assertEqual(s.list_params(d), [1, 3])
        self.assertEqual(s.next_param_number(d), 4)

    def test_status_and_history(self):
        d = make_session()
        scored(d, 1, {"KNN_K": 25}, 0.5, True)
        s.atomic_write(s.params_path(d, 2), "not json")
        s.atomic_write(s.run_dir(d, 2) / "failed.txt", "invalid params: boom\n")
        s.atomic_write(s.params_path(d, 3), "{}")
        self.assertEqual([s.run_status(d, n) for n in (1, 2, 3)], ["scored", "failed", "pending"])
        rows = s.history(d)
        self.assertEqual([r["run"] for r in rows], [1, 2])
        self.assertEqual(rows[1]["params"], {})
        self.assertIn("boom", rows[1]["failed"])

    def test_find_duplicate(self):
        d = make_session(); cfg = s.load_config(d)
        s.atomic_write(s.params_path(d, 1), json.dumps({"KNN_K": 25, "rationale": "a"}))
        s.atomic_write(s.params_path(d, 2), json.dumps({"KNN_K": 25.0}))
        self.assertEqual(s.find_duplicate(d, {"KNN_K": 25}, cfg), 1)
        self.assertIsNone(s.find_duplicate(d, {"KNN_K": 25}, cfg, before=1))
        self.assertEqual(s.find_duplicate(d, {"KNN_K": 25}, cfg, before=2), 1)
        self.assertIsNone(s.find_duplicate(d, {"KNN_K": 26}, cfg))


class TestReviews(unittest.TestCase):

    def test_new_items_excludes_reviewed_and_caps(self):
        d = make_session()
        items = [{"key": k, "kind": "split", "pairs": 1, "clusters": [[1], [2]]} for k in ("a", "b", "c")]
        scored(d, 1, {}, 0.5, True, items)
        s.append_reviews(d, [{"key": "a", "verdict": "ambiguous"}])
        self.assertEqual([i["key"] for i in s.new_items(d, 1, 10)], ["b", "c"])
        self.assertEqual([i["key"] for i in s.new_items(d, 1, 1)], ["b"])

    def test_first_review_wins(self):
        d = make_session()
        s.append_reviews(d, [{"key": "a", "verdict": "unrelated"}])
        s.append_reviews(d, [{"key": "a", "verdict": "ambiguous"}])
        self.assertEqual(s.load_reviews(d)["a"]["verdict"], "unrelated")

    def test_item_ids(self):
        self.assertEqual(s.item_ids({"kind": "over_merge", "groups": {"a": [3, 1], "b": [2]}}), [1, 2, 3])
        self.assertEqual(s.item_ids({"kind": "split", "clusters": [[5], [4]]}), [4, 5])


class TestStopAndBest(unittest.TestCase):

    def rows(self, spec):
        return [{"run": i + 1, "status": "scored", "params": {},
                 "metrics": {"recall": r, "feasible": f, "over_merged_pairs": o}}
                for i, (r, f, o) in enumerate(spec)]

    def test_best_run_prefers_recall_then_fewer_over_then_earlier(self):
        rows = self.rows([(0.5, True, 0), (0.9, True, 1), (0.9, True, 0), (0.99, False, 5), (0.9, True, 0)])
        self.assertEqual(s.best_run(rows)["run"], 3)

    def test_best_run_none_when_nothing_feasible(self):
        self.assertIsNone(s.best_run(self.rows([(0.9, False, 3)])))

    def test_patience_only_counts_after_first_feasible(self):
        rows = self.rows([(0.9, False, 3)] * 4)
        self.assertIsNone(s.runs_since_improvement(rows, 0.01))
        cfg = s.load_config(make_session(dict(CONFIG, max_runs=99)))
        self.assertIsNone(s.stop_reason(rows, cfg))

    def test_converged_after_patience_runs_without_epsilon_gain(self):
        cfg = s.load_config(make_session(dict(CONFIG, max_runs=99)))
        rows = self.rows([(0.75, True, 0), (1.0, True, 0), (1.0, True, 0), (0.9, False, 3)])
        self.assertEqual(s.runs_since_improvement(rows, 0.01), 2)
        self.assertIn("converged", s.stop_reason(rows, cfg))

    def test_budget(self):
        cfg = s.load_config(make_session())
        self.assertIn("budget", s.stop_reason(self.rows([(0.1 * i, True, 0) for i in range(5)]), cfg))

    def test_failed_runs_count_toward_budget_and_patience(self):
        cfg = s.load_config(make_session())
        rows = self.rows([(0.5, True, 0)]) + [
            {"run": n, "status": "failed", "params": {}, "failed": "x"} for n in (2, 3)]
        self.assertIn("converged", s.stop_reason(rows, cfg))

    def test_history_table(self):
        cfg = s.load_config(make_session())
        rows = self.rows([(0.75, True, 0)])
        rows[0]["params"] = {"SIM_THRESHOLD": 0.9}
        rows[0]["metrics"]["precision"] = 1.0
        rows.append({"run": 2, "status": "failed", "params": {}, "failed": ""})
        table = s.history_table(rows, cfg)
        self.assertIn("| 0001 | default | 0.9 | 1.0000 | 0.7500 | 0 | yes |", table)
        self.assertIn("| 0002 | default | default | — | — | — | failed:  |", table)


class TestTexts(unittest.TestCase):

    def test_load_texts(self):
        d = make_session()
        (d / "controversies.jsonl").write_text(json.dumps({"id": 1, "title": "t", "body": "b"}) + "\n")
        self.assertEqual(s.load_texts(d), {1: {"title": "t", "body": "b"}})
        self.assertEqual(s.load_texts(make_session()), {})


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run to verify failure**

Run: `cd tune && uv run python -m unittest test_session -v`
Expected: FAIL (`No module named 'session'`).

- [ ] **Step 3: Implement** — `tune/session.py`

```python
"""Session-directory helpers shared by the harness, the evaluator and the
summariser. The session directory is the whole interface between them — see
spec §2 (docs/superpowers/specs/2026-09-23-param-tuning-harness-design.md).
Standard library only.
"""
import json
import os
import re
from pathlib import Path

DEFAULTS = {
    "max_over_merged_pairs": 0,
    "max_runs": 40,
    "fixed": {},
    "review_cap": 20,
    "tuning_database_url_env": "TUNING_DATABASE_URL",
}
DEFAULT_OBJECTIVE = {"epsilon": 0.005, "patience": 5}
PARAM_FILE = re.compile(r"^(\d{4})\.json$")
REVIEWS = "reviews.jsonl"
TEXTS = "controversies.jsonl"


class ConfigError(ValueError):
    pass


class ParamError(ValueError):
    pass


class PipelineError(RuntimeError):
    pass


# --- config and params -------------------------------------------------------

def load_config(session):
    raw = json.loads((Path(session) / "config.json").read_text())
    cfg = {**DEFAULTS, **raw}
    cfg["objective"] = {**DEFAULT_OBJECTIVE, **raw.get("objective", {})}
    for key in ("curated_csv", "bg_rmpm_id", "bounds", "evaluator"):
        if key not in cfg:
            raise ConfigError(f"config.json: missing {key!r}")
    for name, b in cfg["bounds"].items():
        if b.get("type") not in ("int", "float") or "min" not in b or "max" not in b:
            raise ConfigError(f"bounds.{name}: needs type (int|float), min and max")
        if name in cfg["fixed"]:
            raise ConfigError(f"{name} is both tunable (bounds) and fixed")
    if not cfg["evaluator"].get("cmd"):
        raise ConfigError("config.json: evaluator.cmd is required")
    return cfg


def curated_path(session, cfg):
    p = Path(cfg["curated_csv"])
    return p if p.is_absolute() else Path(session) / p


def validate_params(params, cfg):
    """The UPPER_CASE (env var) keys of a params file, checked against bounds and
    typed. Other keys are metadata and ignored. Raises ParamError."""
    out = {}
    for key, value in params.items():
        if not key.isupper():
            continue
        if key in cfg["fixed"]:
            raise ParamError(f"{key} is fixed at {cfg['fixed'][key]!r} and cannot be tuned")
        b = cfg["bounds"].get(key)
        if b is None:
            raise ParamError(f"{key} is not a tunable parameter (tunable: {', '.join(sorted(cfg['bounds']))})")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ParamError(f"{key}={value!r} is not a number")
        if b["type"] == "int":
            if isinstance(value, float) and not value.is_integer():
                raise ParamError(f"{key}={value!r} must be an integer")
            value = int(value)
        else:
            value = float(value)
        if not b["min"] <= value <= b["max"]:
            raise ParamError(f"{key}={value} is outside [{b['min']}, {b['max']}]")
        out[key] = value
    return out


def effective_env(tuned, cfg):
    """Env vars a run sets: fixed values plus the tuned ones, as strings."""
    return {k: str(v) for k, v in {**cfg["fixed"], **tuned}.items()}


# --- files -------------------------------------------------------------------

def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def read_json(path):
    return json.loads(Path(path).read_text())


def params_path(session, n):
    return Path(session) / "params" / f"{n:04d}.json"


def run_dir(session, n):
    return Path(session) / "runs" / f"{n:04d}"


def list_params(session):
    d = Path(session) / "params"
    if not d.is_dir():
        return []
    return sorted(int(m.group(1)) for p in d.iterdir() if (m := PARAM_FILE.match(p.name)))


def next_param_number(session):
    return max(list_params(session), default=0) + 1


def read_params_safe(session, n):
    """The params file as a dict, or {} if it is not a JSON object."""
    try:
        raw = read_json(params_path(session, n))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def run_status(session, n):
    rd = run_dir(session, n)
    if (rd / "metrics.json").exists():
        return "scored"
    if (rd / "failed.txt").exists():
        return "failed"
    return "pending"


def history(session):
    rows = []
    for n in list_params(session):
        status = run_status(session, n)
        if status == "pending":
            continue
        row = {"run": n, "params": read_params_safe(session, n), "status": status}
        if status == "scored":
            row["metrics"] = read_json(run_dir(session, n) / "metrics.json")
        else:
            row["failed"] = (run_dir(session, n) / "failed.txt").read_text().strip()
        rows.append(row)
    return rows


def find_duplicate(session, tuned, cfg, before=None):
    """Number of an existing params file with the same effective env, if any.
    `before` limits the search to files numbered below it."""
    target = effective_env(tuned, cfg)
    for n in list_params(session):
        if before is not None and n >= before:
            break
        try:
            other = validate_params(read_params_safe(session, n), cfg)
        except ParamError:
            continue
        if effective_env(other, cfg) == target:
            return n
    return None


# --- reviews -----------------------------------------------------------------

def load_reviews(session):
    path = Path(session) / REVIEWS
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                out.setdefault(r["key"], r)
    return out


def append_reviews(session, records):
    if not records:
        return
    with open(Path(session) / REVIEWS, "a") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


def new_items(session, n, cap):
    """This run's disagreement items not yet reviewed, largest first, capped."""
    metrics = read_json(run_dir(session, n) / "metrics.json")
    reviewed = load_reviews(session)
    return [i for i in metrics["items"] if i["key"] not in reviewed][:cap]


def item_ids(item):
    if item["kind"] == "over_merge":
        return sorted(c for ids in item["groups"].values() for c in ids)
    return sorted(c for ids in item["clusters"] for c in ids)


# --- stop rules and best run ---------------------------------------------------

def best_run(rows):
    feasible = [r for r in rows if r["status"] == "scored" and r["metrics"]["feasible"]]
    if not feasible:
        return None
    return min(feasible, key=lambda r: (-r["metrics"]["recall"], r["metrics"]["over_merged_pairs"], r["run"]))


def runs_since_improvement(rows, epsilon):
    """Runs since best feasible recall last improved by more than epsilon; None
    until the first feasible run (patience doesn't count before then)."""
    best, since = None, None
    for r in rows:
        m = r.get("metrics")
        if m and m["feasible"] and (best is None or m["recall"] > best + epsilon):
            best, since = m["recall"], 0
        elif since is not None:
            since += 1
    return since


def stop_reason(rows, cfg):
    if len(rows) >= cfg["max_runs"]:
        return f"budget: {len(rows)} runs reached max_runs={cfg['max_runs']}"
    eps, patience = cfg["objective"]["epsilon"], cfg["objective"]["patience"]
    since = runs_since_improvement(rows, eps)
    if since is not None and since >= patience:
        return f"converged: best feasible recall has not improved by more than {eps} in {since} runs"
    return None


# --- rendering ---------------------------------------------------------------

def history_table(rows, cfg):
    knobs = sorted(cfg["bounds"])
    head = ["run", *knobs, "precision", "recall", "over-merged pairs", "feasible"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        vals = [f"{r['run']:04d}", *(str(r["params"].get(k, "default")) for k in knobs)]
        if r["status"] == "scored":
            m = r["metrics"]
            vals += [f"{m['precision']:.4f}", f"{m['recall']:.4f}", str(m["over_merged_pairs"]),
                     "yes" if m["feasible"] else "no"]
        else:
            first = (r["failed"].splitlines() or [""])[0][:80]
            vals += ["—", "—", "—", f"failed: {first}"]
        lines.append("| " + " | ".join(vals) + " |")
    return "\n".join(lines)


def load_texts(session):
    """controversy id -> {"title", "body"} from the harness's snapshot."""
    path = Path(session) / TEXTS
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                out[r["id"]] = {"title": r["title"], "body": r["body"]}
    return out
```

- [ ] **Step 4: Run to verify pass**

Run: `cd tune && uv run python -m unittest -v`
Expected: all `test_score` and `test_session` tests pass.

- [ ] **Step 5: Commit**

```bash
git add tune/session.py tune/test_session.py
git commit -m "feat: session-directory helpers for the tuning harness"
```

---

### Task 3: Evaluator prompt builder

**Files:**
- Create: `tune/build_prompt.py`, `tune/test_build_prompt.py`

**Interfaces:**
- Consumes: from `session`: `load_config`, `history`, `history_table`, `new_items`, `load_reviews`, `load_texts`, `run_dir`, `read_json`.
- Produces:
  - `build_prompt(session: Path, n: int, retry_reason: str | None = None) -> str`
  - CLI: `python build_prompt.py <run_dir>`, which reads `EVALUATOR_RETRY_REASON` from the environment and prints the prompt.

- [ ] **Step 1: Write the failing tests** — `tune/test_build_prompt.py`

```python
"""Run from tune/:  uv run python -m unittest test_build_prompt -v"""
import json
import unittest

import session as s
from build_prompt import build_prompt
from test_session import make_session, scored

ITEM = {"key": "over:g1|g2", "kind": "over_merge", "pairs": 3,
        "groups": {"g1": [1], "g2": [4]}}


class TestBuildPrompt(unittest.TestCase):

    def setUp(self):
        self.d = make_session()
        (self.d / "controversies.jsonl").write_text(
            json.dumps({"id": 1, "title": "Oil spill", "body": "x" * 900 + "\nmore"}) + "\n"
            + json.dumps({"id": 4, "title": "Bonus row", "body": "pay"}) + "\n")
        scored(self.d, 1, {"SIM_THRESHOLD": 0.75}, 1.0, False, [ITEM])

    def test_contains_goal_bounds_history_and_item(self):
        p = build_prompt(self.d, 1)
        self.assertIn("over_merged_pairs ≤ 0", p)
        self.assertIn("SIM_THRESHOLD: float in [0.3, 0.95]", p)
        self.assertIn("LEIDEN_SEED=42", p)
        self.assertIn("| 0001 |", p)
        self.assertIn("### over:g1|g2", p)
        self.assertIn("[1] Oil spill", p)
        self.assertIn("x" * 500, p)                 # body truncated to 500 chars
        self.assertNotIn("x" * 501, p)
        self.assertIn('"next_params"', p)

    def test_reviewed_items_move_to_digest(self):
        s.append_reviews(self.d, [{"key": "over:g1|g2", "kind": "over_merge",
                                   "verdict": "unrelated", "reason": "different events"}])
        p = build_prompt(self.d, 1)
        self.assertNotIn("### over:g1|g2", p)
        self.assertIn("over:g1|g2: unrelated — different events", p)

    def test_failed_run_and_retry_reason(self):
        s.atomic_write(s.params_path(self.d, 2), json.dumps({"KNN_K": 5}))
        s.atomic_write(s.run_dir(self.d, 2) / "failed.txt", "pipeline failed: exit 1\n")
        p = build_prompt(self.d, 2, retry_reason="that parameter set was already run as 0001")
        self.assertIn("This run failed", p)
        self.assertIn("pipeline failed: exit 1", p)
        self.assertIn("already run as 0001", p)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run to verify failure**

Run: `cd tune && uv run python -m unittest test_build_prompt -v`
Expected: FAIL (`No module named 'build_prompt'`).

- [ ] **Step 3: Implement** — `tune/build_prompt.py`

```python
"""Build the evaluator prompt for one run (spec §5). Reads only the session
directory and writes the prompt to stdout.

Usage:  python build_prompt.py <run_dir>
Env:    EVALUATOR_RETRY_REASON — why the previous attempt was rejected (optional)
"""
import json
import os
import sys
from pathlib import Path

import session as s

BODY_CHARS = 500

KNOB_HINTS = """\
- SIM_THRESHOLD: minimum cosine similarity for a graph edge. Higher → fewer edges → less merging.
- KNN_K: nearest neighbours considered per controversy. Higher → more candidate edges → more merging.
- LEIDEN_RESOLUTION: CPM resolution; a community must be denser than this. Higher → smaller,
  tighter clusters → less merging. Keep it below typical edge weights (≥ SIM_THRESHOLD)."""

REPLY_SCHEMA = """\
{
  "reviews": [{"key": "<item key>", "verdict": "<verdict>", "reason": "<one line>"}],
  "next_params": {"<PARAM>": <value>, ...} or null,
  "stop": false,
  "rationale": "<why these parameters / why stop>"
}"""


def _line(cid, texts):
    t = texts.get(cid, {"title": "(text unavailable)", "body": ""})
    body = " ".join(t["body"][:BODY_CHARS].split())
    return f"- [{cid}] {t['title']} — {body}"


def _render_item(item, texts):
    out = [f"### {item['key']}  ({item['kind']}, {item['pairs']} pairs)"]
    if item["kind"] == "over_merge":
        out.append("The pipeline put these curated groups together:")
        for g, ids in item["groups"].items():
            out.append(f"Curated group {g}:")
            out += [_line(c, texts) for c in ids]
    else:
        out.append("The curator grouped these together; the pipeline split them:")
        for i, ids in enumerate(item["clusters"], 1):
            out.append(f"Predicted cluster {i}:")
            out += [_line(c, texts) for c in ids]
    return "\n".join(out)


def build_prompt(session, n, retry_reason=None):
    session = Path(session)
    cfg = s.load_config(session)
    rows = s.history(session)
    rd = s.run_dir(session, n)

    bounds = "\n".join(f"- {k}: {b['type']} in [{b['min']}, {b['max']}]"
                       for k, b in sorted(cfg["bounds"].items()))
    fixed = ", ".join(f"{k}={v}" for k, v in sorted(cfg["fixed"].items())) or "(none)"

    if (rd / "metrics.json").exists():
        m = s.read_json(rd / "metrics.json")
        this_run = (f"precision {m['precision']:.4f}, recall {m['recall']:.4f}, "
                    f"over-merged pairs {m['over_merged_pairs']} (limit {cfg['max_over_merged_pairs']}), "
                    f"feasible: {'yes' if m['feasible'] else 'no'}, "
                    f"predicted clusters {m.get('predicted_clusters', '?')}, "
                    f"curated groups {m.get('curated_groups', '?')}, "
                    f"unassigned {len(m.get('unassigned', []))}, unknown {len(m.get('unknown', []))}")
        items = s.new_items(session, n, cfg["review_cap"])
    else:
        this_run = "This run failed:\n" + (rd / "failed.txt").read_text().strip()
        items = []

    texts = s.load_texts(session)
    rendered = "\n\n".join(_render_item(i, texts) for i in items) or "(none new this run)"
    digest = "\n".join(f"- {k}: {r['verdict']} — {r.get('reason', '')}"
                       for k, r in sorted(s.load_reviews(session).items())) or "(none)"
    retry = (f"\n## Your previous reply was rejected\n{retry_reason}\nFix that and reply again.\n"
             if retry_reason else "")

    return f"""You are tuning a controversy-clustering pipeline for one business group against a
human-curated grouping of the same controversies.

## Goal
Maximise recall subject to over_merged_pairs ≤ {cfg['max_over_merged_pairs']}.
Over-merging (putting together controversies the curator kept apart) is a failure.
Under-merging (splitting a curated group) is acceptable but costs recall.
Runs used: {len(rows)} of {cfg['max_runs']}.

## Tunable parameters (propose only these, within bounds)
{bounds}
Fixed (never propose): {fixed}
{KNOB_HINTS}

## Run history
{s.history_table(rows, cfg)}

## This run: {n:04d}
{this_run}

## Disagreements to review
For each item give a verdict and a one-line reason grounded in the texts.
- over_merge: "unrelated" (pipeline wrong), "curator_missed" (they belong together), "ambiguous"
- split: "should_merge" (pipeline too cautious), "correctly_split" (curator over-grouped), "ambiguous"

{rendered}

## Verdicts already recorded
{digest}
{retry}
## Reply
Reply with ONLY one JSON object, no other text:
{REPLY_SCHEMA}
Set "next_params" to a parameter set not already in the run history, or set it to null
and "stop": true if further runs cannot improve recall without over-merging.
"""


def main():
    rd = Path(sys.argv[1]).resolve()
    sys.stdout.write(build_prompt(rd.parent.parent, int(rd.name),
                                  os.environ.get("EVALUATOR_RETRY_REASON") or None))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run to verify pass**

Run: `cd tune && uv run python -m unittest -v`
Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add tune/build_prompt.py tune/test_build_prompt.py
git commit -m "feat: evaluator prompt builder for the tuning harness"
```

---

### Task 4: Apply and validate the LLM response

**Files:**
- Create: `tune/apply_response.py`, `tune/test_apply_response.py`

**Interfaces:**
- Consumes: from `session`: `load_config`, `new_items`, `item_ids`, `validate_params`, `find_duplicate`, `append_reviews`, `atomic_write`, `params_path`, `next_param_number`, `run_dir`, `ParamError`, `ConfigError`.
- Produces:
  - `ResponseError`
  - `extract_json(text) -> dict`
  - `apply(session, n, reply, proposed_by) -> str`. It returns `"params:NNNN"` or `"stop"`, and it writes nothing if validation fails.
  - CLI: `python apply_response.py <run_dir>`, which reads the reply on stdin and the label from env `PROPOSED_BY`. On rejection it writes `evaluator_error.txt` (first line: the reason) and exits 1. On success it deletes any stale `evaluator_error.txt`.

- [ ] **Step 1: Write the failing tests** — `tune/test_apply_response.py`

```python
"""Run from tune/:  uv run python -m unittest test_apply_response -v"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

import session as s
from apply_response import ResponseError, apply, extract_json
from test_session import make_session, scored

ITEMS = [{"key": "over:g1|g2", "kind": "over_merge", "pairs": 3, "groups": {"g1": [1], "g2": [4]}},
         {"key": "split:g3", "kind": "split", "pairs": 1, "clusters": [[5], [6]]}]


def reply(**kw):
    body = {"reviews": [], "next_params": {"SIM_THRESHOLD": 0.8}, "stop": False, "rationale": "r"}
    body.update(kw)
    return json.dumps(body)


class TestExtract(unittest.TestCase):

    def test_bare_prose_and_fence(self):
        self.assertEqual(extract_json('{"a": {"b": 1}}'), {"a": {"b": 1}})
        self.assertEqual(extract_json('Sure! {"a": {"b": 1}} Hope it helps.'), {"a": {"b": 1}})
        self.assertEqual(extract_json('Here:\n```json\n{"a": {"b": 1}}\n```\nDone'), {"a": {"b": 1}})

    def test_garbage(self):
        for text in ("no json here", "{not json}", "[1, 2]"):
            with self.subTest(text=text), self.assertRaises(ResponseError):
                extract_json(text)


class TestApply(unittest.TestCase):

    def setUp(self):
        self.d = make_session()
        scored(self.d, 1, {"SIM_THRESHOLD": 0.9}, 0.75, True, ITEMS)

    def test_writes_next_params_and_reviews(self):
        out = apply(self.d, 1, reply(reviews=[
            {"key": "over:g1|g2", "verdict": "unrelated", "reason": "different events"}]), "pi:m")
        self.assertEqual(out, "params:0002")
        p = s.read_json(s.params_path(self.d, 2))
        self.assertEqual(p, {"SIM_THRESHOLD": 0.8, "rationale": "r", "proposed_by": "pi:m"})
        r = s.load_reviews(self.d)["over:g1|g2"]
        self.assertEqual((r["kind"], r["first_seen_run"], r["controversy_ids"]), ("over_merge", 1, [1, 4]))

    def test_stop(self):
        self.assertEqual(apply(self.d, 1, reply(next_params=None, stop=True, rationale="done"), "x"), "stop")
        self.assertEqual((self.d / "STOP").read_text(), "evaluator: done\n")

    def test_rejections_write_nothing(self):
        cases = [
            (reply(reviews=[{"key": "over:zz|yy", "verdict": "unrelated", "reason": "x"}]), "not one of"),
            (reply(reviews=[{"key": "split:g3", "verdict": "unrelated", "reason": "x"}]), "verdict"),
            (reply(reviews=[{"key": "split:g3", "verdict": "should_merge", "reason": ""}]), "reason"),
            (reply(next_params={"SIM_THRESHOLD": 2.0}), "outside"),
            (reply(next_params={"LEIDEN_SEED": 1}), "fixed"),
            (reply(next_params={"rationale": "x"}), "parameter names"),
            (reply(next_params=None, stop=False), "exactly one"),
            (reply(stop=True), "exactly one"),
            (reply(next_params={"SIM_THRESHOLD": 0.9}), "already run as 0001"),
        ]
        for text, msg in cases:
            with self.subTest(msg=msg), self.assertRaisesRegex(ResponseError, msg):
                apply(self.d, 1, text, "x")
        self.assertEqual(s.list_params(self.d), [1])
        self.assertEqual(s.load_reviews(self.d), {})
        self.assertFalse((self.d / "STOP").exists())

    def test_duplicate_review_in_one_reply_kept_once(self):
        rv = {"key": "split:g3", "verdict": "should_merge", "reason": "same"}
        apply(self.d, 1, reply(reviews=[rv, dict(rv, verdict="ambiguous")]), "x")
        lines = (self.d / "reviews.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)

    def test_failed_run_accepts_params_without_reviews(self):
        s.atomic_write(s.params_path(self.d, 2), json.dumps({"KNN_K": 5}))
        s.atomic_write(s.run_dir(self.d, 2) / "failed.txt", "pipeline failed\n")
        self.assertEqual(apply(self.d, 2, reply(), "x"), "params:0003")

    def test_cli_writes_error_file_and_exits_1(self):
        rd = s.run_dir(self.d, 1)
        here = Path(__file__).resolve().parent
        r = subprocess.run([sys.executable, str(here / "apply_response.py"), str(rd)],
                           input="nonsense", text=True, capture_output=True)
        self.assertEqual(r.returncode, 1)
        self.assertTrue((rd / "evaluator_error.txt").read_text().startswith("no JSON object"))
        r = subprocess.run([sys.executable, str(here / "apply_response.py"), str(rd)],
                           input=reply(), text=True, capture_output=True, env={"PROPOSED_BY": "t", "PATH": ""})
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "params:0002"))
        self.assertFalse((rd / "evaluator_error.txt").exists())


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run to verify failure**

Run: `cd tune && uv run python -m unittest test_apply_response -v`
Expected: FAIL (`No module named 'apply_response'`).

- [ ] **Step 3: Implement** — `tune/apply_response.py`

```python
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
```

- [ ] **Step 4: Run to verify pass**

Run: `cd tune && uv run python -m unittest -v`
Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add tune/apply_response.py tune/test_apply_response.py
git commit -m "feat: validate and apply evaluator LLM responses"
```

---

### Task 5: `evaluate.sh`, the claude/pi backends, and test doubles

**Files:**
- Create: `tune/evaluate.sh`, `tune/llm/claude.sh`, `tune/llm/pi.sh`, `tune/testdata/fake_llm.sh`, `tune/testdata/stub_evaluator.py`, `tune/test_evaluate.py`

**Interfaces:**
- Consumes: `build_prompt.py` and `apply_response.py` CLIs, plus `session` helpers (stub).
- Produces:
  - `tune/evaluate.sh <run_dir>`: env `LLM` (backend path, relative to the repo root) and `MODEL`. It sets `PROPOSED_BY=<backend basename>:<MODEL>`.
  - Backends: prompt on stdin, reply on stdout. `claude.sh` needs `MODEL`; `pi.sh` needs `MODEL` and `PROVIDER`.
  - `tune/testdata/stub_evaluator.py <run_dir>`: deterministic. It lowers `SIM_THRESHOLD` by 0.10, marks every new item `ambiguous`, and writes `STOP` when the next value would drop below the bound's min. Used by Task 7 and Task 9.
  - `tune/testdata/fake_llm.sh`: prints `$FAKE_LLM_REPLY`.

- [ ] **Step 1: Write the failing test** — `tune/test_evaluate.py`

```python
"""Exercises evaluate.sh end to end with a fake LLM backend.
Run from tune/:  uv run python -m unittest test_evaluate -v"""
import json
import os
import subprocess
import unittest
from pathlib import Path

import session as s
from test_session import make_session, scored

TUNE = Path(__file__).resolve().parent
REPO = TUNE.parent


class TestEvaluateSh(unittest.TestCase):

    def run_eval(self, d, reply_text):
        env = dict(os.environ, LLM="tune/testdata/fake_llm.sh", MODEL="m", FAKE_LLM_REPLY=reply_text)
        return subprocess.run([str(TUNE / "evaluate.sh"), str(s.run_dir(d, 1))],
                              cwd=REPO, env=env, capture_output=True, text=True)

    def test_good_reply_writes_params_with_label(self):
        d = make_session()
        scored(d, 1, {"SIM_THRESHOLD": 0.9}, 0.75, True)
        r = self.run_eval(d, json.dumps({"reviews": [], "next_params": {"SIM_THRESHOLD": 0.8},
                                         "stop": False, "rationale": "go"}))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(s.read_json(s.params_path(d, 2))["proposed_by"], "fake_llm:m")

    def test_bad_reply_fails(self):
        d = make_session()
        scored(d, 1, {"SIM_THRESHOLD": 0.9}, 0.75, True)
        r = self.run_eval(d, "I refuse")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue((s.run_dir(d, 1) / "evaluator_error.txt").exists())

    def test_missing_llm_env_fails(self):
        d = make_session()
        scored(d, 1, {"SIM_THRESHOLD": 0.9}, 0.75, True)
        env = {k: v for k, v in os.environ.items() if k != "LLM"}
        r = subprocess.run([str(TUNE / "evaluate.sh"), str(s.run_dir(d, 1))],
                           cwd=REPO, env=env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("LLM", r.stderr)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run to verify failure**

Run: `cd tune && uv run python -m unittest test_evaluate -v`
Expected: FAIL (`evaluate.sh` not found).

- [ ] **Step 3: Implement the scripts**

`tune/evaluate.sh`:
```bash
#!/usr/bin/env bash
# The tuning evaluator (spec §5): build the prompt for one run, send it to the
# LLM backend named by $LLM, validate and apply the reply.
#
# Usage:  LLM=tune/llm/pi.sh MODEL=... tune/evaluate.sh <run_dir>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
run_dir="$(cd "$1" && pwd)"
: "${LLM:?LLM must name a backend script, e.g. tune/llm/pi.sh}"

export PROPOSED_BY="$(basename "$LLM" .sh):${MODEL:-default}"
uv run --quiet --project "$here" python "$here/build_prompt.py" "$run_dir" \
    | "$LLM" \
    | uv run --quiet --project "$here" python "$here/apply_response.py" "$run_dir"
```

`tune/llm/claude.sh`:
```bash
#!/usr/bin/env bash
# Headless Claude backend: prompt on stdin, reply on stdout. Isolated from the
# operator's CLAUDE.md, hooks, skills, plugins and MCP servers: --safe-mode,
# no tools, an explicit system prompt, run from an empty directory. (--bare is
# avoided: it skips keychain reads, which breaks OAuth logins.)
set -euo pipefail
: "${MODEL:?MODEL is required}"
prompt="$(cat)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
printf '%s' "$prompt" | claude -p --model "$MODEL" --output-format text \
    --tools "" --safe-mode --strict-mcp-config --no-session-persistence \
    --system-prompt "You are a careful evaluator. Follow the instructions in the user message exactly and reply with only what it asks for."
```

`tune/llm/pi.sh`:
```bash
#!/usr/bin/env bash
# Headless pi backend: prompt on stdin, reply on stdout. No tools, no session,
# no context files, skills, extensions or prompt templates; run from an empty
# directory so no project AGENTS.md/CLAUDE.md is picked up.
set -euo pipefail
: "${MODEL:?MODEL is required}"
: "${PROVIDER:?PROVIDER is required}"
prompt="$(cat)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
pi -p --provider "$PROVIDER" --model "$MODEL" \
    --no-tools --no-session --no-context-files --no-skills --no-extensions \
    --no-prompt-templates --no-themes --offline \
    --system-prompt "You are a careful evaluator. Follow the instructions in the user message exactly and reply with only what it asks for." \
    -- "$prompt"
```

`tune/testdata/fake_llm.sh`:
```bash
#!/usr/bin/env bash
# Test double for an LLM backend: swallow the prompt, print $FAKE_LLM_REPLY.
cat >/dev/null
printf '%s' "${FAKE_LLM_REPLY:-}"
```

`tune/testdata/stub_evaluator.py`:
```python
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
```

Run: `chmod +x tune/evaluate.sh tune/llm/*.sh tune/testdata/fake_llm.sh`

Before relying on `--offline`, `--no-prompt-templates` and `--no-themes`, check each against `pi --help`. They were listed in pi's help on 2026-09-23. Drop any that a newer pi rejects.

- [ ] **Step 4: Run to verify pass**

Run: `cd tune && uv run python -m unittest -v`
Expected: all tests pass.

- [ ] **Step 5: Isolation smoke test for both real backends** (manual; needs working `claude` and `pi` logins)

```bash
echo 'Reply only with {"ok":1}' | MODEL=sonnet tune/llm/claude.sh
echo 'Reply only with {"ok":1}' | PROVIDER=anthropic MODEL=claude-sonnet-5 tune/llm/pi.sh
```
Expected: each prints exactly `{"ok":1}`, with no banner, tool chatter or injected-context text. If `claude --safe-mode` breaks auth, report it and don't work around it silently.

- [ ] **Step 6: Commit**

```bash
git add tune/evaluate.sh tune/llm tune/testdata/fake_llm.sh tune/testdata/stub_evaluator.py tune/test_evaluate.py
git commit -m "feat: evaluate.sh with isolated claude and pi LLM backends"
```

---

### Task 6: End-of-session report

**Files:**
- Create: `tune/summarize.py`, `tune/test_summarize.py`

**Interfaces:**
- Consumes: from `session`: `load_config`, `history`, `best_run`, `load_reviews`, `load_texts`, `history_table`, `atomic_write`.
- Produces:
  - `render_report(session, prose: str | None) -> str`
  - `summary_prompt(report: str) -> str`
  - `appearances(rows) -> Counter`
  - CLI: `python summarize.py <session>`. It uses env `LLM`, which is optional. It always writes `report.md` and exits 0 even if the LLM fails.

- [ ] **Step 1: Write the failing tests** — `tune/test_summarize.py`

```python
"""Run from tune/:  uv run python -m unittest test_summarize -v"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import session as s
from summarize import render_report
from test_session import make_session, scored

TUNE = Path(__file__).resolve().parent
ITEM = {"key": "over:g1|g2", "kind": "over_merge", "pairs": 3, "groups": {"g1": [1], "g2": [4]}}
SPLIT = {"key": "split:g3", "kind": "split", "pairs": 1, "clusters": [[5], [6]]}


class TestSummarize(unittest.TestCase):

    def setUp(self):
        self.d = make_session()
        (self.d / "controversies.jsonl").write_text(
            json.dumps({"id": 1, "title": "Oil spill", "body": ""}) + "\n"
            + json.dumps({"id": 4, "title": "Spill cleanup bonus", "body": ""}) + "\n")
        scored(self.d, 1, {"SIM_THRESHOLD": 0.85}, 1.0, True, [SPLIT])
        scored(self.d, 2, {"SIM_THRESHOLD": 0.75}, 1.0, False, [ITEM, SPLIT])
        scored(self.d, 3, {"SIM_THRESHOLD": 0.65}, 1.0, False, [ITEM])
        s.append_reviews(self.d, [
            {"key": "over:g1|g2", "kind": "over_merge", "verdict": "curator_missed",
             "reason": "cleanup bonus is part of the spill story", "controversy_ids": [1, 4]},
            {"key": "split:g3", "kind": "split", "verdict": "should_merge",
             "reason": "same event", "controversy_ids": [5, 6]}])
        (self.d / "STOP").write_text("converged: …\n")

    def test_deterministic_sections(self):
        r = render_report(self.d, None)
        self.assertIn("## Winner", r)
        self.assertIn("run 0001", r)
        self.assertIn("converged", r)
        contention = r.split("## Points of contention")[1].split("## Known pipeline weaknesses")[0]
        self.assertIn("over:g1|g2 — curator_missed (seen in 2 runs)", contention)
        self.assertIn("Spill cleanup bonus", contention)
        weaknesses = r.split("## Known pipeline weaknesses")[1]
        self.assertIn("split:g3 — should_merge (seen in 2 runs)", weaknesses)
        self.assertIn("(LLM summary unavailable)", r)

    def test_no_feasible_run(self):
        d = make_session()
        scored(d, 1, {}, 1.0, False)
        self.assertIn("No feasible run", render_report(d, None))

    def test_cli_with_failing_llm_still_writes_report(self):
        env = dict(os.environ, LLM="/bin/false")
        r = subprocess.run([sys.executable, str(TUNE / "summarize.py"), str(self.d)],
                           env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("(LLM summary unavailable)", (self.d / "report.md").read_text())

    def test_cli_with_llm_includes_prose(self):
        env = dict(os.environ, LLM=str(TUNE / "testdata" / "fake_llm.sh"), FAKE_LLM_REPLY="- theme one")
        subprocess.run([sys.executable, str(TUNE / "summarize.py"), str(self.d)], env=env, check=True)
        self.assertIn("- theme one", (self.d / "report.md").read_text())


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run to verify failure**

Run: `cd tune && uv run python -m unittest test_summarize -v`
Expected: FAIL (`No module named 'summarize'`).

- [ ] **Step 3: Implement** — `tune/summarize.py`

```python
"""End-of-session report (spec §7): winner, run history, points of contention
for the curator, known pipeline weaknesses, and an optional LLM-written
"Themes" section. Always writes report.md, even when the LLM is unavailable.

Usage:  python summarize.py <session>
Env:    LLM — backend script (prompt on stdin, reply on stdout); optional
"""
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

import session as s

REPO = Path(__file__).resolve().parent.parent
CONTENTION = {"curator_missed", "correctly_split", "ambiguous"}
LLM_TIMEOUT_S = 600


def appearances(rows):
    return Counter(i["key"] for r in rows if r["status"] == "scored" for i in r["metrics"]["items"])


def _review_block(reviews, counts, texts):
    out = []
    for key, r in sorted(reviews, key=lambda kv: (-counts[kv[0]], kv[0])):
        out.append(f"### {key} — {r['verdict']} (seen in {counts[key]} runs)")
        out.append(r.get("reason", ""))
        out += [f"- [{c}] {texts.get(c, {}).get('title', '(text unavailable)')}"
                for c in r.get("controversy_ids", [])]
        out.append("")
    return "\n".join(out) or "(none)\n"


def render_report(session, prose):
    session = Path(session)
    cfg = s.load_config(session)
    rows = s.history(session)
    best = s.best_run(rows)
    reviews = s.load_reviews(session)
    texts = s.load_texts(session)
    counts = appearances(rows)
    stop = (session / "STOP").read_text().strip() if (session / "STOP").exists() else "(still running)"

    if best:
        m = best["metrics"]
        winner = (f"run {best['run']:04d} — params {m.get('params', best['params'])}\n\n"
                  f"precision {m['precision']:.4f}, recall {m['recall']:.4f}, "
                  f"over-merged pairs {m['over_merged_pairs']}")
    else:
        winner = f"No feasible run (no run had over-merged pairs ≤ {cfg['max_over_merged_pairs']})."

    contention = [(k, r) for k, r in reviews.items() if r["verdict"] in CONTENTION]
    weaknesses = [(k, r) for k, r in reviews.items() if r["verdict"] not in CONTENTION]
    return f"""# Tuning report — business group {cfg['bg_rmpm_id']}

Stopped: {stop}

## Winner
{winner}

## Run history
{s.history_table(rows, cfg)}

## Points of contention for the curator
Disagreements where the reviewer sided against, or was unsure about, the curated grouping.

{_review_block(contention, counts, texts)}
## Known pipeline weaknesses
Disagreements where the reviewer sided with the curated grouping.

{_review_block(weaknesses, counts, texts)}
## Themes
{prose or "(LLM summary unavailable)"}
"""


def summary_prompt(report):
    return ("Below is the report of a clustering-parameter tuning session. Write the body of its "
            "'Themes' section: 3–8 markdown bullet points grouping the points of contention and the "
            "pipeline weaknesses into themes a curator can act on. Reply with the bullets only, "
            "no heading.\n\n" + report)


def main():
    session = Path(sys.argv[1]).resolve()
    prose = None
    llm = os.environ.get("LLM")
    if llm:
        try:
            r = subprocess.run([llm], input=summary_prompt(render_report(session, None)), cwd=REPO,
                               capture_output=True, text=True, timeout=LLM_TIMEOUT_S)
            if r.returncode == 0 and r.stdout.strip():
                prose = r.stdout.strip()
            else:
                print(f"summarize: LLM failed ({r.returncode}): {r.stderr[-500:]}", file=sys.stderr)
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"summarize: LLM failed: {e}", file=sys.stderr)
    s.atomic_write(session / "report.md", render_report(session, prose))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run to verify pass**

Run: `cd tune && uv run python -m unittest -v`
Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add tune/summarize.py tune/test_summarize.py
git commit -m "feat: end-of-session tuning report with points of contention"
```

---

### Task 7: Harness loop

**Files:**
- Create: `tune/harness.py`, `tune/test_harness.py`, `tune/testdata/curated_fixture.csv`

**Interfaces:**
- Consumes:
  - from `session`: all run/params/stop helpers and `PipelineError`
  - from `score`: `read_curated`, `score`, `write_clusters`
  - the `evaluator.cmd` contract from Task 5
  - the `summarize.py` CLI from Task 6
- Produces:
  - `Harness(session: Path, pipeline, poll_s=2.0)`. Here `pipeline(env: dict[str,str], run_dir: Path) -> dict[int, int|None]` may raise `PipelineError`.
  - `Harness.step() -> bool` (returns False once finished) and `Harness.run() -> None`
  - `Evaluator` (internal)
  - `main()` is added in Task 8.

`tune/testdata/curated_fixture.csv` (the same shape as the e2e fixture in Task 9):
```
controversy_id,curated_group
501,g1
502,g1
503,g1
504,g2
505,g3
506,g3
507,g4
```

- [ ] **Step 1: Write the failing tests** — `tune/test_harness.py`

```python
"""The harness loop against a fake pipeline (no database, no LLM).
Run from tune/:  uv run python -m unittest test_harness -v"""
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

import session as s
from harness import Harness

TUNE = Path(__file__).resolve().parent
STUB = [sys.executable, str(TUNE / "testdata" / "stub_evaluator.py")]


def fake_pipeline(calls):
    """Mirrors the e2e geometry: 504 is ~0.80 from 501-503, 506 ~0.90 from 505."""
    def run(env, rd):
        calls.append(dict(env))
        t = float(env.get("SIM_THRESHOLD", "0.6"))
        c = {501: 1, 502: 1, 503: 1, 504: 2, 505: 3, 506: 4, 507: 5}
        if t < 0.9:
            c[506] = 3
        if t < 0.8:
            c[504] = 1
        return c
    return run


def make(cmd=STUB, **overrides):
    d = Path(tempfile.mkdtemp())
    (d / "params").mkdir()
    shutil.copy(TUNE / "testdata" / "curated_fixture.csv", d / "curated.csv")
    cfg = {"curated_csv": "curated.csv", "bg_rmpm_id": 500, "max_runs": 10,
           "objective": {"epsilon": 0.001, "patience": 2},
           "bounds": {"SIM_THRESHOLD": {"type": "float", "min": 0.3, "max": 0.95}},
           "fixed": {"LEIDEN_SEED": 42},
           "evaluator": {"cmd": cmd, "timeout_s": 30}}
    cfg.update(overrides)
    (d / "config.json").write_text(json.dumps(cfg))
    return d


def seed(d, n=1, sim=0.95):
    s.atomic_write(s.params_path(d, n), json.dumps({"SIM_THRESHOLD": sim}))


def run_to_end(d, pipeline, max_steps=2000):
    h = Harness(d, pipeline, poll_s=0.01)
    for _ in range(max_steps):
        if not h.step():
            return h
        time.sleep(0.01)
    raise AssertionError("harness did not finish")


class TestHarness(unittest.TestCase):

    def test_full_loop_converges_and_picks_best(self):
        d = make(); seed(d); calls = []
        run_to_end(d, fake_pipeline(calls))
        self.assertEqual([c["SIM_THRESHOLD"] for c in calls], ["0.95", "0.85", "0.75", "0.65"])
        self.assertTrue(all(c["LEIDEN_SEED"] == "42" for c in calls))
        self.assertIn("converged", (d / "STOP").read_text())
        best = s.read_json(d / "best.json")
        self.assertEqual(best["best"]["run"], 2)
        self.assertEqual(best["best"]["recall"], 1.0)
        self.assertFalse(s.read_json(s.run_dir(d, 3) / "metrics.json")["feasible"])
        self.assertTrue((d / "report.md").exists())
        self.assertIn("over:g1|g2", s.load_reviews(d))

    def test_resume_skips_scored_runs(self):
        d = make(max_runs=2); seed(d); calls = []
        run_to_end(d, fake_pipeline(calls))
        (d / "STOP").unlink(); (d / "best.json").unlink()
        d_cfg = s.read_json(d / "config.json"); d_cfg["max_runs"] = 3
        (d / "config.json").write_text(json.dumps(d_cfg))
        seed(d, 3, 0.55)
        calls2 = []
        run_to_end(d, fake_pipeline(calls2))
        self.assertEqual([c["SIM_THRESHOLD"] for c in calls2], ["0.55"])

    def test_resume_respawns_evaluator_when_no_successor(self):
        d = make(max_runs=2); seed(d); calls = []
        h = Harness(d, fake_pipeline(calls), poll_s=0.01)
        h.run_one(1)                       # scored, but no evaluator ever ran
        run_to_end(d, fake_pipeline(calls))
        self.assertEqual(s.list_params(d), [1, 2])

    def test_hand_dropped_duplicate_and_invalid_params_fail_without_running(self):
        d = make(); calls = []
        h = Harness(d, fake_pipeline(calls), poll_s=0.01)
        seed(d, 1, 0.95); h.run_one(1)
        seed(d, 2, 0.95); h.run_one(2)
        s.atomic_write(s.params_path(d, 3), "{broken")
        h.run_one(3)
        s.atomic_write(s.params_path(d, 4), json.dumps({"SIM_THRESHOLD": 0.95, "LEIDEN_SEED": 1}))
        h.run_one(4)
        self.assertEqual(len(calls), 1)
        self.assertIn("duplicate of run 0001", (s.run_dir(d, 2) / "failed.txt").read_text())
        self.assertIn("invalid params", (s.run_dir(d, 3) / "failed.txt").read_text())
        self.assertIn("fixed", (s.run_dir(d, 4) / "failed.txt").read_text())

    def test_pipeline_error_is_recorded_and_evaluator_still_runs(self):
        d = make(max_runs=2); seed(d)

        def broken(env, rd):
            raise s.PipelineError("go run exited 1")
        run_to_end(d, broken)
        self.assertIn("go run exited 1", (s.run_dir(d, 1) / "failed.txt").read_text())
        self.assertEqual(s.list_params(d), [1, 2])
        self.assertEqual(s.read_json(d / "best.json")["best"], None)

    def test_evaluator_failing_twice_stops(self):
        d = make(cmd=[sys.executable, "-c", "import sys; sys.exit(3)"]); seed(d)
        run_to_end(d, fake_pipeline([]))
        self.assertIn("evaluator failed twice on run 0001", (d / "STOP").read_text())
        self.assertEqual((s.run_dir(d, 1) / "evaluator.log").read_text().count("--- attempt"), 2)

    def test_retry_passes_reason(self):
        script = ("import os, sys; from pathlib import Path\n"
                  "rd = Path(sys.argv[1])\n"
                  "if not os.environ.get('EVALUATOR_RETRY_REASON'):\n"
                  "    (rd / 'evaluator_error.txt').write_text('bad json\\n'); sys.exit(1)\n"
                  "(rd.parent.parent / 'STOP').write_text('retried: ' + os.environ['EVALUATOR_RETRY_REASON'])\n")
        d = make(cmd=[sys.executable, "-c", script]); seed(d)
        run_to_end(d, fake_pipeline([]))
        self.assertEqual((d / "STOP").read_text(), "retried: bad json")

    def test_evaluator_exiting_zero_without_output_stops(self):
        d = make(cmd=[sys.executable, "-c", "pass"]); seed(d)
        run_to_end(d, fake_pipeline([]))
        self.assertIn("without writing", (d / "STOP").read_text())

    def test_hand_dropped_params_preempt_running_evaluator(self):
        d = make(cmd=[sys.executable, "-c", "import time; time.sleep(30)"], max_runs=5); seed(d)
        calls = []
        h = Harness(d, fake_pipeline(calls), poll_s=0.01)
        h.step()                                   # runs 0001, spawns the sleeper
        first = h.evaluator.proc
        seed(d, 2, 0.85)
        h.step()                                   # runs 0002, spawns a fresh evaluator
        self.assertIsNotNone(first.poll())         # stale evaluator was killed
        self.assertEqual(h.evaluator.n, 2)
        (d / "STOP").write_text("test\n")
        self.assertFalse(h.step())                 # finish kills the second sleeper
        self.assertEqual(len(calls), 2)

    def test_evaluator_timeout_counts_as_failure(self):
        d = make(cmd=[sys.executable, "-c", "import time; time.sleep(30)"],
                 evaluator={"cmd": [sys.executable, "-c", "import time; time.sleep(30)"], "timeout_s": 0.2})
        seed(d)
        run_to_end(d, fake_pipeline([]))
        self.assertIn("timed out", (d / "STOP").read_text())

    def test_budget_stop(self):
        d = make(max_runs=1); seed(d)
        run_to_end(d, fake_pipeline([]))
        self.assertIn("budget", (d / "STOP").read_text())


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run to verify failure**

Run: `cd tune && uv run python -m unittest test_harness -v`
Expected: FAIL (`No module named 'harness'`).

- [ ] **Step 3: Implement** — `tune/harness.py`

```python
"""Parameter-tuning harness (spec §6). Watches <session>/params/, runs the
pipeline for each new parameter set, scores it against the curated grouping,
and spawns the evaluator in the background. Stops on STOP, budget or
convergence; then writes best.json and report.md.

Usage (from the repo root):
    TUNING_DATABASE_URL=... uv run --project tune python tune/harness.py tuning/<session>
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import score as sc
import session as s

REPO = Path(__file__).resolve().parent.parent
TUNE = Path(__file__).resolve().parent
POLL_S = 2.0


def _evaluator_env(cfg):
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    env.update({k: str(v) for k, v in cfg["evaluator"].get("env", {}).items()})
    return env


class Evaluator:
    """The background evaluator process for one run, with a single retry."""

    def __init__(self, session, cfg, n):
        self.session, self.cfg, self.n = session, cfg, n
        self.attempts, self.proc, self.log, self.reason = 0, None, None, ""
        self._start(None)

    def _start(self, retry_reason):
        self.attempts += 1
        env = _evaluator_env(self.cfg)
        env.pop("EVALUATOR_RETRY_REASON", None)
        if retry_reason:
            env["EVALUATOR_RETRY_REASON"] = retry_reason
        rd = s.run_dir(self.session, self.n)
        self.log = open(rd / "evaluator.log", "a")
        self.log.write(f"--- attempt {self.attempts} ---\n")
        self.log.flush()
        self.proc = subprocess.Popen([*self.cfg["evaluator"]["cmd"], str(rd)], cwd=REPO, env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
        self.started = time.monotonic()

    def poll(self):
        """'running', 'done', or 'failed' once the retry is used up."""
        code = self.proc.poll()
        timeout = self.cfg["evaluator"].get("timeout_s", 600)
        if code is None:
            if time.monotonic() - self.started < timeout:
                return "running"
            self.kill()
            reason = f"evaluator timed out after {timeout}s"
        elif code == 0:
            self.log.close()
            return "done"
        else:
            err = s.run_dir(self.session, self.n) / "evaluator_error.txt"
            reason = (err.read_text().splitlines() or [""])[0] if err.exists() else f"evaluator exited with code {code}"
        self.log.close()
        if self.attempts >= 2:
            self.reason = reason
            return "failed"
        self._start(reason)
        return "running"

    def kill(self):
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.proc.wait()
        if not self.log.closed:
            self.log.close()


class Harness:
    def __init__(self, session, pipeline, poll_s=POLL_S):
        """pipeline(env, run_dir) -> {controversy_id: cluster_id | None} runs one
        parameter set; injected so the loop is testable without a database."""
        self.session = Path(session)
        self.cfg = s.load_config(self.session)
        self.curated = sc.read_curated(s.curated_path(self.session, self.cfg))
        self.pipeline, self.poll_s = pipeline, poll_s
        self.evaluator = None
        self.spawned_for = set()

    # --- one run ---------------------------------------------------------

    def run_one(self, n):
        rd = s.run_dir(self.session, n)
        rd.mkdir(parents=True, exist_ok=True)
        try:
            raw = json.loads(s.params_path(self.session, n).read_text())
            if not isinstance(raw, dict):
                raise s.ParamError("params file is not a JSON object")
            tuned = s.validate_params(raw, self.cfg)
        except (json.JSONDecodeError, s.ParamError) as e:
            s.atomic_write(rd / "failed.txt", f"invalid params: {e}\n")
            return
        dup = s.find_duplicate(self.session, tuned, self.cfg, before=n)
        if dup is not None:
            s.atomic_write(rd / "failed.txt", f"duplicate of run {dup:04d}\n")
            return
        env = s.effective_env(tuned, self.cfg)
        print(f"run {n:04d}: {env}", flush=True)
        try:
            predicted = self.pipeline(env, rd)
        except s.PipelineError as e:
            s.atomic_write(rd / "failed.txt", f"pipeline failed: {e}\n")
            return
        sc.write_clusters(rd / "clusters.csv", predicted)
        metrics = sc.score(self.curated, predicted, self.cfg["max_over_merged_pairs"])
        s.atomic_write(rd / "metrics.json", json.dumps({"run": n, "params": env, **metrics}, indent=2) + "\n")
        print(f"run {n:04d}: precision {metrics['precision']:.4f} recall {metrics['recall']:.4f} "
              f"over-merged {metrics['over_merged_pairs']}", flush=True)

    # --- loop ------------------------------------------------------------

    def _pending(self):
        return next((n for n in s.list_params(self.session) if s.run_status(self.session, n) == "pending"), None)

    def _stop(self, reason):
        s.atomic_write(self.session / "STOP", reason + "\n")

    def _spawn(self, n):
        if self.evaluator:
            self.evaluator.kill()
        self.spawned_for.add(n)
        self.evaluator = Evaluator(self.session, self.cfg, n)

    def step(self):
        """One iteration; False once the session has finished."""
        if (self.session / "STOP").exists():
            self.finish()
            return False
        n = self._pending()
        if n is not None:
            self.run_one(n)
            reason = s.stop_reason(s.history(self.session), self.cfg)
            if reason:
                self._stop(reason)
            elif self._pending() is None:
                self._spawn(n)
            return True
        if self.evaluator:
            state = self.evaluator.poll()
            if state == "failed":
                self._stop(f"evaluator failed twice on run {self.evaluator.n:04d}: {self.evaluator.reason}")
            if state != "running":
                self.evaluator = None
            return True
        runs = s.list_params(self.session)
        if not runs:
            return True                        # waiting for the seed params file
        latest = runs[-1]
        if latest in self.spawned_for:
            self._stop(f"evaluator for run {latest:04d} exited without writing params or STOP")
        else:
            self._spawn(latest)                # resume: latest run has no successor
        return True

    def run(self):
        while self.step():
            time.sleep(self.poll_s)

    def finish(self):
        if self.evaluator:
            self.evaluator.kill()
            self.evaluator = None
        rows = s.history(self.session)
        best = s.best_run(rows)
        stop = (self.session / "STOP").read_text().strip()
        s.atomic_write(self.session / "best.json", json.dumps({
            "stop_reason": stop,
            "best": None if best is None else {
                "run": best["run"], "params": best["metrics"]["params"],
                **{k: best["metrics"][k] for k in ("precision", "recall", "over_merged_pairs")}},
        }, indent=2) + "\n")
        print(f"stopped: {stop}", flush=True)
        r = subprocess.run([sys.executable, str(TUNE / "summarize.py"), str(self.session)],
                           cwd=REPO, env=_evaluator_env(self.cfg))
        if r.returncode != 0:
            print("summarize.py failed; best.json is still valid", file=sys.stderr)
```

Each test run spawns the stub evaluator through `sys.executable`, so no `uv` round-trips happen inside the loop.

- [ ] **Step 4: Run to verify pass**

Run: `cd tune && uv run python -m unittest -v`
Expected: all tests pass. If `test_evaluator_timeout_counts_as_failure` is flaky, don't raise `timeout_s`. Check that `Evaluator.poll` kills the process group.

- [ ] **Step 5: Commit**

```bash
git add tune/harness.py tune/test_harness.py tune/testdata/curated_fixture.csv
git commit -m "feat: tuning harness loop with evaluator retry and stop rules"
```

---

### Task 8: Tuning DB, real pipeline runner, `prepare.sh`, harness entrypoint

**Files:**
- Create: `tune/tuning_db.py`, `tune/pipeline.py`, `tune/test_pipeline.py`, `tune/prepare.sh`
- Modify: `tune/harness.py` (add `main()`)

**Interfaces:**
- Consumes: `session.PipelineError`, `Harness`.
- Produces:
  - In `tuning_db`: `PreflightError`, `preflight(url, bg)`, `reset(url, bg)`, `export_clusters(url, bg) -> dict[int, int|None]`, `snapshot_texts(url, bg, path)`
  - In `pipeline`: `pipeline_env(base: dict, env: dict, url: str, managed: set[str]) -> dict` and `make_pipeline(url, bg, managed) -> callable`
  - `tune/prepare.sh` (env: `SOURCE_DATABASE_URL`, `TUNING_DATABASE_URL`, `BG_RMPM_ID`, `EMBED_*`)

- [ ] **Step 1: Write the failing test** — `tune/test_pipeline.py`

```python
"""Run from tune/:  uv run python -m unittest test_pipeline -v"""
import unittest

from pipeline import pipeline_env


class TestPipelineEnv(unittest.TestCase):

    def test_scrubs_managed_keys_and_overrides_database_url(self):
        base = {"PATH": "/bin", "KNN_K": "50", "DATABASE_URL": "postgres://prod",
                "VIRTUAL_ENV": "/x/tune/.venv", "LEIDEN_SEED": "7"}
        out = pipeline_env(base, {"SIM_THRESHOLD": "0.8", "LEIDEN_SEED": "42"},
                           "postgres://tuning", {"KNN_K", "SIM_THRESHOLD", "LEIDEN_SEED"})
        self.assertEqual(out, {"PATH": "/bin", "SIM_THRESHOLD": "0.8", "LEIDEN_SEED": "42",
                               "DATABASE_URL": "postgres://tuning"})


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run to verify failure**

Run: `cd tune && uv run python -m unittest test_pipeline -v`
Expected: FAIL (`No module named 'pipeline'`).

- [ ] **Step 3: Implement** `tune/tuning_db.py`

```python
"""Tuning-database access for the harness. The harness resets cluster state
before every run, so every entry point re-checks that this really is a tuning
database prepared by tune/prepare.sh for this business group (spec §6.6)."""
import json

import psycopg


class PreflightError(RuntimeError):
    pass


def _check(conn, bg):
    if not conn.execute("SELECT to_regclass('tuning_marker') IS NOT NULL").fetchone()[0]:
        raise PreflightError("no tuning_marker table: not a tuning database prepared by "
                             "tune/prepare.sh — refusing to touch it")
    marked = [r[0] for r in conn.execute("SELECT bg_rmpm_id FROM tuning_marker")]
    if marked != [bg]:
        raise PreflightError(f"tuning_marker says {marked}, config says {bg}")
    bgs = [r[0] for r in conn.execute("SELECT DISTINCT bg_rmpm_id FROM controversies ORDER BY 1")]
    if bgs != [bg]:
        raise PreflightError(f"controversies holds business groups {bgs}, expected only {bg}")


def preflight(url, bg):
    with psycopg.connect(url) as conn:
        _check(conn, bg)


def reset(url, bg):
    with psycopg.connect(url) as conn:
        _check(conn, bg)
        conn.execute("UPDATE controversies SET cluster_id = NULL")
        conn.execute("TRUNCATE analyses_controversies")


def export_clusters(url, bg):
    with psycopg.connect(url) as conn:
        return dict(conn.execute(
            "SELECT id, cluster_id FROM controversies WHERE bg_rmpm_id = %s", (bg,)).fetchall())


def snapshot_texts(url, bg, path):
    with psycopg.connect(url) as conn, open(path, "w") as f:
        for cid, title, body in conn.execute(
                "SELECT id, title, body FROM controversies WHERE bg_rmpm_id = %s ORDER BY id", (bg,)):
            f.write(json.dumps({"id": cid, "title": title, "body": body}) + "\n")
```

`tune/pipeline.py`:
```python
"""The real pipeline runner for the harness: reset the tuning DB, run the graph
and cluster stages with the run's env, export the assignment. Invocation
mirrors scripts/run_incremental.sh."""
import os
import subprocess
from pathlib import Path

import tuning_db
from session import PipelineError

REPO = Path(__file__).resolve().parent.parent
STAGES = [
    (["go", "run", "./cmd/ingest", "-stage=graph"], REPO / "ingest"),
    (["uv", "run", "python", "cluster.py"], REPO / "cluster"),
]
TAIL_LINES = 20


def pipeline_env(base, env, url, managed):
    """Env for a pipeline subprocess. Knobs the session manages are dropped from
    the inherited env first, so a stray `export KNN_K=…` in the operator's shell
    can't leak into a run that means "pipeline default". DATABASE_URL is always
    the tuning DB; VIRTUAL_ENV is dropped so cluster/ uses its own venv."""
    out = {k: v for k, v in base.items()
           if k not in managed and k not in ("DATABASE_URL", "VIRTUAL_ENV")}
    out.update(env)
    out["DATABASE_URL"] = url
    return out


def make_pipeline(url, bg, managed):
    def run(env, rd):
        tuning_db.reset(url, bg)
        full = pipeline_env(os.environ, env, url, managed)
        log_path = rd / "pipeline.log"
        with open(log_path, "w") as log:
            for cmd, cwd in STAGES:
                log.write(f"$ (cd {cwd.relative_to(REPO)} && {' '.join(cmd)})\n")
                log.flush()
                code = subprocess.run(cmd, cwd=cwd, env=full, stdout=log, stderr=subprocess.STDOUT).returncode
                if code != 0:
                    log.flush()
                    tail = "\n".join(log_path.read_text().splitlines()[-TAIL_LINES:])
                    raise PipelineError(f"{' '.join(cmd)} exited {code}; last lines:\n{tail}")
        return tuning_db.export_clusters(url, bg)
    return run
```

Append to `tune/harness.py`:
```python
def main():
    import pipeline
    import tuning_db

    if len(sys.argv) != 2:
        sys.exit("usage: harness.py <session_dir>")
    session = Path(sys.argv[1]).resolve()
    cfg = s.load_config(session)
    url = os.environ.get(cfg["tuning_database_url_env"])
    if not url:
        sys.exit(f"{cfg['tuning_database_url_env']} is required")
    try:
        tuning_db.preflight(url, cfg["bg_rmpm_id"])
    except tuning_db.PreflightError as e:
        sys.exit(f"preflight: {e}")
    texts = session / s.TEXTS
    if not texts.exists():
        tuning_db.snapshot_texts(url, cfg["bg_rmpm_id"], texts)
    managed = {*cfg["bounds"], *cfg["fixed"]}
    Harness(session, pipeline.make_pipeline(url, cfg["bg_rmpm_id"], managed)).run()


if __name__ == "__main__":
    main()
```

`tune/prepare.sh`:
```bash
#!/usr/bin/env bash
# Build (or refresh) the tuning database for ONE business group: schema, a copy
# of that group's controversies from the source DB, a tuning_marker row, and an
# incremental embed (content-hash; re-running is cheap). Never writes to the
# source. The harness refuses to run against a DB this script didn't prepare.
#
# Usage:  SOURCE_DATABASE_URL=... TUNING_DATABASE_URL=... BG_RMPM_ID=... \
#         EMBED_API_BASE_URL=... [EMBED_API_KEY=...] tune/prepare.sh
set -euo pipefail
cd "$(dirname "$0")/.."
: "${SOURCE_DATABASE_URL:?}" "${TUNING_DATABASE_URL:?}" "${BG_RMPM_ID:?}"
[[ "$BG_RMPM_ID" =~ ^-?[0-9]+$ ]] || { echo "BG_RMPM_ID must be an integer" >&2; exit 1; }
if [ "$SOURCE_DATABASE_URL" = "$TUNING_DATABASE_URL" ]; then
    echo "SOURCE_DATABASE_URL and TUNING_DATABASE_URL must differ" >&2; exit 1
fi

(cd ingest && DATABASE_URL="$TUNING_DATABASE_URL" go run ./cmd/ingest -stage=schema)

# Refuse a DB that holds anything but an earlier prepare of this same group.
psql "$TUNING_DATABASE_URL" -q -v ON_ERROR_STOP=1 -v bg="$BG_RMPM_ID" <<'SQL'
CREATE TABLE IF NOT EXISTS tuning_marker (bg_rmpm_id BIGINT NOT NULL);
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM tuning_marker WHERE bg_rmpm_id <> :'bg'::bigint)
     OR (NOT EXISTS (SELECT 1 FROM tuning_marker)
         AND EXISTS (SELECT 1 FROM controversies)) THEN
    RAISE EXCEPTION 'tuning DB already holds other data; use an empty database';
  END IF;
END $$;
SQL

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
psql "$SOURCE_DATABASE_URL" -q -v ON_ERROR_STOP=1 -c \
  "\copy (SELECT id, bg_rmpm_id, title, body, bg_rmpm_name FROM controversies WHERE bg_rmpm_id = $BG_RMPM_ID) TO '$tmp/rows.csv' WITH (FORMAT csv)"

psql "$TUNING_DATABASE_URL" -q -v ON_ERROR_STOP=1 -v bg="$BG_RMPM_ID" <<SQL
BEGIN;
CREATE TEMP TABLE src (id BIGINT, bg_rmpm_id BIGINT, title TEXT, body TEXT, bg_rmpm_name TEXT);
\copy src FROM '$tmp/rows.csv' WITH (FORMAT csv)
DELETE FROM controversies WHERE id NOT IN (SELECT id FROM src);
INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name)
  SELECT id, bg_rmpm_id, title, body, bg_rmpm_name FROM src
ON CONFLICT (id) DO UPDATE SET bg_rmpm_id = EXCLUDED.bg_rmpm_id, title = EXCLUDED.title,
  body = EXCLUDED.body, bg_rmpm_name = EXCLUDED.bg_rmpm_name;
TRUNCATE tuning_marker;
INSERT INTO tuning_marker VALUES (:'bg'::bigint);
COMMIT;
SQL

n="$(psql "$TUNING_DATABASE_URL" -tA -c 'SELECT count(*) FROM controversies')"
[ "$n" -gt 0 ] || { echo "no controversies for bg_rmpm_id=$BG_RMPM_ID in the source" >&2; exit 1; }
echo "copied $n controversies for bg_rmpm_id=$BG_RMPM_ID; embedding (incremental)…"
(cd ingest && DATABASE_URL="$TUNING_DATABASE_URL" go run ./cmd/ingest -stage=embed)
```
Run: `chmod +x tune/prepare.sh`.

`psql` doesn't expand `:'bg'` inside `DO $$ … $$` bodies. If the first heredoc fails for that reason, replace the `DO` block with two plain `SELECT … \gset` checks followed by `\if` (psql ≥ 10). Verify this in Task 9's e2e run.

- [ ] **Step 4: Run to verify pass**

Run: `cd tune && uv run python -m unittest -v`
Expected: all tests pass. `tuning_db` and `prepare.sh` are covered by the e2e run in Task 9.

- [ ] **Step 5: Commit**

```bash
git add tune/tuning_db.py tune/pipeline.py tune/test_pipeline.py tune/prepare.sh tune/harness.py
git commit -m "feat: tuning DB guard, real pipeline runner and prepare.sh"
```

---

### Task 9: End-to-end run, docs

**Files:**
- Create: `scripts/tuning_seed.sql`, `scripts/tuning_fixture_geometry.py`, `scripts/run_tuning_e2e.sh`, `tune/testdata/check_e2e.py`, `tune/README.md`
- Modify: `scripts/README.md` (one section pointing to `tune/README.md` and the e2e script), `docs/superpowers/specs/2026-09-23-param-tuning-harness-design.md` (record the two deviations listed at the top of this plan; set Status to "Approved")

**Interfaces:**
- Consumes: everything above; `scripts/fake_embed_server.py` (`vector_for`), compose Postgres.

- [ ] **Step 1: Fixture geometry guard** — `scripts/tuning_fixture_geometry.py`

```python
#!/usr/bin/env python3
"""DEV ONLY. Asserts the tuning e2e fixture has the geometry the e2e relies on
under the fake embedder: 504 ≈0.80 from 'alpha' (merged only below ~0.8) and
506 ≈0.90 from 'gamma' (merged below ~0.9); unrelated rows far apart."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_embed_server import vector_for  # noqa: E402

ROWS = {501: "alpha", 504: "0.8*alpha|MIX|0.6*beta", 505: "gamma",
        506: "0.9*gamma|MIX|0.436*delta", 507: "epsilon"}


def cos(a, b):
    va, vb = vector_for(ROWS[a]), vector_for(ROWS[b])
    return sum(x * y for x, y in zip(va, vb))


checks = [(501, 504, 0.77, 0.83), (505, 506, 0.87, 0.93)]
for a, b, lo, hi in checks:
    c = cos(a, b)
    assert lo < c < hi, f"cos({a},{b}) = {c:.3f} outside ({lo}, {hi})"
for a, b in [(501, 505), (501, 507), (504, 506), (505, 507)]:
    assert abs(cos(a, b)) < 0.3, f"cos({a},{b}) unexpectedly high"
print("tuning fixture geometry ok")
```

Run: `python3 scripts/tuning_fixture_geometry.py`
Expected: `tuning fixture geometry ok`. If an assertion fails, adjust the mix weights (keeping a²+b²≈1) rather than the thresholds used in Step 3.

- [ ] **Step 2: Seed and checker**

`scripts/tuning_seed.sql`:
```sql
-- DEV ONLY. Source data for scripts/run_tuning_e2e.sh: business group 500 is
-- the curated group (tune/testdata/curated_fixture.csv); 600 exists only to
-- prove prepare.sh copies a single group. Titles carry fake-embedder tokens;
-- bodies are empty. Do NOT run in production.
TRUNCATE controversies;
TRUNCATE analyses_controversies;
INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name) VALUES
 (501, 500, 'alpha', '', 'BG-500'),
 (502, 500, 'alpha', '', 'BG-500'),
 (503, 500, 'alpha', '', 'BG-500'),
 (504, 500, '0.8*alpha|MIX|0.6*beta', '', 'BG-500'),
 (505, 500, 'gamma', '', 'BG-500'),
 (506, 500, '0.9*gamma|MIX|0.436*delta', '', 'BG-500'),
 (507, 500, 'epsilon', '', 'BG-500'),
 (601, 600, 'alpha', '', 'BG-600');
```

`tune/testdata/check_e2e.py`:
```python
"""Assertions for scripts/run_tuning_e2e.sh over a finished session."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import session as s  # noqa: E402

d = Path(sys.argv[1])
best = s.read_json(d / "best.json")["best"]
assert best and best["run"] == 2 and best["params"]["SIM_THRESHOLD"] == "0.85", best
assert best["recall"] == 1.0 and best["over_merged_pairs"] == 0, best
m3 = s.read_json(s.run_dir(d, 3) / "metrics.json")
assert not m3["feasible"] and m3["over_merged_pairs"] == 3, m3
assert "converged" in (d / "STOP").read_text()
assert "over:g1|g2" in s.load_reviews(d)
assert "Points of contention" in (d / "report.md").read_text()
assert {r["id"] for r in map(__import__("json").loads, (d / "controversies.jsonl").read_text().splitlines())} \
    == {501, 502, 503, 504, 505, 506, 507}
print("tuning e2e ok")
```

- [ ] **Step 3: E2E driver** — `scripts/run_tuning_e2e.sh`

```bash
#!/usr/bin/env bash
# DEV ONLY. End-to-end run of the parameter-tuning harness against compose
# Postgres + the fake embedder, with the deterministic stub evaluator (no LLM).
#
# Usage:  DATABASE_URL=postgres://postgres:postgres@localhost:5432/controversies \
#         TUNING_DATABASE_URL=postgres://postgres:postgres@localhost:5432/controversies_tuning \
#         scripts/run_tuning_e2e.sh
# DATABASE_URL is wiped and used as the tuning SOURCE. Do NOT run in production.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${DATABASE_URL:?}" "${TUNING_DATABASE_URL:?}"

if [ -z "${EMBED_API_BASE_URL:-}" ]; then
    python3 scripts/fake_embed_server.py &
    EMBED_PID=$!
    trap 'kill "$EMBED_PID" 2>/dev/null || true' EXIT
    export EMBED_API_BASE_URL=http://localhost:8080
    sleep 1
fi

python3 scripts/tuning_fixture_geometry.py

tuning_db="${TUNING_DATABASE_URL##*/}"; tuning_db="${tuning_db%%\?*}"
psql "$DATABASE_URL" -q -c "DROP DATABASE IF EXISTS $tuning_db WITH (FORCE)"
psql "$DATABASE_URL" -q -c "CREATE DATABASE $tuning_db"
(cd ingest && go run ./cmd/ingest -stage=schema)
psql "$DATABASE_URL" -q -v ON_ERROR_STOP=1 -f scripts/tuning_seed.sql

SOURCE_DATABASE_URL="$DATABASE_URL" BG_RMPM_ID=500 tune/prepare.sh

session="$(mktemp -d)/session"
mkdir -p "$session/params"
cp tune/testdata/curated_fixture.csv "$session/curated.csv"
cat > "$session/config.json" <<'JSON'
{
  "curated_csv": "curated.csv",
  "bg_rmpm_id": 500,
  "max_runs": 10,
  "objective": {"epsilon": 0.001, "patience": 2},
  "bounds": {"SIM_THRESHOLD": {"type": "float", "min": 0.3, "max": 0.95}},
  "fixed": {"LEIDEN_SEED": 42},
  "evaluator": {"cmd": ["python3", "tune/testdata/stub_evaluator.py"], "timeout_s": 60}
}
JSON
echo '{"SIM_THRESHOLD": 0.95}' > "$session/params/0001.json"

echo "--- preflight must refuse the source DB (no marker, two groups) ---"
if TUNING_DATABASE_URL="$DATABASE_URL" uv run --quiet --project tune python tune/harness.py "$session"; then
    echo "FAIL: harness ran against an unprepared database" >&2; exit 1
fi

echo "--- harness ---"
uv run --quiet --project tune python tune/harness.py "$session"
uv run --quiet --project tune python tune/testdata/check_e2e.py "$session"
echo "session: $session"
```
Run: `chmod +x scripts/run_tuning_e2e.sh`

- [ ] **Step 4: Run it**

```bash
docker compose up -d
DATABASE_URL=postgres://postgres:postgres@localhost:5432/controversies \
TUNING_DATABASE_URL=postgres://postgres:postgres@localhost:5432/controversies_tuning \
scripts/run_tuning_e2e.sh
```
Expected: the refusal step prints a `preflight:` error, the harness logs runs 0001–0004 and `stopped: converged: …`, and the output ends with `tuning e2e ok`. If run 0002 is not the winner, compare `runs/*/metrics.json` with the geometry script's cosines before touching any code.

- [ ] **Step 5: Docs**

`tune/README.md` covers:
1. What the harness is for, linking the spec.
2. Creating a tuning database (`CREATE DATABASE controversies_tuning`) and running `tune/prepare.sh`.
3. Setting up a session: `config.json`, with the Task 7 config shape and `"evaluator": {"cmd": ["tune/evaluate.sh"], "env": {"LLM": "tune/llm/pi.sh", "PROVIDER": "anthropic", "MODEL": "…"}}` (or `tune/llm/claude.sh` with only `MODEL`), plus the curated CSV format and a **conservative** seed `params/0001.json` (e.g. `SIM_THRESHOLD` 0.85).
4. Running `uv run --project tune python tune/harness.py tuning/<session>`, dropping params or `STOP` by hand, and resuming after a crash.
5. Reading `best.json` and `report.md`.
6. The backend isolation smoke test from Task 5 Step 5.
7. Running the unit tests and `scripts/run_tuning_e2e.sh`.

Use "standalone" for a controversy alone in its cluster.

In `scripts/README.md`, add a short "Parameter tuning" section pointing to `tune/README.md` and `run_tuning_e2e.sh`.

In the spec, set **Status: Approved**. Then add a note under §2 Units and another under §5, recording that the evaluator modules live flat in `tune/` and that it reads `controversies.jsonl`, written by the harness at startup, instead of the DB.

- [ ] **Step 6: Final check and commit**

Run: `cd tune && uv run python -m unittest -v`, then `grep -rni 'single[t]on' tune scripts/README.md docs/superpowers/specs/2026-09-23-param-tuning-harness-design.md`.
Expected: all tests pass; grep prints nothing.

```bash
git add scripts/tuning_seed.sql scripts/tuning_fixture_geometry.py scripts/run_tuning_e2e.sh \
        tune/testdata/check_e2e.py tune/README.md scripts/README.md \
        docs/superpowers/specs/2026-09-23-param-tuning-harness-design.md
git commit -m "feat: tuning harness e2e run and operator docs"
```

---

## Verification (whole feature)

1. `cd tune && uv run python -m unittest -v` passes all suites: score, session, build_prompt, apply_response, evaluate, summarize, harness, pipeline.
2. `scripts/run_tuning_e2e.sh` against compose Postgres ends with `tuning e2e ok` and shows the preflight refusal.
3. Isolation smoke test: both `tune/llm/claude.sh` and `tune/llm/pi.sh` return exactly `{"ok":1}`.
4. Optional real-LLM dry run: take the e2e session config, switch `evaluator.cmd` to `["tune/evaluate.sh"]` with `LLM=tune/llm/pi.sh`, and run with `max_runs: 4`. Check that `params/0002.json` has a `proposed_by` of `pi:<model>`, that `reviews.jsonl` has verdicts with reasons, and that `report.md` has a Themes section.
