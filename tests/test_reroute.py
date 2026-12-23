"""An edit must not undo the routes people drew: arrows follow only when bounds change."""

import copy

import pytest

from board.scene import apply_patch
from board.scene.anchors import reanchor_stranded_arrows
from board.scene.geometry import measure_bounds
from board.scene.reroute import arrow_points, label_anchor
from board.scene.validate import validate_scene

GATE_CODES = {"arrow_through_node", "label_on_node"}


def _by_id(elements):
    return {element["id"]: element for element in elements}


def _arrows(elements):
    return [e for e in elements if e["type"] == "arrow" and not e.get("isDeleted")]


def _gate_findings(elements):
    return sorted(
        (f.code, f.ids) for f in validate_scene(elements) if f.code in GATE_CODES
    )


def _diagram(extra_edges=()):
    edges = [
        {"from": "a", "to": "b", "label": "go"},
        {"from": "b", "to": "c"},
        {"from": "c", "to": "b", "label": "back"},
        {"from": "b", "to": "b", "label": "again"},
        {"from": "a", "to": "c"},
        *extra_edges,
    ]
    elements, _ = apply_patch(
        [],
        [
            {
                "op": "add_diagram",
                "title": "Flow",
                "id": "flow",
                "nodes": [
                    {"id": "a", "text": "A"},
                    {"id": "b", "text": "B"},
                    {"id": "c", "text": "C"},
                ],
                "edges": edges,
            }
        ],
    )
    return elements


def _is_orthogonal(arrow):
    points = arrow_points(arrow)
    return all(
        abs(p[0] - q[0]) < 0.11 or abs(p[1] - q[1]) < 0.11
        for p, q in zip(points, points[1:])
    )


def _snapshot(elements):
    return {e["id"]: copy.deepcopy(e) for e in elements}


def _markdown_cards():
    elements, _ = apply_patch(
        [],
        [
            {"op": "add_markdown", "id": "m1", "title": "One", "markdown": "first", "x": 0, "y": 0},
            {"op": "add_markdown", "id": "m2", "title": "Two", "markdown": "second", "x": 600, "y": 0},
            {"op": "add_markdown", "id": "m3", "title": "Three", "markdown": "third", "x": 300, "y": 40},
            {"op": "connect", "id": "r", "from": "m1", "to": "m2"},
        ],
    )
    return elements


def _hand_route(elements, arrow_id="r"):
    """Route *arrow_id* the way a person would: up and over the card in between."""
    arrow = _by_id(elements)[arrow_id]
    x1, y1 = arrow_points(arrow)[0]
    x2, y2 = arrow_points(arrow)[-1]
    lift = y1 - 120
    points = [(x1, y1), (x1 + 40, y1), (x1 + 40, lift), (x2 - 40, lift), (x2 - 40, y2), (x2, y2)]
    x0, y0 = points[0]
    arrow["x"], arrow["y"] = x0, y0
    arrow["points"] = [[x - x0, y - y0] for x, y in points]
    return arrow


# -- updates that leave the bounds alone touch no arrow ----------------------------------


@pytest.mark.parametrize(
    "change",
    [{"color": "green"}, {"title": "Renamed"}, {"markdown": "a short rewrite"}],
)
def test_an_update_that_keeps_the_bounds_touches_no_arrow(change):
    elements = _markdown_cards()
    _hand_route(elements)
    before = _snapshot(elements)
    after, summary = apply_patch(elements, [{"op": "update", "id": "m1", **change}])
    for arrow in _arrows(after):
        assert arrow == before[arrow["id"]]
    assert summary == ["~ updated [m1]"]


def test_the_issue_reproduction_keeps_a_hand_routed_arrow():
    elements = _markdown_cards()
    route = copy.deepcopy(_hand_route(elements))
    after, _ = apply_patch(
        elements, [{"op": "update", "id": "m2", "markdown": "# New text\n\nwith more words"}]
    )
    kept = _by_id(after)["r"]
    assert len(kept["points"]) == 6
    assert kept == route


def test_a_colour_update_on_a_diagram_node_keeps_every_elbow():
    elements = _diagram()
    before = _snapshot(elements)
    assert any(len(a["points"]) > 2 for a in _arrows(elements))
    after, _ = apply_patch(elements, [{"op": "update", "id": "b", "color": "green"}])
    for arrow in _arrows(after):
        assert arrow == before[arrow["id"]]


# -- a resize keeps the route ------------------------------------------------------------


@pytest.mark.parametrize("text", ["Beta gateway", "Two\nlines\nhere"])
def test_a_text_update_that_resizes_a_node_keeps_the_elbows_orthogonal(text):
    elements = _diagram()
    before = _by_id(elements)
    after, summary = apply_patch(
        elements,
        [{"op": "update", "id": "b", "text": text}],
    )
    by_id = _by_id(after)
    assert measure_bounds(by_id["b"]) != measure_bounds(before["b"])
    box = measure_bounds(by_id["b"])
    for arrow in _arrows(after):
        ends = (arrow["startBinding"]["elementId"], arrow["endBinding"]["elementId"])
        assert len(arrow["points"]) == len(before[arrow["id"]]["points"])
        assert _is_orthogonal(arrow), arrow["id"]
        if "b" not in ends:
            assert arrow == before[arrow["id"]]
            continue
        points = arrow_points(arrow)
        if ends[0] == "b":
            assert _on_edge(points[0], box)
        if ends[1] == "b":
            assert _on_edge(points[-1], box)
    assert summary[-1].startswith("~ arrows followed:")


def _on_edge(point, box, gap=6.0):
    x, y = point
    x1, y1, x2, y2 = box
    tol = 0.11
    on_vertical = abs(x - (x2 + gap)) < tol or abs(x - (x1 - gap)) < tol
    on_horizontal = abs(y - (y2 + gap)) < tol or abs(y - (y1 - gap)) < tol
    inside_x, inside_y = x1 - tol <= x <= x2 + tol, y1 - tol <= y <= y2 + tol
    return (on_vertical and inside_y) or (on_horizontal and inside_x)


def test_a_self_loop_survives_a_text_update_and_a_move():
    elements = _diagram()
    loop = next(
        a
        for a in _arrows(elements)
        if a["startBinding"]["elementId"] == a["endBinding"]["elementId"] == "b"
    )
    assert len(loop["points"]) > 2

    resized, _ = apply_patch(
        elements, [{"op": "update", "id": "b", "text": "Beta gateway"}]
    )
    after_resize = _by_id(resized)[loop["id"]]
    box = measure_bounds(_by_id(resized)["b"])
    points = arrow_points(after_resize)
    assert len(points) == len(loop["points"])
    assert _is_orthogonal(after_resize)
    assert _on_edge(points[0], box) and _on_edge(points[-1], box)
    assert points[0] != points[-1]

    moved, _ = apply_patch(resized, [{"op": "update", "id": "b", "x": 700, "y": 20}])
    after_move = _by_id(moved)[loop["id"]]
    delta = (
        measure_bounds(_by_id(moved)["b"])[0] - box[0],
        measure_bounds(_by_id(moved)["b"])[1] - box[1],
    )
    assert arrow_points(after_move) == [
        (round(x + delta[0], 1), round(y + delta[1], 1)) for x, y in points
    ]


# -- ends that move together translate the route ----------------------------------------


def test_moving_both_ends_in_one_patch_translates_the_arrow_and_its_label():
    elements = _diagram()
    by_id = _by_id(elements)
    dx, dy = 50.0, 30.0
    ops = [
        {"op": "update", "id": node, "x": by_id[node]["x"] + dx, "y": by_id[node]["y"] + dy}
        for node in ("a", "b", "c")
    ]
    after, summary = apply_patch(elements, ops)
    moved = _by_id(after)
    for arrow in _arrows(elements):
        kept = moved[arrow["id"]]
        assert kept["points"] == arrow["points"], arrow["id"]
        assert (kept["x"], kept["y"]) == (round(arrow["x"] + dx, 1), round(arrow["y"] + dy, 1))
    for label_id in ("e1_label", "e3_label", "e4_label"):
        old, new = by_id[label_id], moved[label_id]
        assert (new["x"], new["y"]) == (round(old["x"] + dx, 1), round(old["y"] + dy, 1))
    assert _gate_findings(after) == _gate_findings(elements)
    assert summary[-1].startswith("~ arrows followed:")


def test_a_frame_drag_translates_routed_arrows_exactly():
    elements = _diagram()
    previous = _snapshot(elements)
    dragged = copy.deepcopy(elements)
    dx, dy = 130.0, -75.0
    for element in dragged:
        if element["type"] in ("frame", "rectangle", "ellipse", "diamond") or (
            element["type"] == "text" and element.get("containerId") in ("a", "b", "c")
        ):
            element["x"] += dx
            element["y"] += dy
    fixed = _by_id(reanchor_stranded_arrows(dragged, list(previous.values())))
    for arrow in _arrows(elements):
        expected = [(round(x + dx, 1), round(y + dy, 1)) for x, y in arrow_points(arrow)]
        assert arrow_points(fixed[arrow["id"]]) == [
            pytest.approx(point, abs=0.11) for point in expected
        ], arrow["id"]
        assert fixed[arrow["id"]]["points"] == arrow["points"]
    for label_id in ("e1_label", "e3_label", "e4_label"):
        old = previous[label_id]
        assert (fixed[label_id]["x"], fixed[label_id]["y"]) == (
            round(old["x"] + dx, 1),
            round(old["y"] + dy, 1),
        )


def test_a_frame_drag_keeps_a_self_loop_through_the_save_pass():
    elements = _diagram()
    dragged = copy.deepcopy(elements)
    for element in dragged:
        if element["type"] != "arrow" and not (
            element["type"] == "text" and (element.get("containerId") or "").startswith("e")
        ):
            element["x"] += 200
    fixed = _by_id(reanchor_stranded_arrows(dragged, elements))
    loop = next(
        a
        for a in _arrows(elements)
        if a["startBinding"]["elementId"] == a["endBinding"]["elementId"]
    )
    assert fixed[loop["id"]]["points"] == loop["points"]
    assert fixed[loop["id"]]["x"] == round(loop["x"] + 200, 1)


def test_moving_one_end_of_a_routed_arrow_keeps_it_orthogonal_and_the_rest_in_place():
    elements = _diagram()
    arrow = _by_id(elements)["e1"]
    after, _ = apply_patch(elements, [{"op": "update", "id": "b", "y": _by_id(elements)["b"]["y"] + 24}])
    moved = _by_id(after)["e1"]
    assert len(moved["points"]) == len(arrow["points"])
    assert _is_orthogonal(moved)
    assert arrow_points(moved)[0] == arrow_points(arrow)[0]
    assert _on_edge(arrow_points(moved)[-1], measure_bounds(_by_id(after)["b"]))


def test_a_move_that_would_reverse_a_segment_falls_back_to_a_straight_arrow():
    elements = _diagram()
    # Drag b far past c: the last segments of the elbow would run back through b.
    after, _ = apply_patch(
        elements, [{"op": "update", "id": "b", "x": _by_id(elements)["c"]["x"] + 400}]
    )
    arrow = _by_id(after)["e2"]  # b -> c
    assert len(arrow["points"]) == 2
    box = measure_bounds(_by_id(after)["c"])
    assert _on_edge(arrow_points(arrow)[-1], box)


def test_two_point_arrows_still_follow_to_the_new_edge_anchor():
    elements, _ = apply_patch(
        [],
        [
            {"op": "add_node", "id": "p", "text": "P", "x": 0, "y": 0},
            {"op": "add_node", "id": "q", "text": "Q", "x": 400, "y": 0},
            {"op": "connect", "id": "pq", "from": "p", "to": "q"},
        ],
    )
    after, _ = apply_patch(elements, [{"op": "update", "id": "q", "x": 400, "y": 300}])
    arrow = _by_id(after)["pq"]
    assert len(arrow["points"]) == 2
    assert _on_edge(arrow_points(arrow)[-1], measure_bounds(_by_id(after)["q"]))


def test_validation_gains_no_arrow_findings_after_edits():
    elements = _diagram()
    baseline = _gate_findings(elements)
    after, _ = apply_patch(
        elements,
        [
            {"op": "update", "id": "b", "color": "green"},
            {"op": "update", "id": "b", "text": "Two\nlines\nhere"},
            {"op": "update", "id": "a", "text": "Start"},
        ],
    )
    assert _gate_findings(after) == baseline


def test_an_update_to_an_arrows_own_label_keeps_its_route():
    elements = _diagram()
    arrow = _by_id(elements)["e1"]
    after, _ = apply_patch(elements, [{"op": "update", "id": "e1", "text": "renamed"}])
    kept = _by_id(after)["e1"]
    assert kept["points"] == arrow["points"] and kept["x"] == arrow["x"]
    assert _by_id(after)["e1_label"]["text"] == "renamed"


def test_saving_a_dragged_frame_keeps_routed_arrows(client, seed):
    seed("flow", "Flow")
    elements = _diagram()
    assert client.put("/api/boards/flow", json={"elements": elements}).status_code == 200
    stored = client.get("/api/boards/flow").json()["elements"]
    dragged = copy.deepcopy(stored)
    for element in dragged:
        if element["type"] != "arrow" and not (
            element["type"] == "text" and (element.get("containerId") or "").startswith("e")
        ):
            element["x"] += 90
            element["y"] += 40
    assert client.put("/api/boards/flow", json={"elements": dragged}).status_code == 200
    saved = _by_id(client.get("/api/boards/flow").json()["elements"])
    for arrow in _arrows(stored):
        kept = saved[arrow["id"]]
        assert kept["points"] == arrow["points"], arrow["id"]
        assert (kept["x"], kept["y"]) == (round(arrow["x"] + 90, 1), round(arrow["y"] + 40, 1))


def test_pushing_a_block_aside_keeps_routed_arrows_that_leave_it():
    """`add_diagram` pushes neighbours aside; an arrow from a pushed block to one that stays keeps its route."""
    from board.scene.arrange import _Block, _shift
    from board.scene.editor import SceneEditor

    elements = _diagram()
    editor = SceneEditor(elements)
    b = editor.by_id["b"]
    before = copy.deepcopy(editor.by_id["e1"])
    _shift(editor, _Block(key="b", rect=measure_bounds(b), members={"b", "b_text"}), 0.0, 24.0)

    moved = editor.by_id["e1"]
    assert len(moved["points"]) == len(before["points"])
    assert _is_orthogonal(moved)
    assert arrow_points(moved)[0] == arrow_points(before)[0]
    assert _on_edge(arrow_points(moved)[-1], measure_bounds(editor.by_id["b"]))
