"""`add_diagram`, the layered layout engine behind it, and the `layout` op built on it."""

import random

import pytest

from board.scene import PatchError, apply_patch
from board.scene.anchors import reanchor_stranded_arrows
from board.scene.geometry import measure_bounds
from board.scene.graph_layout import GraphEdge, GraphGroup, GraphNode, layout_graph

from graph_checks import problems, segment_hits_box


# -- the migration-plan shape: a diamond, a chain, and two loops back --------------------

MIGRATION = [
    ("s0", "fakes"),
    ("s0", "case"),
    ("fakes", "norm"),
    ("case", "norm"),
    ("norm", "corpus"),
    ("corpus", "green"),
    ("green", "inner"),
    ("inner", "corpus"),  # loop back
    ("inner", "outer"),
    ("outer", "skeleton"),
    ("skeleton", "outer"),  # loop back
    ("skeleton", "done"),
]


def _nodes(names, width=150.0, height=60.0, group=None):
    return [GraphNode(name, width, height, group) for name in names]


def _edges(pairs, label=None):
    return [GraphEdge(f"e{i}", a, b, label) for i, (a, b) in enumerate(pairs)]


def _names(pairs):
    seen = []
    for pair in pairs:
        for name in pair:
            if name not in seen:
                seen.append(name)
    return seen


@pytest.mark.parametrize("direction", ["LR", "TB"])
def test_a_chain_runs_in_one_direction_without_overlaps(direction):
    pairs = [("a", "b"), ("b", "c"), ("c", "d")]
    nodes, edges = _nodes(_names(pairs)), _edges(pairs, label=(60.0, 22.0))
    layout = layout_graph(nodes, edges, direction=direction)
    axis = 0 if direction == "LR" else 1
    positions = [layout.nodes[name][axis] for name in "abcd"]
    assert positions == sorted(positions) and len(set(positions)) == 4
    assert problems(nodes, edges, layout) == []


@pytest.mark.parametrize("direction", ["LR", "TB"])
def test_a_diamond_fans_out_and_joins(direction):
    pairs = [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")]
    nodes, edges = _nodes("abcd"), _edges(pairs, label=(50.0, 22.0))
    layout = layout_graph(nodes, edges, direction=direction)
    major, minor = (0, 1) if direction == "LR" else (1, 0)
    assert layout.nodes["b"][major] == layout.nodes["c"][major]
    assert layout.nodes["a"][major] < layout.nodes["b"][major] < layout.nodes["d"][major]
    assert layout.nodes["b"][minor] != layout.nodes["c"][minor]
    assert problems(nodes, edges, layout) == []


@pytest.mark.parametrize("direction", ["LR", "TB"])
def test_loops_are_routed_round_the_side_not_through_nodes(direction):
    nodes = _nodes(_names(MIGRATION))
    edges = _edges(MIGRATION, label=(48.0, 22.0))
    layout = layout_graph(nodes, edges, direction=direction)
    assert problems(nodes, edges, layout) == []

    by_id = {node.id: node for node in nodes}
    for index in (7, 10):  # inner -> corpus, skeleton -> outer
        route = layout.routes[f"e{index}"]
        source, target = by_id[MIGRATION[index][0]], by_id[MIGRATION[index][1]]
        assert len(route) >= 4 and len(route) % 2 == 0
        # Drawn in its real direction: it starts at the later node and ends at the earlier one.
        assert _touches(route[0], source, layout) and _touches(route[-1], target, layout)
        # An elbow: every segment is axis-aligned.
        assert all(p[0] == q[0] or p[1] == q[1] for p, q in zip(route, route[1:]))


def _touches(point, node, layout, reach=8.0):
    x, y = layout.nodes[node.id]
    return (
        x - reach <= point[0] <= x + node.width + reach
        and y - reach <= point[1] <= y + node.height + reach
    )


def test_disconnected_components_sit_next_to_each_other():
    nodes = _nodes(["a", "b", "c", "d", "x"])
    edges = _edges([("a", "b"), ("c", "d")])
    layout = layout_graph(nodes, edges)
    assert problems(nodes, edges, layout) == []
    ys = {name: layout.nodes[name][1] for name in "abcdx"}
    assert ys["a"] == ys["b"]
    assert len({ys["a"], ys["c"], ys["x"]}) == 3


def test_gap_grows_with_the_widest_label():
    nodes = _nodes("ab")
    narrow = layout_graph(nodes, _edges([("a", "b")], label=(30.0, 22.0)))
    wide = layout_graph(nodes, _edges([("a", "b")], label=(260.0, 22.0)))
    gap = lambda layout: layout.nodes["b"][0] - layout.nodes["a"][0] - 150.0
    assert gap(wide) >= 260.0
    assert gap(wide) > gap(narrow)
    assert problems(nodes, _edges([("a", "b")], label=(260.0, 22.0)), wide) == []


def test_a_long_edge_with_a_label_goes_round_the_nodes_in_between():
    pairs = [("a", "b"), ("b", "c"), ("c", "d"), ("a", "d")]
    for label in [(70.0, 22.0), (300.0, 22.0)]:
        nodes, edges = _nodes("abcd"), _edges(pairs, label=label)
        for direction in ("LR", "TB"):
            layout = layout_graph(nodes, edges, direction=direction)
            assert problems(nodes, edges, layout) == []


def test_a_self_loop_stays_clear_of_its_neighbours():
    pairs = [("a", "a"), ("a", "b"), ("b", "b"), ("b", "c")]
    nodes, edges = _nodes("abc"), _edges(pairs, label=(120.0, 22.0))
    for direction in ("LR", "TB"):
        layout = layout_graph(nodes, edges, direction=direction)
        assert problems(nodes, edges, layout) == []


def test_groups_stay_contiguous_and_their_regions_hold_only_their_members():
    nodes = [
        GraphNode("web", 150, 60),
        GraphNode("api", 150, 60),
        GraphNode("auth", 150, 60),
        GraphNode("db", 150, 60, "store"),
        GraphNode("cache", 150, 60, "store"),
        GraphNode("queue", 150, 60, "bus"),
        GraphNode("worker", 150, 60, "bus"),
    ]
    pairs = [("web", "api"), ("api", "auth"), ("api", "db"), ("api", "cache"),
             ("api", "queue"), ("queue", "worker"), ("worker", "db"), ("auth", "db")]
    edges = _edges(pairs, label=(50.0, 22.0))
    groups = [GraphGroup("store", 90.0), GraphGroup("bus", 90.0)]
    for direction in ("LR", "TB"):
        layout = layout_graph(nodes, edges, groups, direction=direction)
        assert problems(nodes, edges, layout) == []
        assert layout.warnings == []
        for group in groups:
            x1, y1, x2, y2 = layout.groups[group.id]
            for node in nodes:
                x, y = layout.nodes[node.id]
                inside = x >= x1 and y >= y1 and x + node.width <= x2 and y + node.height <= y2
                touches = x < x2 and x + node.width > x1 and y < y2 and y + node.height > y1
                assert inside == (node.group == group.id)
                assert touches == (node.group == group.id)
        boxes = list(layout.groups.values())
        a, b = boxes
        assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


def test_group_regions_that_share_layers_do_not_overlap_each_other():
    nodes = [
        GraphNode("web", 150, 60),
        GraphNode("api", 150, 60),
        GraphNode("route", 150, 60),
        GraphNode("db", 150, 60, "storage"),
        GraphNode("cache", 150, 60, "storage"),
        GraphNode("queue", 150, 60, "async"),
        GraphNode("worker", 150, 60, "async"),
    ]
    pairs = [("web", "api"), ("api", "route"), ("route", "cache"), ("route", "db"), ("cache", "db"),
             ("api", "queue"), ("queue", "worker"), ("worker", "db")]
    edges = _edges(pairs, label=(50.0, 22.0))
    groups = [GraphGroup("storage", 90.0), GraphGroup("async", 90.0)]
    for direction in ("LR", "TB"):
        layout = layout_graph(nodes, edges, groups, direction=direction)
        assert problems(nodes, edges, layout) == []
        a, b = layout.groups["storage"], layout.groups["async"]
        assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], direction


def test_the_layout_is_deterministic():
    nodes = _nodes(_names(MIGRATION))
    edges = _edges(MIGRATION, label=(48.0, 22.0))
    first = layout_graph(nodes, edges, direction="TB")
    second = layout_graph(list(nodes), list(edges), direction="TB")
    assert first == second


@pytest.mark.parametrize("direction", ["LR", "TB"])
def test_random_graphs_never_overlap_or_cross_a_node(direction):
    for seed in range(120):
        rng = random.Random(seed)
        count = rng.randint(1, 12)
        nodes = [
            GraphNode(f"n{i}", rng.choice([100, 140, 200]), rng.choice([50, 70, 110]))
            for i in range(count)
        ]
        pairs = []
        for _ in range(rng.randint(0, int(count * 1.8))):
            a, b = rng.randrange(count), rng.randrange(count)
            pairs.append((f"n{a}", f"n{b}"))
        edges = [
            GraphEdge(f"e{i}", a, b, (rng.choice([40.0, 120.0, 220.0]), 22.0) if rng.random() < 0.5 else None)
            for i, (a, b) in enumerate(pairs)
        ]
        layout = layout_graph(nodes, edges, direction=direction)
        assert problems(nodes, edges, layout) == [], f"seed {seed}"


def test_bad_input_is_refused():
    with pytest.raises(ValueError):
        layout_graph(_nodes("aa"), [])
    with pytest.raises(ValueError):
        layout_graph(_nodes("a"), _edges([("a", "z")]))
    with pytest.raises(ValueError):
        layout_graph([GraphNode("a", 10, 10, "ghost")], [])


# -- the patch operation -------------------------------------------------------------------


def _active(elements):
    return {e["id"]: e for e in elements if not e.get("isDeleted")}


def _box(element):
    return measure_bounds(element)


def _absolute(arrow):
    return [(arrow["x"] + px, arrow["y"] + py) for px, py in arrow["points"]]


def _assert_clean(elements, node_ids, frame_id=None):
    """No node overlap, no arrow through a node, no label on a node, all inside the frame."""
    active = _active(elements)
    boxes = {node_id: _box(active[node_id]) for node_id in node_ids}
    ids = list(boxes)
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            ba, bb = boxes[a], boxes[b]
            assert not (ba[0] < bb[2] and bb[0] < ba[2] and ba[1] < bb[3] and bb[1] < ba[3]), (a, b)
    for element in active.values():
        if element["type"] != "arrow" or (frame_id and element.get("frameId") != frame_id):
            continue
        pts = _absolute(element)
        for p, q in zip(pts, pts[1:]):
            for node_id, box in boxes.items():
                assert not segment_hits_box(p, q, box), (element["id"], node_id)
        for bound in element["boundElements"]:
            if bound["type"] == "text":
                label = _box(active[bound["id"]])
                for node_id, box in boxes.items():
                    assert not (
                        label[0] < box[2] and box[0] < label[2] and label[1] < box[3] and box[1] < label[3]
                    ), (element["id"], "label on", node_id)
    if frame_id:
        frame = _box(active[frame_id])
        for element in active.values():
            if element.get("frameId") == frame_id:
                x1, y1, x2, y2 = _box(element)
                assert frame[0] <= x1 and frame[1] <= y1 and x2 <= frame[2] and y2 <= frame[3], element["id"]


def _migration_op(**extra):
    return {
        "op": "add_diagram",
        "title": "Migration plan",
        "nodes": [{"id": name, "text": name.capitalize()} for name in _names(MIGRATION)],
        "edges": [
            {"from": a, "to": b, **({"label": "retry"} if (a, b) == ("inner", "corpus") else {})}
            for a, b in MIGRATION
        ],
        **extra,
    }


@pytest.mark.parametrize("direction", ["LR", "TB"])
def test_add_diagram_builds_frame_nodes_and_bound_elbow_arrows(direction):
    elements, summary = apply_patch([], [_migration_op(direction=direction)])
    active = _active(elements)
    frames = [e for e in active.values() if e["type"] == "frame"]
    assert len(frames) == 1 and frames[0]["name"] == "Migration plan"
    assert "+ diagram" in summary[0]

    names = _names(MIGRATION)
    for name in names:
        assert active[name]["frameId"] == frames[0]["id"]
    arrows = [e for e in active.values() if e["type"] == "arrow"]
    assert len(arrows) == len(MIGRATION)
    for arrow in arrows:
        assert arrow["startBinding"]["elementId"] in names
        assert arrow["endBinding"]["elementId"] in names
        assert arrow["frameId"] == frames[0]["id"]
        assert arrow["roundness"] is None
    loop = next(a for a in arrows if (a["startBinding"]["elementId"], a["endBinding"]["elementId"]) == ("inner", "corpus"))
    assert len(loop["points"]) >= 4
    assert any(b["type"] == "text" for b in loop["boundElements"])
    _assert_clean(elements, names, frames[0]["id"])


def test_add_diagram_is_deterministic():
    def stable(elements):
        keep = ("id", "type", "x", "y", "width", "height", "points", "frameId", "text")
        return [{k: e.get(k) for k in keep} for e in elements]

    first, _ = apply_patch([], [_migration_op()])
    second, _ = apply_patch([], [_migration_op()])
    assert stable(first) == stable(second)


def test_the_save_time_reanchor_pass_keeps_the_elbows():
    elements, _ = apply_patch([], [_migration_op(), _migration_op(title="Second", place="below:f1", id="f2")])
    before = {e["id"]: e["points"] for e in elements if e["type"] == "arrow"}
    after = {e["id"]: (e["x"], e["y"], e["points"]) for e in reanchor_stranded_arrows(elements) if e["type"] == "arrow"}
    original = {e["id"]: (e["x"], e["y"], e["points"]) for e in elements if e["type"] == "arrow"}
    assert any(len(points) > 2 for points in before.values())
    assert after == original


def test_shapes_groups_and_markdown_nodes_are_laid_out_without_overlap():
    elements, summary = apply_patch(
        [],
        [
            {
                "op": "add_diagram",
                "title": "Stack",
                "direction": "TB",
                "groups": [{"id": "g1", "title": "Storage", "color": "purple"}],
                "nodes": [
                    {"id": "web", "text": "Web", "shape": "ellipse", "color": "green"},
                    {"id": "api", "text": "API Gateway", "shape": "rectangle"},
                    {"id": "route", "text": "Cached?", "shape": "diamond"},
                    {"id": "db", "text": "Postgres", "group": "g1"},
                    {"id": "cache", "text": "Redis", "group": "g1", "shape": "sticky"},
                    {"id": "spec", "shape": "markdown", "title": "Schema", "markdown": "| a | b |\n|---|---|\n| 1 | 2 |"},
                ],
                "edges": [
                    {"from": "web", "to": "api", "label": "HTTPS"},
                    {"from": "api", "to": "route"},
                    {"from": "route", "to": "cache", "label": "yes", "style": "dashed"},
                    {"from": "route", "to": "db", "label": "no"},
                    {"from": "cache", "to": "db", "style": "dotted"},
                    {"from": "spec", "to": "db"},
                ],
            }
        ],
    )
    active = _active(elements)
    _assert_clean(elements, ["web", "api", "route", "db", "cache", "spec"], "f1")
    region = next(e for e in active.values() if (e.get("customData") or {}).get("role") == "group")
    title = next(e for e in active.values() if (e.get("customData") or {}).get("role") == "group_title")
    assert title["text"] == "Storage"
    box = _box(region)
    for member in ("db", "cache"):
        x1, y1, x2, y2 = _box(active[member])
        assert box[0] <= x1 and box[1] <= y1 and x2 <= box[2] and y2 <= box[3]
    for other in ("web", "api", "route", "spec"):
        x1, y1, x2, y2 = _box(active[other])
        assert x2 <= box[0] or box[2] <= x1 or y2 <= box[1] or box[3] <= y1
    # Regions sit behind the nodes they hold.
    order = [e["id"] for e in elements]
    assert order.index(region["id"]) < order.index("db")
    assert [w for w in summary if w.startswith("!")] == []
    assert active["cache"]["customData"]["role"] == "sticky"
    assert active["db"]["customData"]["group"] == region["id"]


def test_diagrams_never_land_on_existing_frames():
    elements, _ = apply_patch(
        [],
        [
            {"op": "add_frame", "id": "old", "title": "Old", "x": 80, "y": 80, "width": 900, "height": 500},
            _migration_op(id="m"),
            {"op": "add_diagram", "title": "Right", "place": "right_of:old", "nodes": [{"id": "r1", "text": "R"}]},
            {"op": "add_diagram", "title": "Below", "place": "below:old", "nodes": [{"id": "b1", "text": "B"}]},
        ],
    )
    frames = [_box(e) for e in elements if e["type"] == "frame"]
    for i, a in enumerate(frames):
        for b in frames[i + 1 :]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], (a, b)


def test_a_diagram_takes_an_absolute_corner():
    """`place: "x,y"` is the frame's top-left — the same spot the `x` and `y` fields name."""
    elements, _ = apply_patch(
        [],
        [
            {
                "op": "add_diagram",
                "title": "Checkout",
                "place": "352,1071",
                "nodes": [{"id": "api", "text": "API"}],
            }
        ],
    )
    frame = next(e for e in elements if e["type"] == "frame")
    assert (frame["x"], frame["y"]) == (352.0, 1071.0)
    # The corner says where; the engine still decides how big.
    assert frame["width"] > 0 and frame["height"] > 0
    assert _box(frame)[0] <= 352.0 and _box(frame)[1] <= 1071.0


def test_growing_a_frame_pushes_its_neighbours_and_redraws_their_arrows():
    base, _ = apply_patch(
        [],
        [
            {"op": "add_diagram", "id": "left", "title": "Left", "nodes": [{"id": "a", "text": "A"}]},
            {"op": "add_diagram", "id": "right", "title": "Right", "nodes": [{"id": "z", "text": "Z"}]},
            {"op": "add_node", "id": "loose", "text": "Loose", "x": 200, "y": 700},
            {"op": "connect", "from": "a", "to": "z", "id": "cross"},
        ],
    )
    before = _active(base)
    right_before = _box(before["right"])
    elements, summary = apply_patch(
        base,
        [
            {
                "op": "add_diagram",
                "frame": "left",
                "nodes": [{"id": f"n{i}", "text": f"Step {i}"} for i in range(5)],
                "edges": [{"from": f"n{i}", "to": f"n{i + 1}"} for i in range(4)],
            }
        ],
    )
    active = _active(elements)
    left, right = _box(active["left"]), _box(active["right"])
    assert left[2] <= right[0] or left[3] <= right[1]
    assert right != right_before
    assert any("pushed aside" in line for line in summary)
    # The node inside the pushed frame moved with it, and the cross-frame arrow follows.
    assert _box(active["z"])[0] >= right[0]
    cross = active["cross"]
    end = _absolute(cross)[-1]
    z = _box(active["z"])
    assert z[0] - 12 <= end[0] <= z[2] + 12 and z[1] - 12 <= end[1] <= z[3] + 12
    # New nodes sit below what the frame already held and inside it.
    assert _box(active["n0"])[1] > _box(active["a"])[3]
    _assert_clean(elements, ["a"] + [f"n{i}" for i in range(5)], "left")


def test_layout_uses_the_same_engine_for_loops_labels_and_siblings():
    elements, _ = apply_patch(
        [],
        [
            {"op": "add_frame", "id": "f1", "title": "Loop", "x": 80, "y": 80},
            {"op": "add_frame", "id": "f2", "title": "Neighbour", "x": 800, "y": 80, "width": 300, "height": 300},
            *[
                {"op": "add_node", "id": n, "text": n.upper(), "frame": "f1", "x": 100, "y": 100 + 10 * i}
                for i, n in enumerate("abcde")
            ],
            {"op": "connect", "from": "a", "to": "b", "label": "first"},
            {"op": "connect", "from": "b", "to": "c"},
            {"op": "connect", "from": "c", "to": "a", "label": "retry"},
            {"op": "connect", "from": "c", "to": "d"},
            {"op": "connect", "from": "a", "to": "e", "label": "skip ahead"},
            {"op": "connect", "from": "d", "to": "e"},
            {"op": "layout", "frame": "f1", "direction": "LR"},
        ],
    )
    active = _active(elements)
    assert active["a"]["x"] < active["b"]["x"] < active["c"]["x"] < active["d"]["x"]
    _assert_clean(elements, list("abcde"), "f1")
    f1, f2 = _box(active["f1"]), _box(active["f2"])
    assert f1[2] <= f2[0] or f2[2] <= f1[0] or f1[3] <= f2[1] or f2[3] <= f1[1]


def test_layout_keeps_group_regions_around_their_members():
    elements, _ = apply_patch(
        [],
        [
            {
                "op": "add_diagram",
                "title": "G",
                "groups": [{"id": "g", "title": "Pair"}],
                "nodes": [
                    {"id": "a", "text": "A"},
                    {"id": "b", "text": "B", "group": "g"},
                    {"id": "c", "text": "C", "group": "g"},
                ],
                "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}],
            },
            {"op": "layout", "frame": "f1", "direction": "TB"},
        ],
    )
    active = _active(elements)
    region = _box(active["g"])
    for member in "bc":
        x1, y1, x2, y2 = _box(active[member])
        assert region[0] <= x1 and region[1] <= y1 and x2 <= region[2] and y2 <= region[3]
    x1, y1, x2, y2 = _box(active["a"])
    assert x2 <= region[0] or region[2] <= x1 or y2 <= region[1] or region[3] <= y1
    assert active["a"]["y"] < active["b"]["y"] < active["c"]["y"]


def test_long_node_text_and_long_markdown_draw_a_warning():
    long_text = " ".join(["word"] * 20)
    _, summary = apply_patch(
        [],
        [
            {
                "op": "add_diagram",
                "title": "Wordy",
                "nodes": [
                    {"id": "a", "text": long_text},
                    {"id": "b", "text": "short"},
                    {"id": "m", "shape": "markdown", "markdown": "\n".join(f"- line {i}" for i in range(30))},
                ],
                "edges": [{"from": "a", "to": "b"}],
            }
        ],
    )
    warnings = [line for line in summary if line.startswith("!")]
    assert len(warnings) == 2
    assert "node [a]" in warnings[0] and "20 words" in warnings[0]
    assert "markdown node [m]" in warnings[1] and "separate card" in warnings[1]


@pytest.mark.parametrize(
    "op, fragment",
    [
        ({"op": "add_diagram", "nodes": [{"id": "a", "text": "A"}]}, "title"),
        ({"op": "add_diagram", "title": "T"}, "nodes"),
        ({"op": "add_diagram", "title": "T", "frame": "nope", "nodes": [{"id": "a"}]}, "not found"),
        ({"op": "add_diagram", "title": "T", "direction": "UP", "nodes": [{"id": "a"}]}, "direction"),
        ({"op": "add_diagram", "title": "T", "nodes": [{"id": "a"}, {"id": "a"}]}, "twice"),
        ({"op": "add_diagram", "title": "T", "nodes": [{"text": "x"}]}, "'id'"),
        ({"op": "add_diagram", "title": "T", "nodes": [{"id": "a"}], "edges": [{"from": "a", "to": "b"}]}, "not a node"),
        ({"op": "add_diagram", "title": "T", "nodes": [{"id": "a", "group": "g"}]}, "group"),
        ({"op": "add_diagram", "title": "T", "groups": [{"id": "g"}], "nodes": [{"id": "a"}]}, "no member nodes"),
        ({"op": "add_diagram", "title": "T", "place": "left_of:f1", "nodes": [{"id": "a"}]}, "place"),
        ({"op": "add_diagram", "title": "T", "place": "next to the other one", "nodes": [{"id": "a"}]}, '"x,y"'),
        ({"op": "add_diagram", "title": "T", "place": "9" * 400 + ",0", "nodes": [{"id": "a"}]}, "must be finite"),
        ({"op": "add_diagram", "title": "T", "x": float("inf"), "y": 0, "nodes": [{"id": "a"}]}, "must be finite"),
    ],
)
def test_add_diagram_explains_a_bad_request(op, fragment):
    with pytest.raises(PatchError) as failure:
        apply_patch([{"id": "f1", "type": "frame", "x": 0, "y": 0, "width": 10, "height": 10}], [op])
    assert fragment in str(failure.value)


def test_node_ids_are_aliases_for_later_operations():
    elements, _ = apply_patch(
        [],
        [
            {"op": "add_diagram", "title": "D", "nodes": [{"id": "a", "text": "A"}, {"id": "b", "text": "B"}], "edges": [{"from": "a", "to": "b", "id": "ab"}]},
            {"op": "add_node", "id": "c", "text": "C", "place": "right_of:b", "frame": "f1"},
            {"op": "connect", "from": "b", "to": "c"},
            {"op": "update", "id": "a", "text": "Alpha"},
        ],
    )
    active = _active(elements)
    assert {"a", "b", "c", "ab"} <= active.keys()
    assert active["ab"]["startBinding"]["elementId"] == "a"


def test_the_map_names_a_group_region_by_its_title():
    from board import digest

    region = {"type": "rectangle", "customData": {"role": "group", "title": "Storage"}}
    assert digest._shape_kind(region) == "group"
    assert digest._label_of(region, {}) == "Storage"


def test_below_moves_past_a_clash_downwards_not_sideways():
    elements, _ = apply_patch(
        [],
        [
            {"op": "add_frame", "id": "base", "title": "Base", "x": 0, "y": 0, "width": 300, "height": 200},
            {"op": "add_frame", "id": "block", "title": "Block", "x": 0, "y": 296, "width": 300, "height": 200},
            {"op": "add_diagram", "id": "d", "title": "D", "place": "below:base", "nodes": [{"id": "n", "text": "N"}]},
        ],
    )
    active = _active(elements)
    d, block = _box(active["d"]), _box(active["block"])
    assert d[1] >= block[3]
    assert d[0] == 0


def test_a_grouped_diagram_validates_clean():
    """Group regions sit behind their members by design; the validator must not call that an overlap."""
    from board.scene.validate import validate_scene

    elements, _ = apply_patch(
        [],
        [
            {
                "op": "add_diagram",
                "title": "Plan",
                "direction": "LR",
                "groups": [{"id": "g1", "title": "Prep"}, {"id": "g2", "title": "Loop"}],
                "nodes": [
                    {"id": "s0", "text": "Run old UMG locally", "group": "g1"},
                    {"id": "fakes", "text": "Build fake peers", "group": "g1"},
                    {"id": "case", "text": "Define case format", "group": "g1"},
                    {"id": "corpus", "text": "Capture corpus", "group": "g2"},
                    {"id": "green", "text": "One flow green", "group": "g2"},
                    {"id": "inner", "text": "Port next flow", "group": "g2"},
                    {"id": "done", "text": "Done"},
                ],
                "edges": [
                    {"from": "s0", "to": "fakes", "label": "peers"},
                    {"from": "s0", "to": "case", "label": "round trip"},
                    {"from": "fakes", "to": "corpus"},
                    {"from": "case", "to": "corpus", "label": "format"},
                    {"from": "corpus", "to": "green", "label": "cases"},
                    {"from": "green", "to": "inner"},
                    {"from": "inner", "to": "corpus", "label": "next flow"},
                    {"from": "inner", "to": "done", "label": "exhausted"},
                ],
            }
        ],
    )
    findings = validate_scene(elements, "")
    assert not [f for f in findings if f.severity == "FAIL"], findings
    assert not [f for f in findings if f.code in ("label_on_node", "arrow_through_node")], findings
