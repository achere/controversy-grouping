#!/usr/bin/env python3
"""Explorable D3 force-graph export for one business group or one cluster.

Usage:
    uv run python visualize_cluster.py --group <bg_rmpm_id>
    uv run python visualize_cluster.py --cluster <cluster_id>
"""
import argparse
import os
import sys
from pathlib import Path

import psycopg

from graph_data import shape_cluster_graph, shape_group_graph
from graph_template import render_html

NODE_WARNING_THRESHOLD = 300
_VENDOR_D3 = Path(__file__).parent / "vendor" / "d3.v7.min.js"


def _dsn():
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        sys.exit("DATABASE_URL is not set")
    return dsn


def _fetch_group(conn, bg_rmpm_id):
    nodes = conn.execute(
        "SELECT id, title, left(body, 200), cluster_id FROM controversies "
        "WHERE bg_rmpm_id = %s", (bg_rmpm_id,)).fetchall()
    edges = conn.execute(
        "SELECT src_id, dst_id, weight FROM controversy_edges "
        "WHERE bg_rmpm_id = %s", (bg_rmpm_id,)).fetchall()
    return nodes, edges


def _fetch_cluster(conn, cluster_id):
    members = conn.execute(
        "SELECT id, title, left(body, 200), bg_rmpm_id, cluster_id FROM controversies "
        "WHERE cluster_id = %s", (cluster_id,)).fetchall()
    if not members:
        return [], [], []
    bg_rmpm_id = members[0][3]
    assert all(m[3] == bg_rmpm_id for m in members), \
        f"cluster {cluster_id} spans multiple bg_rmpm_id — invariant violated"
    member_rows = [(m[0], m[1], m[2], m[4]) for m in members]
    member_ids = [m[0] for m in member_rows]
    edges = conn.execute(
        "SELECT src_id, dst_id, weight FROM controversy_edges "
        "WHERE bg_rmpm_id = %s AND (src_id = ANY(%s) OR dst_id = ANY(%s))",
        (bg_rmpm_id, member_ids, member_ids)).fetchall()
    member_id_set = set(member_ids)
    neighbor_ids = {e[0] for e in edges if e[0] not in member_id_set} | \
                   {e[1] for e in edges if e[1] not in member_id_set}
    neighbor_rows = []
    if neighbor_ids:
        neighbor_rows = conn.execute(
            "SELECT id, title, left(body, 200), cluster_id FROM controversies "
            "WHERE id = ANY(%s)", (list(neighbor_ids),)).fetchall()
    return member_rows, neighbor_rows, edges


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--group", type=int, help="bg_rmpm_id to render")
    target.add_argument("--cluster", type=int, help="cluster_id to render")
    args = parser.parse_args()

    dsn = _dsn()
    if not _VENDOR_D3.exists():
        sys.exit(f"vendored D3 not found at {_VENDOR_D3} — see cluster/vendor/")
    d3_source = _VENDOR_D3.read_text(encoding="utf-8")

    with psycopg.connect(dsn, autocommit=True) as conn:
        if args.group is not None:
            nodes, edges = _fetch_group(conn, args.group)
            if not nodes:
                sys.exit(f"no controversies found for bg_rmpm_id={args.group}")
            graph = shape_group_graph(nodes, edges)
            title = f"Group {args.group}"
            out_path = Path(f"graph_group_{args.group}.html")
        else:
            member_rows, neighbor_rows, edges = _fetch_cluster(conn, args.cluster)
            if not member_rows:
                sys.exit(f"no controversies found for cluster_id={args.cluster}")
            graph = shape_cluster_graph(member_rows, neighbor_rows, edges)
            title = f"Cluster {args.cluster}"
            out_path = Path(f"graph_cluster_{args.cluster}.html")

    node_count = len(graph["nodes"])
    if node_count > NODE_WARNING_THRESHOLD:
        message = f"warning: {node_count} nodes is a lot to render readably"
        if args.group is not None:
            message += "; consider --cluster for a narrower view"
        print(message, file=sys.stderr)

    out_path.write_text(render_html(graph, title, d3_source), encoding="utf-8")
    print(out_path)


if __name__ == "__main__":
    main()
