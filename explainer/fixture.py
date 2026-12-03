#!/usr/bin/env python3
"""A non-HLGD dataset for the materials checks (spec 2026-12-03 §11): the HLGD
demo.json reworded as real data would be. No outlets, dates or discussion
pair; other names in place of Facebook and Zuckerberg; a body on every
record. build.sh render builds its deck and playground into .cache/fixture/
and runs the Node checks on them with EXPLAINER_FIXTURE=1.

Usage: fixture.py   (reads datasets/hlgd/demo.json, writes .cache/fixture/demo.json)
"""
import copy
import json
import re
from pathlib import Path

import dataset

OUT = Path(__file__).resolve().parent / ".cache" / "fixture"
NAMES = [(re.compile(r"Mark Zuckerberg", re.I), "Jane Smith"), (re.compile(r"Zuckerberg", re.I), "Smith"),
         (re.compile(r"Facebook", re.I), "Acme")]
BODY = "A short body, so the slides take the form for records that have one."


def rename(text):
    for pattern, name in NAMES:
        text = pattern.sub(name, text)
    return text


def make(hlgd):
    doc = copy.deepcopy(hlgd)
    doc["meta"].update(dataset="fixture", source={"kind": "postgres", "bg_rmpm_id": 7}, company="ACME CORP",
                       embed_dimensions=3072)
    doc["wording"] = {"record": "controversy", "records": "controversies", "subject": "Acme",
                      "grouped_by": "our team"}
    for e in doc["events"]:
        e["name"] = rename(re.sub(r" \(.*\)$", "", e["name"]))
    for h in doc["headlines"]:
        h.pop("outlet", None)
        h.pop("date", None)
        for k in ("headline", "label", "model_title"):
            h[k] = rename(h[k])
        h["model_text"] = h["model_title"] + "\n\n" + BODY
    doc.pop("discussion", None)
    return doc


def main():
    doc = make(json.loads((dataset.folder("hlgd") / "demo.json").read_text()))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "demo.json").write_text(json.dumps(doc, indent=1))
    print(f"wrote {OUT / 'demo.json'}")


if __name__ == "__main__":
    main()
