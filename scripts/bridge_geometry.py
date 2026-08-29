#!/usr/bin/env python3
"""DEV ONLY. Derives the incremental fixture's mix expressions from
SIM_THRESHOLD so the fixture cannot silently rot when the threshold is tuned.

Prints shell-evalable assignments, or exits 1 when no bridge is constructible:

    eval "$(python3 scripts/bridge_geometry.py)"

Design: docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md
Do NOT run in production.
"""
import math
import os
import sys

# The bridge sits at BIAS * alpha from A, hence strictly closer to A than to B.
# At the midpoint (0.5) it would be equidistant and rule 2 would resolve by its
# tiebreak instead of by similarity, making the expected outcome depend on which
# cluster happened to draw the lower id.
BIAS = 0.45


def derive(threshold, dim):
    """Fixture geometry for a given SIM_THRESHOLD, or None if unconstructible.

    Cluster B is placed just BELOW the cutoff from cluster A, so A and B are two
    clusters on day 1 and the day-2 bridge only has to span a narrow gap. The
    naive alternative — B orthogonal to A — caps out at threshold 0.65, since a
    mix of two orthogonal tokens obeys cos_a^2 + cos_b^2 = 1.
    """
    margin = 3.0 / dim ** 0.5     # 3 sd of the near-orthogonality drift
    cos_ab = threshold - margin
    if cos_ab <= 0.0:
        return None
    alpha = math.acos(cos_ab)
    if math.cos((1.0 - BIAS) * alpha) < threshold + margin:
        return None
    return {
        "cos_ab": cos_ab,
        "b_title": _mix(math.cos(alpha), math.sin(alpha)),
        "bridge_title": _mix(math.cos(BIAS * alpha), math.sin(BIAS * alpha)),
    }


def _mix(w_spill, w_bonus):
    return f"{w_spill:.4f}*spill|MIX|{w_bonus:.4f}*bonus"


def main():
    threshold = float(os.environ.get("SIM_THRESHOLD", "0.6"))
    dim = int(os.environ.get("EMBED_DIMENSIONS", "1536"))
    geometry = derive(threshold, dim)
    if geometry is None:
        sys.exit(f"bridge_geometry: cannot construct a bridge at "
                 f"SIM_THRESHOLD={threshold} (EMBED_DIMENSIONS={dim}); "
                 f"cluster B cannot sit below the cutoff from A while still "
                 f"leaving a bridge angle that clears it on both sides")
    print(f"FIXTURE_B_TITLE='{geometry['b_title']}'")
    print(f"FIXTURE_BRIDGE_TITLE='{geometry['bridge_title']}'")


if __name__ == "__main__":
    main()
