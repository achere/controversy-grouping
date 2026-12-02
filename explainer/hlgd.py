"""HLGD (Headline Grouping Dataset, NAACL 2021) access: download the release
file once into .cache/ and pick the Facebook headlines of timeline 8."""
import json
import re
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

URL = ("https://github.com/tingofurro/headline_grouping/releases/download/0.1/"
       "hlgd_original_annotations.json")
CACHE = Path(__file__).resolve().parent / ".cache" / "hlgd_original_annotations.json"
TIMELINE = 8
_FACEBOOK = re.compile(r"facebook|zuckerberg", re.I)


def load_records(cache=CACHE):
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(URL, headers={"User-Agent": "controversy-explainer"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            cache.write_bytes(resp.read())
    return json.loads(cache.read_text())


def _outlet(url):
    host = urlparse(url).hostname or ""
    return host[4:] if host.startswith("www.") else host


def facebook_rows(records):
    """Timeline-8 headlines that name Facebook or Zuckerberg. `id` is the
    record's 1-based position in the release file, stable for release 0.1."""
    out = []
    for pos, r in enumerate(records, start=1):
        if r["timeline_idx"] != TIMELINE or not _FACEBOOK.search(r["headline"]):
            continue
        out.append({
            "id": pos,
            "headline": r["headline"],
            "date": r["date"],
            "url": r["url"],
            "outlet": _outlet(r["url"]),
            "global_group": r["global_group"],
            "annotations": [r[f"annot_{k}_group"] for k in range(1, 6)],
        })
    return out


def panel_agreement(a, b):
    """(people who put rows a and b in one group, people on the panel).
    Group ids are per person, so they are compared person by person."""
    pairs = list(zip(a["annotations"], b["annotations"]))
    return sum(x == y for x, y in pairs), len(pairs)
