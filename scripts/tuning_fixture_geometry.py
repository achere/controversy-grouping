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
