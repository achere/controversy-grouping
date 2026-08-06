# Explorable Cluster Graph Visualization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `cluster/visualize_cluster.py` script that renders one business group's (`--group <bg_rmpm_id>`) or one cluster's (`--cluster <cluster_id>`) controversies and edges as a self-contained, offline, pan/zoom/drag-able D3 force-directed HTML graph — a visual companion to `scripts/inspect_clusters.sql`.

**Architecture:** Three files in `cluster/`: `graph_data.py` (pure row→JSON shaping, two functions, no I/O), `graph_template.py` (pure JSON→HTML rendering, no I/O), and `visualize_cluster.py` (the CLI — argument parsing, the only file that touches Postgres or the filesystem). A vendored copy of D3 (`cluster/vendor/d3.v7.min.js`) is inlined into every generated HTML file so the output has zero external dependencies.

**Tech Stack:** Python (`uv`), `psycopg[binary]` (already a `cluster/` dependency — no new dependency), D3 v7 (vendored, not CDN), PostgreSQL 16 + pgvector (compose), stdlib `argparse`/`json`/`html`.

**Spec:** `docs/superpowers/specs/2026-08-06-visualize-cluster-graph-design.md`

## Global Constraints

- **POC — NO automated tests** (project-wide decision; spec §7). Every task's verification step is a manual `python -c` / `psql` / CLI check against real output, not a test framework. Do not add `pytest` or any test runner.
- **Script lives in `cluster/`, not `scripts/`**, and runs via `cd cluster && uv run python visualize_cluster.py ...` — the same invocation style as `cluster.py`, reusing `cluster/pyproject.toml`'s existing `psycopg[binary]` dependency. There is no PEP 723 inline-script-metadata usage anywhere in this repo; don't introduce one.
- **D3 is vendored at `cluster/vendor/d3.v7.min.js` and inlined into every generated HTML file** — the output must open with zero network requests. Never reference a CDN `<script src="https://...">`.
- **Discovery of which `bg_rmpm_id`/`cluster_id` to look at is explicitly out of scope** (spec §7) — `scripts/inspect_clusters.sql` already ranks candidates. Do not build a ranking/index page.
- **Generated `graph_*.html` files are build output, not source** — gitignore them (Task 4).
- **Do all implementation on a feature branch, never on `main`.**
- Bring up the DB + fake embedder before Task 5 (the only task that needs a live pipeline):
  ```bash
  podman machine start                 # if the Podman VM is not already running
  podman compose up -d db              # pgvector/pgvector:pg16 on :5432
  EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &   # DEV-ONLY deterministic embeddings on :8080
  ```
  Shell env for Task 5 (export once per shell):
  ```bash
  export DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable'
  export EMBED_API_BASE_URL='http://localhost:8080'
  export EMBED_API_KEY='dummy'
  export EMBED_DIMENSIONS=1536
  ```

---

### Task 1: Vendor D3

Fetch D3 v7's UMD build and commit it. Everything else depends on this file existing.

**Files:**
- Create: `cluster/vendor/d3.v7.min.js`

**Interfaces:**
- Consumes: nothing.
- Produces (for Task 4): a file at `cluster/vendor/d3.v7.min.js` whose full text, when placed inside an inline `<script>` tag, defines the global `d3` object (`forceSimulation`, `forceLink`, `forceManyBody`, `forceCenter`, `forceCollide`, `zoom`, `drag`, `select`, `scaleOrdinal`, `scaleLinear`, `schemeTableau10`, `min`, `max`).

- [ ] **Step 1: Create the vendor directory and fetch D3**

```bash
mkdir -p cluster/vendor
curl -sL https://cdn.jsdelivr.net/npm/d3@7/dist/d3.min.js -o cluster/vendor/d3.v7.min.js
```

- [ ] **Step 2: Verify it downloaded correctly**

```bash
wc -c cluster/vendor/d3.v7.min.js
head -c 200 cluster/vendor/d3.v7.min.js
```

Expected: file size in the hundreds-of-KB range (D3 7.x minified is roughly 250-280KB), and the head starts with `// https://d3js.org` followed by a minified UMD wrapper (`!function(t,n){...}`). If the file is small (a few KB) or looks like an HTML error page, the fetch failed — check the URL/network and retry.

- [ ] **Step 3: Confirm it defines the `d3` global under Node**

```bash
node -e "global.window=global; require('./cluster/vendor/d3.v7.min.js'); console.log(typeof d3.forceSimulation, typeof d3.zoom, typeof d3.schemeTableau10)"
```

Expected: `function function object`. (If `node` isn't available, skip this step — Task 3's/Task 5's browser-facing checks cover the same ground.)

- [ ] **Step 4: Commit**

```bash
git add cluster/vendor/d3.v7.min.js
git commit -m "chore: vendor D3 v7 for offline graph rendering"
```

---

### Task 2: Graph data shaping (`cluster/graph_data.py`)

Two pure functions that turn DB row tuples into the `{"nodes": [...], "edges": [...]}` shape the renderer consumes. No DB access, no file I/O — this is the part of the design that's easy to get right in isolation.

**Files:**
- Create: `cluster/graph_data.py`

**Interfaces:**
- Consumes: nothing (pure).
- Produces (for Task 4):
  - `shape_group_graph(node_rows, edge_rows) -> dict` where `node_rows` is an iterable of `(id, title, body, cluster_id)` and `edge_rows` is an iterable of `(src_id, dst_id, weight)`. Every node comes out `in_focus: True`.
  - `shape_cluster_graph(member_rows, neighbor_rows, edge_rows) -> dict` where `member_rows` and `neighbor_rows` are both iterables of `(id, title, body, cluster_id)` (caller guarantees disjoint ids), `edge_rows` is `(src_id, dst_id, weight)`. Members come out `in_focus: True`, neighbors `in_focus: False`.
  - Both return `{"nodes": [{"id": int, "title": str, "body": str, "cluster_id": int | None, "in_focus": bool}, ...], "edges": [{"source": int, "target": int, "weight": float}, ...]}`.

- [ ] **Step 1: Write `cluster/graph_data.py`**

```python
"""Pure functions shaping controversy/edge DB rows into the {nodes, edges}
JSON graph_template.render_html renders. No DB access, no file I/O."""


def shape_group_graph(node_rows, edge_rows):
    """node_rows: iterable of (id, title, body, cluster_id) for one bg_rmpm_id.
    edge_rows: iterable of (src_id, dst_id, weight) for the same bg_rmpm_id.
    There is no boundary concept at group scope, so every node is in_focus."""
    nodes = [
        {"id": nid, "title": title, "body": body, "cluster_id": cluster_id, "in_focus": True}
        for nid, title, body, cluster_id in node_rows
    ]
    edges = [
        {"source": src, "target": dst, "weight": float(weight)}
        for src, dst, weight in edge_rows
    ]
    return {"nodes": nodes, "edges": edges}


def shape_cluster_graph(member_rows, neighbor_rows, edge_rows):
    """member_rows: iterable of (id, title, body, cluster_id) for the target
    cluster (in_focus=True). neighbor_rows: iterable of (id, title, body,
    cluster_id) for the other endpoint of edges reaching outside the cluster
    (in_focus=False). edge_rows: iterable of (src_id, dst_id, weight) touching
    any member. Caller guarantees member_rows and neighbor_rows are disjoint
    by id."""
    nodes = [
        {"id": nid, "title": title, "body": body, "cluster_id": cluster_id, "in_focus": True}
        for nid, title, body, cluster_id in member_rows
    ]
    nodes += [
        {"id": nid, "title": title, "body": body, "cluster_id": cluster_id, "in_focus": False}
        for nid, title, body, cluster_id in neighbor_rows
    ]
    edges = [
        {"source": src, "target": dst, "weight": float(weight)}
        for src, dst, weight in edge_rows
    ]
    return {"nodes": nodes, "edges": edges}
```

- [ ] **Step 2: Manually verify `shape_group_graph`**

```bash
cd cluster && uv run python -c "
from graph_data import shape_group_graph
g = shape_group_graph(
    [(1, 'Spill', 'A spill', 5), (2, 'Spill', 'A spill', 5), (3, 'Bonus scandal', 'Big bonuses', 6)],
    [(1, 2, 0.95)],
)
assert g == {
    'nodes': [
        {'id': 1, 'title': 'Spill', 'body': 'A spill', 'cluster_id': 5, 'in_focus': True},
        {'id': 2, 'title': 'Spill', 'body': 'A spill', 'cluster_id': 5, 'in_focus': True},
        {'id': 3, 'title': 'Bonus scandal', 'body': 'Big bonuses', 'cluster_id': 6, 'in_focus': True},
    ],
    'edges': [{'source': 1, 'target': 2, 'weight': 0.95}],
}, g
print('ok')
"
```

Expected: `ok`. (Run from `cluster/` so the bare `from graph_data import ...` resolves.)

- [ ] **Step 3: Manually verify `shape_cluster_graph`**

```bash
cd cluster && uv run python -c "
from graph_data import shape_cluster_graph
g = shape_cluster_graph(
    [(1, 'Spill', 'A spill', 5), (2, 'Spill', 'A spill', 5)],
    [(3, 'Bonus scandal', 'Big bonuses', 6)],
    [(1, 2, 0.95), (2, 3, 0.62)],
)
assert g == {
    'nodes': [
        {'id': 1, 'title': 'Spill', 'body': 'A spill', 'cluster_id': 5, 'in_focus': True},
        {'id': 2, 'title': 'Spill', 'body': 'A spill', 'cluster_id': 5, 'in_focus': True},
        {'id': 3, 'title': 'Bonus scandal', 'body': 'Big bonuses', 'cluster_id': 6, 'in_focus': False},
    ],
    'edges': [{'source': 1, 'target': 2, 'weight': 0.95}, {'source': 2, 'target': 3, 'weight': 0.62}],
}, g
print('ok')
"
```

Expected: `ok`.

- [ ] **Step 4: Commit**

```bash
git add cluster/graph_data.py
git commit -m "feat: pure row-to-graph-JSON shaping for cluster visualization"
```

---

### Task 3: HTML renderer (`cluster/graph_template.py`)

Turns a `{nodes, edges}` dict plus the vendored D3 source into one self-contained HTML string: force simulation, zoom/pan/drag, hover tooltip, cluster-color legend, dashed styling for `in_focus: False` nodes.

**Files:**
- Create: `cluster/graph_template.py`

**Interfaces:**
- Consumes: the `{"nodes": [...], "edges": [...]}` shape produced by Task 2's functions.
- Produces (for Task 4): `render_html(graph: dict, title: str, d3_source: str) -> str` — a complete `<!doctype html>` document as a string, with `d3_source` inlined verbatim in a `<script>` tag (no external `<script src>`).

- [ ] **Step 1: Write `cluster/graph_template.py`**

```python
"""Pure {nodes, edges} JSON -> self-contained HTML rendering. No DB access,
no file I/O — the caller (visualize_cluster.py) reads the vendored D3 source
and writes the output file."""
import html
import json

_STYLE = """<style>
body { margin: 0; font: 13px sans-serif; background: #111; color: #eee; }
svg { width: 100vw; height: 100vh; display: block; }
.edge { stroke: #888; }
.node-focus { stroke: #fff; stroke-width: 1.5px; }
.node-outside { stroke-dasharray: 3,2; opacity: 0.6; }
#legend { position: fixed; top: 8px; left: 8px; background: rgba(0,0,0,0.6); padding: 8px; border-radius: 4px; }
#legend div { display: flex; align-items: center; gap: 6px; margin: 2px 0; }
#legend span.swatch { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
#tooltip { position: fixed; pointer-events: none; background: rgba(0,0,0,0.9); color: #fff;
           padding: 6px 8px; border-radius: 4px; font-size: 12px; max-width: 320px; display: none; z-index: 10; }
</style>"""

_RENDER_JS = """
const width = window.innerWidth, height = window.innerHeight;
const svg = d3.select("svg");
const g = svg.append("g");

svg.call(d3.zoom().scaleExtent([0.1, 8]).on("zoom", (event) => {
  g.attr("transform", event.transform);
}));

const clusterIds = Array.from(new Set(graph.nodes.map(d => d.cluster_id)))
  .filter(c => c !== null)
  .sort((a, b) => a - b);
const color = d3.scaleOrdinal(d3.schemeTableau10).domain(clusterIds);
const colorFor = d => d.cluster_id === null ? "#666" : color(d.cluster_id);

const weights = graph.edges.map(e => e.weight);
const minW = weights.length ? Math.min(...weights) : 0;
const maxW = weights.length ? Math.max(...weights) : 1;
const widthScale = d3.scaleLinear().domain([minW, maxW]).range([1, 6]).clamp(true);
const opacityScale = d3.scaleLinear().domain([minW, maxW]).range([0.3, 0.9]).clamp(true);

const legend = d3.select("#legend");
const legendIds = graph.nodes.some(d => d.cluster_id === null) ? [...clusterIds, null] : clusterIds;
legendIds.forEach(cid => {
  const row = legend.append("div");
  row.append("span").attr("class", "swatch").style("background", cid === null ? "#666" : color(cid));
  row.append("span").text(cid === null ? "unclustered" : `cluster ${cid}`);
});

const simulation = d3.forceSimulation(graph.nodes)
  .force("link", d3.forceLink(graph.edges).id(d => d.id).distance(e => 120 * (1 - e.weight) + 20))
  .force("charge", d3.forceManyBody().strength(-200))
  .force("center", d3.forceCenter(width / 2, height / 2))
  .force("collide", d3.forceCollide(14));

const link = g.append("g").selectAll("line").data(graph.edges).join("line")
  .attr("class", "edge")
  .attr("stroke-width", d => widthScale(d.weight))
  .attr("stroke-opacity", d => opacityScale(d.weight));

const node = g.append("g").selectAll("circle").data(graph.nodes).join("circle")
  .attr("r", 8)
  .attr("fill", colorFor)
  .attr("class", d => d.in_focus ? "node-focus" : "node-outside")
  .call(drag(simulation));

const tooltip = d3.select("#tooltip");
node.on("mouseover", (event, d) => {
  tooltip.style("display", "block").html(
    `<b>${d.title}</b><br>id ${d.id} &middot; cluster ${d.cluster_id ?? "none"}<br>${d.body ?? ""}`
  );
}).on("mousemove", (event) => {
  tooltip.style("left", (event.clientX + 12) + "px").style("top", (event.clientY + 12) + "px");
}).on("mouseout", () => {
  tooltip.style("display", "none");
});

simulation.on("tick", () => {
  link.attr("x1", d => d.source.x).attr("y1", d => d.source.y)
      .attr("x2", d => d.target.x).attr("y2", d => d.target.y);
  node.attr("cx", d => d.x).attr("cy", d => d.y);
});

function drag(sim) {
  function dragstarted(event, d) {
    if (!event.active) sim.alphaTarget(0.3).restart();
    d.fx = d.x; d.fy = d.y;
  }
  function dragged(event, d) {
    d.fx = event.x; d.fy = event.y;
  }
  function dragended(event, d) {
    if (!event.active) sim.alphaTarget(0);
    d.fx = null; d.fy = null;
  }
  return d3.drag().on("start", dragstarted).on("drag", dragged).on("end", dragended);
}
"""


def render_html(graph, title, d3_source):
    """graph: {"nodes": [...], "edges": [...]} from graph_data.py.
    title: page heading, e.g. "Group 100" or "Cluster 5".
    d3_source: full text of the vendored D3 build, inlined so the output
    file has no external script dependency."""
    escaped_title = html.escape(title)
    data_json = json.dumps(graph)
    return (
        "<!doctype html>\n<html>\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{escaped_title}</title>\n"
        f"{_STYLE}\n"
        "</head>\n<body>\n"
        f'<h3 id="page-title" style="position:fixed;top:8px;right:8px;margin:0;font-weight:normal;">{escaped_title}</h3>\n'
        "<div id=\"legend\"></div>\n<div id=\"tooltip\"></div>\n<svg></svg>\n"
        f"<script>{d3_source}</script>\n"
        f"<script>\nconst graph = {data_json};\n{_RENDER_JS}\n</script>\n"
        "</body>\n</html>\n"
    )
```

- [ ] **Step 2: Manually verify structure with a fixture**

```bash
cd cluster && uv run python -c "
from graph_template import render_html
html_out = render_html(
    {'nodes': [{'id': 1, 'title': 'Spill', 'body': 'A spill', 'cluster_id': 5, 'in_focus': True}], 'edges': []},
    'Group 100',
    '/* fake-d3 */ window.d3 = {};',
)
assert '<title>Group 100</title>' in html_out
assert '/* fake-d3 */ window.d3 = {};' in html_out
assert '\"id\": 1' in html_out and '\"title\": \"Spill\"' in html_out
assert '<script src=' not in html_out
assert html_out.strip().startswith('<!doctype html>')
print('ok')
"
```

Expected: `ok`.

- [ ] **Step 3: Manually verify HTML-escaping of the title**

```bash
cd cluster && uv run python -c "
from graph_template import render_html
html_out = render_html({'nodes': [], 'edges': []}, '<script>alert(1)</script>', 'x')
assert '<script>alert(1)</script>' not in html_out
assert '&lt;script&gt;' in html_out
print('ok')
"
```

Expected: `ok`.

- [ ] **Step 4: Commit**

```bash
git add cluster/graph_template.py
git commit -m "feat: D3 force-graph HTML renderer for cluster visualization"
```

---

### Task 4: CLI (`cluster/visualize_cluster.py`)

Wires Tasks 2 and 3 to Postgres: parses `--group`/`--cluster`, runs the queries from spec §5, writes the output file.

**Files:**
- Create: `cluster/visualize_cluster.py`
- Modify: `.gitignore`

**Interfaces:**
- Consumes: `shape_group_graph`, `shape_cluster_graph` from `graph_data.py` (Task 2); `render_html` from `graph_template.py` (Task 3); `cluster/vendor/d3.v7.min.js` (Task 1).
- Produces: nothing consumed by later tasks — this is the end-user entry point. Writes `graph_group_<id>.html` or `graph_cluster_<id>.html` to the current directory and prints its path to stdout.

- [ ] **Step 1: Write `cluster/visualize_cluster.py`**

```python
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
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--group", type=int, help="bg_rmpm_id to render")
    target.add_argument("--cluster", type=int, help="cluster_id to render")
    args = parser.parse_args()

    dsn = _dsn()
    d3_source = _VENDOR_D3.read_text()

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
        print(
            f"warning: {node_count} nodes is a lot to render readably; "
            "consider --cluster for a narrower view",
            file=sys.stderr,
        )

    out_path.write_text(render_html(graph, title, d3_source))
    print(out_path)


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Gitignore generated output**

Add to `.gitignore` (new line, anywhere — e.g. right after `*.pyc`):

```
graph_group_*.html
graph_cluster_*.html
```

- [ ] **Step 3: Verify argument handling (no DB needed)**

```bash
cd cluster && uv run python visualize_cluster.py; echo "exit=$?"
```

Expected: argparse error `one of the arguments --group --cluster is required`, `exit=2`.

```bash
cd cluster && uv run python visualize_cluster.py --group 1 --cluster 2; echo "exit=$?"
```

Expected: argparse error `argument --cluster: not allowed with argument --group`, `exit=2`.

```bash
cd cluster && env -u DATABASE_URL uv run python visualize_cluster.py --group 1; echo "exit=$?"
```

Expected: `DATABASE_URL is not set`, `exit=1`.

- [ ] **Step 4: Commit**

```bash
git add cluster/visualize_cluster.py .gitignore
git commit -m "feat: visualize_cluster.py CLI — group/cluster graph export"
```

---

### Task 5: End-to-end validation against dev-seeded data

Run the real pipeline (fake embeddings, `dev_seed.sql`), generate both a `--group` and a `--cluster` graph, and confirm the output is structurally correct and fully offline. This is the closest thing to an automated check this POC allows (§ Global Constraints) — final visual confirmation (does it *look* right in a browser) is a manual step at the end.

**Files:** none created/modified — this exercises Tasks 1-4 against a live database.

**Interfaces:**
- Consumes: `visualize_cluster.py` (Task 4), the full existing pipeline (`ingest`, `cluster.py`), `ingest/internal/db/dev_seed.sql`.
- Produces: nothing for later tasks — this is the last task in the plan.

- [ ] **Step 1: Bring up the DB, fake embedder, schema, and seed data**

From the repo root, with the env vars from Global Constraints exported:

```bash
podman machine start
podman compose up -d db
EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &
cd ingest && go run ./cmd/ingest -stage=schema && cd ..
psql "$DATABASE_URL" -f ingest/internal/db/dev_seed.sql
```

Expected: schema applies with no errors; `dev_seed.sql` reports `INSERT 0 5`.

- [ ] **Step 2: Run the full pipeline**

```bash
cd ingest && go run ./cmd/ingest -stage=all && cd ..
cd cluster && uv run python cluster.py && cd ..
```

Expected: `ingest` logs embedding + graph progress with no fatal errors; `cluster.py` prints `run <id>: N clusters across 2 groups` (dev seed has `bg_rmpm_id` 100 and 200).

- [ ] **Step 3: Find the cluster id for the known duplicate pair**

`dev_seed.sql` rows 1 and 2 are identical text ("Factory waste spill") in group 100 — with the fake embed server they get identical vectors, so `cluster.py` should place them in the same cluster.

```bash
psql "$DATABASE_URL" -c "SELECT id, title, cluster_id FROM controversies WHERE bg_rmpm_id = 100 ORDER BY id;"
```

Expected: rows 1 and 2 share one `cluster_id`; row 3 ("Executive bonus scandal") has a different one. Note the shared `cluster_id` value for the next step (call it `<cid>`).

- [ ] **Step 4: Generate the `--group` graph and verify it structurally**

```bash
cd cluster && uv run python visualize_cluster.py --group 100
```

Expected: prints `graph_group_100.html`, no warnings (only 3 nodes, well under the 300 threshold).

```bash
python3 -c "
import re
html_out = open('cluster/graph_group_100.html').read()
assert '<script src=' not in html_out, 'external script reference found — vendoring broke'
m = re.search(r'const graph = (\{.*?\});\n', html_out, re.S)
import json
graph = json.loads(m.group(1))
assert len(graph['nodes']) == 3, graph['nodes']
assert all(n['in_focus'] for n in graph['nodes'])
print('ok', len(graph['nodes']), 'nodes', len(graph['edges']), 'edges')
"
```

Expected: `ok 3 nodes` and at least 1 edge (rows 1-2, identical text → weight 1.0 above `SIM_THRESHOLD`).

- [ ] **Step 5: Generate the `--cluster` graph and verify it structurally**

Using `<cid>` from Step 3:

```bash
cd cluster && uv run python visualize_cluster.py --cluster <cid>
```

Expected: prints `graph_cluster_<cid>.html`.

```bash
python3 -c "
import re, json
html_out = open('cluster/graph_cluster_<cid>.html').read()
assert '<script src=' not in html_out
m = re.search(r'const graph = (\{.*?\});\n', html_out, re.S)
graph = json.loads(m.group(1))
assert sum(1 for n in graph['nodes'] if n['in_focus']) == 2, graph['nodes']
print('ok', graph['nodes'])
"
```

(Substitute the real `<cid>` value into both commands.) Expected: `ok` and two `in_focus: true` nodes (controversies 1 and 2); a third `in_focus: false` node only appears if row 3 has an edge to the cluster strong enough to survive `SIM_THRESHOLD` — either outcome is fine here, this step is checking the shape logic ran, not the specific edge weights.

- [ ] **Step 6: Manual visual confirmation**

```bash
open cluster/graph_group_100.html      # macOS; use xdg-open on Linux
```

In the browser: confirm the 3 nodes render with force-simulation layout, scroll to zoom, drag the background to pan, drag a node to reposition it, hover a node to see the tooltip (title/id/cluster/body), and the legend shows the cluster colors. Then disconnect from the network and reload the file — it must still render identically (proves the D3 vendoring in Task 1 is actually working, not silently falling back to a CDN).

- [ ] **Step 7: Clean up local pipeline processes**

```bash
kill %1   # the fake_embed_server.py background job from Step 1
```

No commit for this task — it's validation only, no files changed.
