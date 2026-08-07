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
  tooltip.style("display", "block").html("");
  tooltip.append("b").text(d.title);
  tooltip.append("br");
  tooltip.append("span").text(`id ${d.id} · cluster ${d.cluster_id ?? "none"}`);
  tooltip.append("br");
  tooltip.append("span").text(d.body ?? "");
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
    # Escape "</" so a literal "</script>" inside DB text (title/body) can't
    # close the <script> tag early and truncate/corrupt the page.
    data_json = json.dumps(graph).replace("</", "<\\/")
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
