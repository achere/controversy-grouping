#!/usr/bin/env bash
# DEV ONLY. End-to-end incremental-stability harness: seeds a day-1 fixture,
# runs the pipeline, snapshots, applies a day-2 delta that preserves every
# existing id, re-runs, and reports on what moved.
#
# Usage:  DATABASE_URL=... scripts/run_incremental.sh
# Design: docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md
# Do NOT run in production.
set -euo pipefail

cd "$(dirname "$0")/.."
: "${DATABASE_URL:?DATABASE_URL is required}"

# Start the deterministic dev embedder unless one is already configured.
if [ -z "${EMBED_API_BASE_URL:-}" ]; then
    python3 scripts/fake_embed_server.py &
    EMBED_PID=$!
    trap 'kill "$EMBED_PID" 2>/dev/null || true' EXIT
    export EMBED_API_BASE_URL=http://localhost:8080
    sleep 1
fi

# Derive the fixture geometry from SIM_THRESHOLD so the bridge row actually
# clears the cutoff against BOTH pinned clusters. Some thresholds admit no
# bridge at all; the rest of the harness still runs in that case.
SKIP_BRIDGE=0
if GEOMETRY="$(python3 scripts/bridge_geometry.py)"; then
    eval "$GEOMETRY"
else
    SKIP_BRIDGE=1
    FIXTURE_B_TITLE='bonus'
    FIXTURE_BRIDGE_TITLE='bonus'
    echo
    echo "############################################################"
    echo "SKIPPED: merge-conflict case not constructible at"
    echo "         SIM_THRESHOLD=${SIM_THRESHOLD:-0.6}. Every other"
    echo "         invariant still runs."
    echo "############################################################"
    echo
fi

run_pipeline() {
    (cd ingest && go run ./cmd/ingest -stage=all)
    (cd cluster && uv run python cluster.py)
}

echo "--- day 1: seed, embed, graph, cluster ---"
psql "$DATABASE_URL" -q -v ON_ERROR_STOP=1 -v b_title="$FIXTURE_B_TITLE" \
     -f scripts/incremental_seed_day1.sql
run_pipeline

echo "--- snapshot day 1 ---"
psql "$DATABASE_URL" -q -v ON_ERROR_STOP=1 -c "
    DROP TABLE IF EXISTS incremental_day1;
    CREATE TABLE incremental_day1 AS
        SELECT id, bg_rmpm_id, cluster_id FROM controversies;"

echo "--- day 2: full reload preserving ids (INSERT-only delta), re-run ---"
psql "$DATABASE_URL" -q -v ON_ERROR_STOP=1 -v bridge_title="$FIXTURE_BRIDGE_TITLE" \
     -f scripts/incremental_seed_day2.sql
run_pipeline

echo "--- report ---"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -v skip_bridge="$SKIP_BRIDGE" \
     -f scripts/inspect_incremental.sql
