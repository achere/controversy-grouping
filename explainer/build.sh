#!/usr/bin/env bash
# Build the business explainer (specs: docs/superpowers/specs/2026-12-02-business-explainer-design.md
# and 2026-12-03-explainer-real-data-design.md).
#
#   explainer/build.sh pool              # HLGD: seed + embed the 109 Facebook headlines, print the pool report
#   explainer/build.sh check  [DATASET]  # check the picks in datasets/DATASET/selection.json (seconds)
#   explainer/build.sh sweep  [DATASET]  # seed the picks, run the knob grid -> datasets/DATASET/demo.json
#   explainer/build.sh render [DATASET]  # demo.json -> datasets/DATASET/out/ (deck.pptx, deck.pdf, playground.html)
#
# DATASET defaults to hlgd, which uses local Podman Postgres and FreeLLMAPI.
# A postgres dataset reads EXPLAINER_SOURCE_URL / EXPLAINER_SOURCE_SCHEMA and
# writes only its scratch schema in EXPLAINER_SCRATCH_URL (explainer/PICKING.md).
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/opt/libpq/bin:$PATH"

stage="${1:-}"
name="${2:-hlgd}"
if [[ ! "$name" =~ ^[a-z0-9_]+$ ]]; then
    echo "dataset name must match [a-z0-9_]+" >&2; exit 2
fi
DIR="explainer/datasets/$name"
SOFFICE="${SOFFICE:-/Applications/LibreOffice.app/Contents/MacOS/soffice}"
py() { uv run --project explainer python "$@"; }

need_file() {
    [ -f "$1" ] || { echo "$1 does not exist" >&2; exit 1; }
}

kind() {
    need_file "$DIR/selection.json"
    py -c 'import json, sys; print(json.load(open(sys.argv[1]))["source"]["kind"])' "$DIR/selection.json"
}

# ---- HLGD: local Podman Postgres and FreeLLMAPI ----
hlgd_env() {
    PG="${EXPLAINER_PG:-postgres://postgres:postgres@localhost:5432}"
    export SOURCE_DATABASE_URL="$PG/explainer_source?sslmode=disable"
    export TUNING_DATABASE_URL="$PG/controversies_explainer?sslmode=disable"
    export BG_RMPM_ID=1
}

need_postgres() {
    if ! psql "$PG/postgres?sslmode=disable" -tAc 'SELECT 1' >/dev/null 2>&1; then
        echo "Postgres is not reachable at $PG. Start it with:" >&2
        echo "  podman machine start" >&2
        echo "  podman compose up -d" >&2
        exit 1
    fi
    for db in explainer_source controversies_explainer; do
        if [ "$(psql "$PG/postgres?sslmode=disable" -tAc "SELECT 1 FROM pg_database WHERE datname = '$db'")" != 1 ]; then
            psql "$PG/postgres?sslmode=disable" -qc "CREATE DATABASE $db"
        fi
    done
    (cd ingest && DATABASE_URL="$SOURCE_DATABASE_URL" go run ./cmd/ingest -stage=schema)
}

hlgd_embed_env() {
    # Stand-in for production's text-embedding-3-large (spec 2026-12-02 §4).
    export EMBED_API_BASE_URL="${EMBED_API_BASE_URL:-http://127.0.0.1:3001/v1}"
    export EMBED_MODEL="${EMBED_MODEL:-gemini-embedding-001}"
    export EMBED_DIMENSIONS=1536 EMBED_BATCH_SIZE=100 EMBED_CONCURRENCY=2
    if [ -z "${EMBED_API_KEY:-}" ]; then
        EMBED_API_KEY="$(security find-generic-password -s freellmapi-unified-key -w)"
        export EMBED_API_KEY
    fi
}

# ---- Render: one dataset folder -> its out/, then the Node checks ----
render_dir() {   # render_dir DIR [pdf]
    local dir="$1"
    mkdir -p "$dir/out"
    EXPLAINER_DATASET_DIR="$PWD/$dir" py explainer/build_playground.py
    EXPLAINER_DATASET_DIR="$PWD/$dir" node explainer/build_deck.js
    if [ "${2:-}" = pdf ]; then
        if [ -x "$SOFFICE" ]; then
            # A private profile, so a LibreOffice window that is already open does not block the export.
            profile="$(mktemp -d)"
            "$SOFFICE" -env:UserInstallation="file://$profile" --headless \
                --convert-to pdf --outdir "$dir/out" "$dir/out/deck.pptx" >/dev/null 2>&1
            rm -rf "$profile"
            [ -s "$dir/out/deck.pdf" ] || { echo "PDF export failed" >&2; exit 1; }
        else
            echo "WARN no LibreOffice at $SOFFICE: skipping deck.pdf (set SOFFICE)" >&2
        fi
    fi
}

case "$stage" in
    pool)
        [ "$name" = hlgd ] || { echo "pool is HLGD-only" >&2; exit 2; }
        hlgd_env; need_postgres; hlgd_embed_env
        py explainer/seed.py --all "$SOURCE_DATABASE_URL"
        tune/prepare.sh
        py explainer/pool_report.py "$TUNING_DATABASE_URL"
        ;;
    check)
        if [ "$(kind)" = hlgd ]; then hlgd_env; fi
        py explainer/check.py "$name"
        ;;
    sweep)
        if [ "$(kind)" = hlgd ]; then
            hlgd_env; need_postgres; hlgd_embed_env
            py explainer/seed.py --selection "$SOURCE_DATABASE_URL"
            tune/prepare.sh
            py explainer/check.py "$name"
        else
            py explainer/check.py "$name"
            py explainer/seed_db.py "$name"
        fi
        py explainer/sweep.py "$name"
        ;;
    render)
        need_file "$DIR/demo.json"
        [ -d explainer/node_modules ] || (cd explainer && npm ci --no-audit --no-fund)
        render_dir "$DIR" pdf
        # Drawing, template-readiness and materials checks on this dataset ...
        (cd explainer && EXPLAINER_DATASET_DIR="$PWD/datasets/$name" node --test)
        # ... and on a non-HLGD fixture, so no HLGD wording leaks into a real build.
        py explainer/fixture.py
        render_dir explainer/.cache/fixture
        (cd explainer && EXPLAINER_DATASET_DIR="$PWD/.cache/fixture" EXPLAINER_FIXTURE=1 node --test)
        echo "wrote $DIR/out/playground.html, deck.pptx, deck.pdf"
        ;;
    *)
        sed -n '4,12p' "$0"; exit 2 ;;
esac
