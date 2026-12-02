#!/usr/bin/env bash
# Build the business explainer (spec: docs/superpowers/specs/2026-12-02-business-explainer-design.md).
#
#   explainer/build.sh pool    # seed + embed the 109 Facebook headlines, print the pool report
#   explainer/build.sh sweep   # reseed with selection.json's 15, run the knob grid -> data/demo.json
#   explainer/build.sh render  # data/demo.json -> out/playground.html, out/deck.pptx, out/deck.pdf
#
# pool and sweep need compose Postgres (Podman) and, for embedding, FreeLLMAPI.
# render needs neither.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/opt/libpq/bin:$PATH"

PG="${EXPLAINER_PG:-postgres://postgres:postgres@localhost:5432}"
export SOURCE_DATABASE_URL="$PG/explainer_source?sslmode=disable"
export TUNING_DATABASE_URL="$PG/controversies_explainer?sslmode=disable"
export BG_RMPM_ID=1
SOFFICE="${SOFFICE:-/Applications/LibreOffice.app/Contents/MacOS/soffice}"
py() { uv run --project explainer python "$@"; }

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

embed_env() {
    # Stand-in for production's text-embedding-3-large (spec §4).
    export EMBED_API_BASE_URL="${EMBED_API_BASE_URL:-http://127.0.0.1:3001/v1}"
    export EMBED_MODEL="${EMBED_MODEL:-gemini-embedding-001}"
    export EMBED_DIMENSIONS=1536 EMBED_BATCH_SIZE=100 EMBED_CONCURRENCY=2
    if [ -z "${EMBED_API_KEY:-}" ]; then
        EMBED_API_KEY="$(security find-generic-password -s freellmapi-unified-key -w)"
        export EMBED_API_KEY
    fi
}

case "${1:-}" in
    pool)
        need_postgres; embed_env
        py explainer/seed.py --all "$SOURCE_DATABASE_URL"
        tune/prepare.sh
        py explainer/pool_report.py "$TUNING_DATABASE_URL"
        ;;
    sweep)
        need_postgres; embed_env
        py explainer/seed.py --selection "$SOURCE_DATABASE_URL"
        tune/prepare.sh
        py explainer/sweep.py "$TUNING_DATABASE_URL"
        ;;
    render)
        mkdir -p explainer/out
        [ -d explainer/node_modules ] || (cd explainer && npm ci --no-audit --no-fund)
        py explainer/build_playground.py
        node explainer/build_deck.js
        # A private profile, so a LibreOffice window that is already open does not block the export.
        profile="$(mktemp -d)"
        "$SOFFICE" -env:UserInstallation="file://$profile" --headless \
            --convert-to pdf --outdir explainer/out explainer/out/deck.pptx >/dev/null 2>&1
        rm -rf "$profile"
        [ -s explainer/out/deck.pdf ] || { echo "PDF export failed" >&2; exit 1; }
        (cd explainer && node --test)   # drawing, template-readiness and materials checks
        echo "wrote explainer/out/playground.html, deck.pptx, deck.pdf"
        ;;
    *)
        sed -n '2,9p' "$0"; exit 2 ;;
esac
