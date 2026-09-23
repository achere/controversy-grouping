"""Build the evaluator prompt for one run (spec §5). Reads only the session
directory and writes the prompt to stdout.

Usage:  python build_prompt.py <run_dir>
Env:    EVALUATOR_RETRY_REASON — why the previous attempt was rejected (optional)
"""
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
