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
