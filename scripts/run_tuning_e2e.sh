#!/usr/bin/env bash
# DEV ONLY. End-to-end run of the parameter-tuning harness against compose
# Postgres + the fake embedder, with the deterministic stub evaluator (no LLM).
#
# Usage:  DATABASE_URL=postgres://postgres:postgres@localhost:5432/controversies \
#         TUNING_DATABASE_URL=postgres://postgres:postgres@localhost:5432/controversies_tuning \
#         scripts/run_tuning_e2e.sh
# DATABASE_URL is wiped and used as the tuning SOURCE. Do NOT run in production.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${DATABASE_URL:?}" "${TUNING_DATABASE_URL:?}"

if [ -z "${EMBED_API_BASE_URL:-}" ]; then
    python3 scripts/fake_embed_server.py &
    EMBED_PID=$!
    trap 'kill "$EMBED_PID" 2>/dev/null || true' EXIT
    export EMBED_API_BASE_URL=http://localhost:8080
    sleep 1
fi

python3 scripts/tuning_fixture_geometry.py

tuning_db="${TUNING_DATABASE_URL##*/}"; tuning_db="${tuning_db%%\?*}"
psql "$DATABASE_URL" -q -c "DROP DATABASE IF EXISTS $tuning_db WITH (FORCE)"
psql "$DATABASE_URL" -q -c "CREATE DATABASE $tuning_db"
(cd ingest && go run ./cmd/ingest -stage=schema)
psql "$DATABASE_URL" -q -v ON_ERROR_STOP=1 -f scripts/tuning_seed.sql

psql "$DATABASE_URL" -q -c "DROP TABLE IF EXISTS tuning_marker"

echo "--- prepare must refuse the source under another spelling, without writing to it ---"
alt_url="${DATABASE_URL/localhost/127.0.0.1}"
[ "$alt_url" != "$DATABASE_URL" ] || { echo "FAIL: DATABASE_URL must use localhost for this check" >&2; exit 1; }
if SOURCE_DATABASE_URL="$DATABASE_URL" TUNING_DATABASE_URL="$alt_url" BG_RMPM_ID=500 tune/prepare.sh; then
    echo "FAIL: prepare.sh accepted the source database as the tuning database" >&2; exit 1
fi
if [ "$(psql "$DATABASE_URL" -tA -c "SELECT to_regclass('tuning_marker') IS NULL")" != t ]; then
    echo "FAIL: prepare.sh wrote to the source before refusing" >&2; exit 1
fi

SOURCE_DATABASE_URL="$DATABASE_URL" BG_RMPM_ID=500 tune/prepare.sh

session="$(mktemp -d)/session"
mkdir -p "$session/params"
cp tune/testdata/curated_fixture.csv "$session/curated.csv"
cat > "$session/config.json" <<'JSON'
{
  "curated_csv": "curated.csv",
  "bg_rmpm_id": 500,
  "max_runs": 10,
  "objective": {"epsilon": 0.001, "patience": 2},
  "bounds": {"SIM_THRESHOLD": {"type": "float", "min": 0.3, "max": 0.95}},
  "fixed": {"LEIDEN_SEED": 42},
  "evaluator": {"cmd": ["python3", "tune/testdata/stub_evaluator.py"], "timeout_s": 60}
}
JSON
echo '{"SIM_THRESHOLD": 0.95}' > "$session/params/0001.json"

echo "--- preflight must refuse the source DB (no marker, two groups) ---"
if TUNING_DATABASE_URL="$DATABASE_URL" uv run --quiet --project tune python tune/harness.py "$session"; then
    echo "FAIL: harness ran against an unprepared database" >&2; exit 1
fi

echo "--- harness ---"
uv run --quiet --project tune python tune/harness.py "$session"
uv run --quiet --project tune python tune/testdata/check_e2e.py "$session"
echo "session: $session"
