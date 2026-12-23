"""Geometric assertions shared by the layout tests."""

from __future__ import annotations

from board.scene.graph_layout import GraphLayout


def node_box(node, layout):
    x, y = layout.nodes[node.id]
    return (x, y, x + node.width, y + node.height)


def _open_overlap(a, b, pad=0.0):
    return a[0] < b[2] - pad and b[0] < a[2] - pad and a[1] < b[3] - pad and b[1] < a[3] - pad


def segment_hits_box(p, q, box):
    """True when the segment p-q passes through the open interior of box."""
    x1, y1, x2, y2 = box
    t0, t1 = 0.0, 1.0
    for origin, delta, lo, hi in ((p[0], q[0] - p[0], x1, x2), (p[1], q[1] - p[1], y1, y2)):
        if delta == 0:
            if origin <= lo or origin >= hi:
                return False
        else:
            a, b = (lo - origin) / delta, (hi - origin) / delta
            t0, t1 = max(t0, min(a, b)), min(t1, max(a, b))
            if t0 >= t1:
                return False
    return t0 < t1


def problems(nodes, edges, layout: GraphLayout):
    found = []
    boxes = {n.id: node_box(n, layout) for n in nodes}
    ids = list(boxes)
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            if _open_overlap(boxes[a], boxes[b]):
                found.append(f"nodes {a} and {b} overlap")
    for edge in edges:
        pts = layout.routes[edge.id]
        for p, q in zip(pts, pts[1:]):
            for node_id, box in boxes.items():
                if segment_hits_box(p, q, box):
                    found.append(f"edge {edge.id} passes through {node_id}")
        if edge.label is not None:
            cx, cy = layout.labels[edge.id]
            rect = (cx - edge.label[0] / 2, cy - edge.label[1] / 2, cx + edge.label[0] / 2, cy + edge.label[1] / 2)
            for node_id, box in boxes.items():
                if _open_overlap(rect, box):
                    found.append(f"label of {edge.id} overlaps {node_id}")
        if len(pts) % 2:
            pass
    return found
