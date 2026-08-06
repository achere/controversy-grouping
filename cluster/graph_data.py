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
