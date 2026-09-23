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
        for line, row in enumerate(reader, start=2):
            if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
                continue                       # Excel's trailing ",," rows
            try:
                cid = int(row["controversy_id"])
            except (TypeError, ValueError):
                raise CuratedError(f"{path}: line {line}: controversy_id "
                                   f"{row['controversy_id']!r} is not an integer") from None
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
