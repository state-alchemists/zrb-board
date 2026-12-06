import pytest

from board.scene import PatchError, apply_patch


def _by_id(elements):
    return {e["id"]: e for e in elements if not e.get("isDeleted")}


def test_add_frame_nodes_connect_and_auto_expand_frame():
    elements, summary = apply_patch(
        [],
        [
            {"op": "add_frame", "id": "auth", "title": "Auth Flow"},
            {"op": "add_node", "id": "gw", "shape": "rectangle", "text": "API Gateway", "frame": "auth", "color": "blue"},
            {"op": "add_node", "id": "svc", "shape": "ellipse", "text": "Auth Service", "frame": "auth", "place": "right_of:gw", "color": "green"},
            {"op": "connect", "id": "e1", "from": "gw", "to": "svc", "label": "JWT"},
        ],
    )
    active = _by_id(elements)
    assert {"auth", "gw", "svc", "e1"}.issubset(active.keys())
    assert active["gw"]["frameId"] == "auth"
    assert active["svc"]["frameId"] == "auth"
    assert active["svc"]["x"] > active["gw"]["x"] + active["gw"]["width"]

    # Bound text exists for both containers and arrow label.
    gw_text_ref = next(b["id"] for b in active["gw"]["boundElements"] if b["type"] == "text")
    assert active[gw_text_ref]["text"] == "API Gateway"
    assert active[gw_text_ref]["containerId"] == "gw"

    arrow = active["e1"]
    assert arrow["startBinding"]["elementId"] == "gw"
    assert arrow["endBinding"]["elementId"] == "svc"
    arrow_label_ref = next(b["id"] for b in arrow["boundElements"] if b["type"] == "text")
    assert active[arrow_label_ref]["text"] == "JWT"

    # Frame encloses both child nodes.
    frame = active["auth"]
    assert frame["x"] <= active["gw"]["x"]
    assert frame["x"] + frame["width"] >= active["svc"]["x"] + active["svc"]["width"]
    assert len(summary) == 4


def test_add_note_creates_sticky_and_dashed_pointer():
    elements, _ = apply_patch(
        [],
        [
            {"op": "add_node", "id": "db", "text": "Postgres"},
            {"op": "add_note", "id": "q1", "target": "db", "text": "Read replica needed?"},
        ],
    )
    active = _by_id(elements)
    assert active["q1"]["customData"]["role"] == "sticky"
    arrows = [e for e in active.values() if e["type"] == "arrow"]
    assert len(arrows) == 1
    assert arrows[0]["strokeStyle"] == "dashed"
    assert arrows[0]["startBinding"]["elementId"] == "q1"
    assert arrows[0]["endBinding"]["elementId"] == "db"


def test_update_text_position_and_delete_cleans_bound_elements():
    elements, _ = apply_patch(
        [],
        [
            {"op": "add_node", "id": "a", "text": "Old"},
            {"op": "add_node", "id": "b", "text": "Target", "place": "right_of:a"},
            {"op": "connect", "id": "e1", "from": "a", "to": "b", "label": "calls"},
        ],
    )
    elements, _ = apply_patch(
        elements,
        [
            {"op": "update", "id": "a", "text": "Updated Service Name", "color": "purple", "x": 50, "y": 300},
        ],
    )
    active = _by_id(elements)
    text_id = next(b["id"] for b in active["a"]["boundElements"] if b["type"] == "text")
    assert active[text_id]["text"] == "Updated Service Name"
    assert active["a"]["y"] == 300
    assert active["a"]["backgroundColor"] == "#e5dbff"

    # Deleting `a` soft-deletes `a`, its bound text, `e1`, and `e1`'s label, leaving `b` intact.
    elements, _ = apply_patch(elements, [{"op": "delete", "ids": ["a"]}])
    active_after = _by_id(elements)
    assert "a" not in active_after
    assert text_id not in active_after
    assert "e1" not in active_after
    assert "b" in active_after


def test_layered_layout_arranges_dag_left_to_right():
    elements, _ = apply_patch(
        [],
        [
            {"op": "add_frame", "id": "f1", "title": "Pipeline"},
            {"op": "add_node", "id": "n1", "text": "Ingest", "frame": "f1", "x": 500, "y": 500},
            {"op": "add_node", "id": "n2", "text": "Transform", "frame": "f1", "x": 100, "y": 100},
            {"op": "add_node", "id": "n3", "text": "Store", "frame": "f1", "x": 100, "y": 100},
            {"op": "connect", "from": "n1", "to": "n2"},
            {"op": "connect", "from": "n2", "to": "n3"},
            {"op": "layout", "frame": "f1", "direction": "LR"},
        ],
    )
    active = _by_id(elements)
    assert active["n1"]["x"] < active["n2"]["x"] < active["n3"]["x"]


def test_invalid_patch_raises_clear_error():
    with pytest.raises(PatchError):
        apply_patch([], [])
    with pytest.raises(PatchError):
        apply_patch([], [{"op": "fly_to_moon"}])
    with pytest.raises(PatchError):
        apply_patch([], [{"op": "connect", "from": "missing", "to": "also_missing"}])
