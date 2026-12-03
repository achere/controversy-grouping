#!/usr/bin/env python3
"""Fast check of a dataset's picks against the profile (spec 2026-12-03 §5, §6).
Reads selection.json plus the picked rows and embeddings from the source;
writes nothing. Exit code 1 when a rule fails.

Usage: check.py DATASET
"""
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations

import numpy as np

import selection
from strip import clean

SIZES = [3, 3, 3, 2, 2, 1, 1]  # event sizes of the HLGD set, largest first
ROLE_SIZES = {"problem": 3, "trap": 2, "under_merge": 3}
LABEL_MAX, TITLE_MAX = 30, 65
PROBLEM_TITLE_MAX = 90  # slide 2 lists the problem event's three full titles
HLGD_BG = 1
# The pattern deck.test.js rejects as a knob value: a quoted title must not hold one.
KNOB_NUMBER = re.compile(r"(^|[^\d$.,])0\.\d")


@dataclass
class Result:
    failures: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def business_group(sel):
    return sel["source"].get("bg_rmpm_id", HLGD_BG) if sel["source"]["kind"] == "postgres" else HLGD_BG


def profile(sel, rows, sim, panel_groups=None):
    """sel: a selection; rows: id -> {bg_rmpm_id, title, bg_rmpm_name, embedded};
    sim: similarity matrix in sel["records"] order; panel_groups: id -> HLGD
    global_group (HLGD only)."""
    res = Result()
    fail = res.failures.append
    fmt = selection.problems(sel)
    if fmt:
        res.failures.extend(fmt)
        return res

    ids = [r["id"] for r in sel["records"]]
    event_of = {r["id"]: r["event"] for r in sel["records"]}
    members = {e["key"]: [i for i in ids if event_of[i] == e["key"]] for e in sel["events"]}
    bg = business_group(sel)

    source_ok = True
    for i in ids:
        row = rows.get(i)
        if row is None:
            fail(f"record {i} is not in the source")
        elif row["bg_rmpm_id"] != bg:
            fail(f"record {i} is in business group {row['bg_rmpm_id']}, not {bg}: pick only from one group")
        elif not row["embedded"]:
            fail(f"record {i} has no embedding: the pipeline has not processed it")
        else:
            continue
        source_ok = False

    if len(ids) != sum(SIZES) or sorted(map(len, members.values()), reverse=True) != SIZES:
        fail(f"event sizes are {sorted(map(len, members.values()), reverse=True)} over {len(ids)} records; "
             f"the profile needs {SIZES} over {sum(SIZES)}")
    if sorted(e["color_slot"] for e in sel["events"]) != list(range(len(SIZES))):
        fail(f"colour slots must be 0-{len(SIZES) - 1}, each used once")

    roles = sel["roles"]
    for k, n in ROLE_SIZES.items():
        if len(members[roles[k]]) != n:
            fail(f"roles.{k} ({roles[k]}) must have {n} records, not {len(members[roles[k]])}")
    if len({roles[k] for k in ROLE_SIZES}) != len(ROLE_SIZES):
        fail("roles.problem, roles.trap and roles.under_merge must be different events")

    cmp_ = roles["compare"]
    for k in ("anchor", "close"):
        if event_of[cmp_[k]] != roles["problem"]:
            fail(f"roles.compare.{k} ({cmp_[k]}) must be a record of the problem event {roles['problem']}")
    if cmp_["anchor"] == cmp_["close"]:
        fail("roles.compare.anchor and roles.compare.close must be different records")
    if event_of[cmp_["far"]] == roles["problem"]:
        fail(f"roles.compare.far ({cmp_['far']}) must be a record of another event, not {roles['problem']}")

    for r in sel["records"]:
        if len(r["label"]) > LABEL_MAX:
            fail(f"the label of {r['id']} has {len(r['label'])} characters; the limit is {LABEL_MAX}")
    if source_ok:
        model_title = {i: clean(rows[i]["title"], rows[i]["bg_rmpm_name"] or "") for i in ids}
        for k in ("anchor", "close", "far"):
            t = model_title[cmp_[k]]
            if len(t) > TITLE_MAX:
                fail(f"the title of {cmp_[k]} (compare.{k}) has {len(t)} characters without the company "
                     f"name; slides 3 and 4 fit {TITLE_MAX}")
        for i in members[roles["problem"]]:
            if len(rows[i]["title"]) > PROBLEM_TITLE_MAX:
                fail(f"the title of {i} has {len(rows[i]['title'])} characters; slide 2 quotes the problem "
                     f"event's titles in full and fits {PROBLEM_TITLE_MAX}, so pick another record")
        quoted = [(i, rows[i]["title"]) for i in members[roles["problem"]]]
        quoted += [(cmp_[k], model_title[cmp_[k]]) for k in ("anchor", "close", "far")]
        for i, t in quoted:
            m = KNOB_NUMBER.search(t)
            if m:
                fail(f"the title of {i} has the number {t[m.end() - 3:m.end() + 2]!r}, which reads as a "
                     "setting value; a slide quotes it, so pick another record")

    if sel["source"]["kind"] == "postgres" and "discussion" in roles:
        fail("roles.discussion needs per-person groupings; a postgres source has none, so remove it")
    if sel["source"]["kind"] == "hlgd" and panel_groups is not None:
        for a, b in combinations(ids, 2):
            if (event_of[a] == event_of[b]) != (panel_groups.get(a) == panel_groups.get(b)):
                fail(f"records {a} and {b}: the events disagree with the panel's groups")
                break

    if source_ok and not res.failures:
        pos = {i: k for k, i in enumerate(ids)}
        s = lambda a, b: sim[pos[a], pos[b]]  # noqa: E731
        if s(cmp_["anchor"], cmp_["close"]) <= s(cmp_["anchor"], cmp_["far"]):
            fail("roles.compare.anchor is more similar to its far record than to its close record")
        _warnings(res, sel, members, s)
    return res


def _mean(s, xs, ys):
    return float(np.mean([s(a, b) for a in xs for b in ys]))


def _weakest(s, xs):
    return min(s(a, b) for a, b in combinations(xs, 2))


def _warnings(res, sel, members, s):
    roles = sel["roles"]
    problem = members[roles["problem"]]
    trap_near = _mean(s, problem, members[roles["trap"]])
    for key, ms in members.items():
        if key not in (roles["problem"], roles["trap"]) and _mean(s, problem, ms) > trap_near:
            res.warnings.append(f"event {key} is nearer the problem event than the trap event "
                                f"({_mean(s, problem, ms):.3f} > {trap_near:.3f}): Loose may merge it instead")
    if _weakest(s, members[roles["under_merge"]]) > _weakest(s, problem):
        res.warnings.append("the under-merge event's weakest pair is stronger than the problem event's: "
                            "Strict may split the problem event instead")


def nearest_other(sel, sim):
    """id -> (nearest record id in another event, similarity)."""
    ids = [r["id"] for r in sel["records"]]
    ev = [r["event"] for r in sel["records"]]
    out = {}
    for a in range(len(ids)):
        b = max((j for j in range(len(ids)) if ev[j] != ev[a]), key=lambda j: sim[a, j])
        out[ids[a]] = (ids[b], round(float(sim[a, b]), 4))
    return out


def report(sel, sim):
    """The similarity matrix ordered by event, then each record's nearest
    record in another event."""
    order = sorted(range(len(sel["records"])), key=lambda i: ([e["key"] for e in sel["events"]]
                                                              .index(sel["records"][i]["event"]), i))
    recs = [sel["records"][i] for i in order]
    lines = ["similarity, ordered by event:",
             " " * 23 + " ".join(f"{r['id']:>5}" for r in recs)]
    for i, r in zip(order, recs):
        lines.append(f"{r['event'][:12]:>12} {r['id']:>10}" + " ".join(f"{sim[i, j]:5.2f}" for j in order))
    lines.append("nearest record in another event:")
    for rid, (other, v) in nearest_other(sel, sim).items():
        lines.append(f"  {rid} -> {other} ({v:.3f})")
    return "\n".join(lines)


def main():
    import dataset
    import source

    name = sys.argv[1]
    sel = selection.load(dataset.folder(name) / "selection.json")
    fmt = selection.problems(sel)
    if fmt:
        print("\n".join("FAIL " + p for p in fmt))
        sys.exit(1)
    ids = [r["id"] for r in sel["records"]]
    with source.connect(sel) as conn:
        rows, vecs = source.fetch(conn, ids)
    panel = source.hlgd_panel_groups() if sel["source"]["kind"] == "hlgd" else None
    sim = source.similarity([vecs.get(i) for i in ids])
    res = profile(sel, rows, sim, panel_groups=panel)
    for f in res.failures:
        print("FAIL " + f)
    for w in res.warnings:
        print("WARN " + w)
    if sim is not None:
        print(report(sel, sim))
    print(f"{len(res.failures)} failure(s), {len(res.warnings)} warning(s)")
    sys.exit(1 if res.failures else 0)


if __name__ == "__main__":
    main()
