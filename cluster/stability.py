"""Pure mapping from Leiden communities to final cluster ids, honouring
clusters pinned by an analysis. No DB access, no I/O.

Design: docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md
"""


def assign_cluster_ids(vids, membership, edges, prior, pinned_clusters, next_id):
    """Map this group's Leiden communities onto final cluster ids.

    vids            list[int]  — controversy ids, index-aligned with membership
    membership      list[int]  — Leiden community index per vertex
    edges           list[(src_id, dst_id, weight)] — this group's edges
    prior           dict[int, int] — controversy_id -> previous run's cluster_id
    pinned_clusters set[int]   — previous cluster ids containing a pinned row,
                                 restricted to THIS group (see the design's
                                 "Group membership is assumed immutable")
    next_id         int        — next free global cluster id

    Returns (labels, next_id, candidates). labels is index-aligned with vids.
    candidates is dict[controversy_id, cluster_id]: for a not-pinned vertex
    whose community touches one or more pinned clusters, the pinned cluster
    it is most similar to — a suggestion for analyst review, never assigned
    automatically. A pinned cluster's membership changes only via an
    explicit pin; this pass never grows one.
    """
    index = {v: i for i, v in enumerate(vids)}
    labels = [None] * len(vids)

    # Rule 1 — a member of a pinned cluster keeps that cluster, whatever Leiden
    # decided. This is what stops a pinned cluster splitting or being relabelled.
    for i, v in enumerate(vids):
        p = prior.get(v)
        if p is not None and p in pinned_clusters:
            labels[i] = p

    # Which pinned clusters are present in each Leiden community.
    comm_pinned = {}
    for i, comm in enumerate(membership):
        if labels[i] is not None:
            comm_pinned.setdefault(comm, set()).add(labels[i])

    # For each not-yet-labelled vertex, accumulate (sum, count) of its edge
    # weights into each pinned cluster, so the candidate suggestion below can
    # compare means.
    into = {}
    for s, d, w in edges:
        si, di = index[s], index[d]
        fw = float(w)
        for a, b in ((si, di), (di, si)):
            if labels[a] is None and labels[b] is not None:
                acc = into.setdefault(a, {}).setdefault(labels[b], [0.0, 0])
                acc[0] += fw
                acc[1] += 1

    # Rule 2 (now a suggestion, not an assignment) and Rule 3. Every
    # not-yet-labelled vertex gets a fresh id, one per community — including
    # ones whose community touches a pinned cluster, so pinned clusters never
    # grow silently. Iterating vids in order keeps fresh-id assignment
    # reproducible across runs over identical data.
    candidates = {}
    comm_fresh = {}
    for i, comm in enumerate(membership):
        if labels[i] is not None:
            continue

        near = comm_pinned.get(comm)
        if near:
            scores = into.get(i, {})

            def rank(cluster_id, scores=scores):
                acc = scores.get(cluster_id)
                mean = acc[0] / acc[1] if acc else 0.0
                # Highest mean first; ties to the lowest cluster id.
                return (-mean, cluster_id)

            candidates[vids[i]] = min(near, key=rank)

        if comm not in comm_fresh:
            comm_fresh[comm] = next_id
            next_id += 1
        labels[i] = comm_fresh[comm]

    return labels, next_id, candidates
