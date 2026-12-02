#!/usr/bin/env python3
"""data/demo.json + geometry.js + playground_template.html -> out/playground.html:
one self-contained file that works offline (spec §8)."""
import json
from pathlib import Path

from demo_schema import validate

HERE = Path(__file__).resolve().parent


def main():
    demo = json.loads((HERE / "data" / "demo.json").read_text())
    validate(demo)
    page = (HERE / "playground_template.html").read_text()
    for marker in ("/*GEOMETRY*/", "/*DEMO*/"):
        if page.count(marker) != 1:
            raise SystemExit(f"template must contain {marker} exactly once")
    # "</" inside inlined JSON could close the <script> early.
    data = json.dumps(demo, separators=(",", ":")).replace("</", "<\\/")
    page = page.replace("/*GEOMETRY*/", (HERE / "geometry.js").read_text())
    page = page.replace("/*DEMO*/", data)
    out = HERE / "out" / "playground.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page)
    print(f"wrote {out.relative_to(HERE.parent)} ({len(page) // 1024} KB)")


if __name__ == "__main__":
    main()
