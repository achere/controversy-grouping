#!/usr/bin/env python3
"""Write HLGD Facebook headlines into the scratch source database, which
tune/prepare.sh then copies into the explainer's tuning database.

Usage:
    seed.py --all        SOURCE_URL   # the 109-headline candidate pool
    seed.py --selection  SOURCE_URL   # only the headlines in datasets/hlgd/selection.json
"""
import argparse
import json
from pathlib import Path

import psycopg

import hlgd

HERE = Path(__file__).resolve().parent
SELECTION = HERE / "datasets" / "hlgd" / "selection.json"
POOL = HERE / ".cache" / "pool.json"
BG_RMPM_ID = 1
BG_RMPM_NAME = "FACEBOOK INC"


def main():
    ap = argparse.ArgumentParser()
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--all", action="store_true")
    which.add_argument("--selection", action="store_true")
    ap.add_argument("source_url")
    args = ap.parse_args()

    rows = hlgd.facebook_rows(hlgd.load_records())
    POOL.write_text(json.dumps(rows, indent=1))
    if args.selection:
        wanted = [r["id"] for r in json.loads(SELECTION.read_text())["records"]]
        by_id = {r["id"]: r for r in rows}
        missing = [i for i in wanted if i not in by_id]
        if missing:
            raise SystemExit(f"selection.json names ids not in the pool: {missing}")
        rows = [by_id[i] for i in wanted]

    with psycopg.connect(args.source_url) as conn:
        conn.execute("DELETE FROM controversies")
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name) "
                "VALUES (%s, %s, %s, '', %s)",
                [(r["id"], BG_RMPM_ID, r["headline"], BG_RMPM_NAME) for r in rows])
    print(f"seeded {len(rows)} headlines into the source database")


if __name__ == "__main__":
    main()
