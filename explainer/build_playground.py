#!/usr/bin/env python3
"""<dataset>/demo.json + geometry.js + words.js + playground_template.html -> <dataset>/out/playground.html:
one self-contained file that works offline (spec §8).

Usage: build_playground.py [DATASET_DIR]   (default: $EXPLAINER_DATASET_DIR, else datasets/hlgd)
"""
import json
import os
import sys
from pathlib import Path

from demo_schema import validate

HERE = Path(__file__).resolve().parent
PAGE_KEYS = ("wording", "events", "headlines", "grid", "runs", "presets")


def dataset_dir():
    if len(sys.argv) > 1:
        return Path(sys.argv[1]).resolve()
    return Path(os.environ.get("EXPLAINER_DATASET_DIR") or HERE / "datasets" / "hlgd").resolve()


def main():
    folder = dataset_dir()
    demo = json.loads((folder / "demo.json").read_text())
    validate(demo)
    page = (HERE / "playground_template.html").read_text()
    for marker in ("/*GEOMETRY*/", "/*WORDS*/", "/*DEMO*/"):
        if page.count(marker) != 1:
            raise SystemExit(f"template must contain {marker} exactly once")
    # Only what the page draws: meta (which names the embedding model) and the
    # deck-only keys stay out of the materials (spec §10).
    page_data = {k: demo[k] for k in PAGE_KEYS}
    # "</" inside inlined JSON could close the <script> early.
    data = json.dumps(page_data, separators=(",", ":")).replace("</", "<\\/")
    page = page.replace("/*GEOMETRY*/", (HERE / "geometry.js").read_text())
    page = page.replace("/*WORDS*/", (HERE / "words.js").read_text())
    page = page.replace("/*DEMO*/", data)
    out = folder / "out" / "playground.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page)
    print(f"wrote {os.path.relpath(out)} ({len(page) // 1024} KB)")


if __name__ == "__main__":
    main()
