#!/usr/bin/env bash
# Build (or refresh) the tuning database for ONE business group: schema, a copy
# of that group's controversies from the source DB, a tuning_marker row, and an
# incremental embed (content-hash; re-running is cheap). Never writes to the
# source. The harness refuses to run against a DB this script didn't prepare.
#
# Usage:  SOURCE_DATABASE_URL=... TUNING_DATABASE_URL=... BG_RMPM_ID=... \
#         EMBED_API_BASE_URL=... [EMBED_API_KEY=...] tune/prepare.sh
set -euo pipefail
cd "$(dirname "$0")/.."
: "${SOURCE_DATABASE_URL:?}" "${TUNING_DATABASE_URL:?}" "${BG_RMPM_ID:?}"
[[ "$BG_RMPM_ID" =~ ^-?[0-9]+$ ]] || { echo "BG_RMPM_ID must be an integer" >&2; exit 1; }
q() { psql "$1" -tA -v ON_ERROR_STOP=1 -c "$2"; }

# Every check below is read-only and runs BEFORE anything is written, so a
# tuning URL that reaches the source under another spelling (host alias, other
# user, extra params) is refused without touching it. Compare servers, not URLs.
ident="SELECT current_database() || '@' || coalesce(host(inet_server_addr()), 'socket') || ':' || current_setting('port')"
if [ "$SOURCE_DATABASE_URL" = "$TUNING_DATABASE_URL" ] \
   || [ "$(q "$SOURCE_DATABASE_URL" "$ident")" = "$(q "$TUNING_DATABASE_URL" "$ident")" ]; then
    echo "SOURCE_DATABASE_URL and TUNING_DATABASE_URL point at the same database" >&2; exit 1
fi

# Refuse a DB that holds anything but an earlier prepare of this same group.
# BG_RMPM_ID was validated as an integer above, so interpolating it is safe.
if [ "$(q "$TUNING_DATABASE_URL" "SELECT to_regclass('public.tuning_marker') IS NOT NULL")" = t ]; then
    foreign="$(q "$TUNING_DATABASE_URL" "SELECT EXISTS (SELECT 1 FROM tuning_marker WHERE bg_rmpm_id <> $BG_RMPM_ID)")"
elif [ "$(q "$TUNING_DATABASE_URL" "SELECT to_regclass('public.controversies') IS NOT NULL")" = t ]; then
    foreign="$(q "$TUNING_DATABASE_URL" "SELECT EXISTS (SELECT 1 FROM controversies)")"
else
    foreign=f
fi
if [ "$foreign" != "f" ]; then
    echo "tuning DB already holds other data; use an empty database" >&2; exit 1
fi

(cd ingest && DATABASE_URL="$TUNING_DATABASE_URL" go run ./cmd/ingest -stage=schema)
psql "$TUNING_DATABASE_URL" -q -v ON_ERROR_STOP=1 \
     -c "CREATE TABLE IF NOT EXISTS tuning_marker (bg_rmpm_id BIGINT NOT NULL)"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
# The source is only ever read, in a read-only transaction.
PGOPTIONS='-c default_transaction_read_only=on' psql "$SOURCE_DATABASE_URL" -q -v ON_ERROR_STOP=1 -c \
  "\copy (SELECT id, bg_rmpm_id, title, body, bg_rmpm_name FROM controversies WHERE bg_rmpm_id = $BG_RMPM_ID) TO '$tmp/rows.csv' WITH (FORMAT csv)"

psql "$TUNING_DATABASE_URL" -q -v ON_ERROR_STOP=1 <<SQL
BEGIN;
CREATE TEMP TABLE src (id BIGINT, bg_rmpm_id BIGINT, title TEXT, body TEXT, bg_rmpm_name TEXT);
\copy src FROM '$tmp/rows.csv' WITH (FORMAT csv)
DELETE FROM controversies WHERE id NOT IN (SELECT id FROM src);
INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name)
  SELECT id, bg_rmpm_id, title, body, bg_rmpm_name FROM src
ON CONFLICT (id) DO UPDATE SET bg_rmpm_id = EXCLUDED.bg_rmpm_id, title = EXCLUDED.title,
  body = EXCLUDED.body, bg_rmpm_name = EXCLUDED.bg_rmpm_name;
TRUNCATE tuning_marker;
INSERT INTO tuning_marker VALUES ($BG_RMPM_ID);
COMMIT;
SQL

n="$(psql "$TUNING_DATABASE_URL" -tA -c 'SELECT count(*) FROM controversies')"
[ "$n" -gt 0 ] || { echo "no controversies for bg_rmpm_id=$BG_RMPM_ID in the source" >&2; exit 1; }
echo "copied $n controversies for bg_rmpm_id=$BG_RMPM_ID; embedding (incremental)…"
(cd ingest && DATABASE_URL="$TUNING_DATABASE_URL" go run ./cmd/ingest -stage=embed)
