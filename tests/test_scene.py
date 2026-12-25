import pytest

from board import scene
from board.scene import PatchError, apply_patch


def _by_id(elements):
    return {e["id"]: e for e in elements if not e.get("isDeleted")}


def test_scene_package_keeps_its_public_surface():
    assert scene.PALETTE["blue"] == ("#1971c2", "#d0ebff")
    assert scene.MARKDOWN_EMBED_LINK == "https://zrb-board.local/markdown"
    assert scene.is_markdown_card(
        {"type": "embeddable", "customData": {"kind": "markdown"}}
    )
    with pytest.raises(scene.PatchError):
        scene.apply_patch([], [])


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
    with pytest.raises(PatchError):
        apply_patch([], [{"op": "add_markdown"}])


def test_add_update_and_connect_markdown_card():
    elements, summary = apply_patch(
        [],
        [
            {"op": "add_frame", "id": "f1", "title": "Specs"},
            {"op": "add_node", "id": "api", "text": "API Gateway", "frame": "f1"},
            {
                "op": "add_markdown",
                "id": "latency",
                "title": "Latency SLA",
                "markdown": "| Route | P99 |\n|---|---:|\n| /login | 45ms |\n\n```mermaid\ngraph LR\n  A-->B\n```",
                "frame": "f1",
                "place": "right_of:api",
            },
            {"op": "connect", "id": "link1", "from": "api", "to": "latency", "label": "metrics"},
        ],
    )
    active = _by_id(elements)
    card = active["latency"]
    assert card["type"] == "embeddable"
    assert card["link"] == "https://zrb-board.local/markdown"
    assert card["customData"]["kind"] == "markdown"
    assert card["customData"]["title"] == "Latency SLA"
    assert "| /login | 45ms |" in card["customData"]["markdown"]
    assert card["width"] >= 500  # auto-sized wider for mermaid + table
    assert card["x"] > active["api"]["x"]
    assert card["frameId"] == "f1"
    assert any(b["id"] == "link1" and b["type"] == "arrow" for b in card["boundElements"])
    assert any("markdown [latency]" in line for line in summary)

    # Updating a markdown card updates customData without creating floating bound text.
    elements, _ = apply_patch(
        elements,
        [
            {
                "op": "update",
                "id": "latency",
                "title": "Updated SLA",
                "markdown": "- [x] Verified\n- [ ] Rollout",
            }
        ],
    )
    updated = _by_id(elements)["latency"]
    assert updated["customData"]["title"] == "Updated SLA"
    assert updated["customData"]["markdown"] == "- [x] Verified\n- [ ] Rollout"
    assert not any(b.get("type") == "text" for b in updated["boundElements"])


def test_split_title_operation_takes_the_rename_out_of_the_patch():
    element_ops = [
        {"op": "add_node", "id": "n1", "text": "Gateway"},
        {"op": "delete", "ids": ["n0"]},
    ]
    title, rest = scene.split_title_operation(
        [*element_ops, {"op": "rename", "title": "  Where each piece lives  "}]
    )
    assert title == "Where each piece lives"
    assert rest == element_ops


def test_split_title_operation_leaves_a_patch_without_a_rename_alone():
    ops = [{"op": "layout", "frame": "f1", "direction": "LR"}]
    assert scene.split_title_operation(ops) == (None, ops)


def test_split_title_operation_refuses_a_blank_or_repeated_rename():
    with pytest.raises(scene.PatchError):
        scene.split_title_operation([{"op": "rename", "title": "   "}])
    with pytest.raises(scene.PatchError):
        scene.split_title_operation([{"op": "rename"}])
    with pytest.raises(scene.PatchError):
        scene.split_title_operation(
            [
                {"op": "rename", "title": "One"},
                {"op": "rename", "title": "Two"},
            ]
        )


def _measured_markdown_card():
    elements, _ = scene.apply_patch(
        [],
        [{"op": "add_markdown", "id": "c1", "title": "T", "markdown": "one", "width": 400}],
    )
    elements[0]["customData"]["contentHeight"] = 900
    return elements


def test_update_drops_content_height_when_markdown_changes():
    elements, _ = scene.apply_patch(
        _measured_markdown_card(), [{"op": "update", "id": "c1", "markdown": "two"}]
    )
    assert "contentHeight" not in elements[0]["customData"]


def test_update_drops_content_height_when_width_changes():
    elements, _ = scene.apply_patch(
        _measured_markdown_card(), [{"op": "update", "id": "c1", "width": 600}]
    )
    assert "contentHeight" not in elements[0]["customData"]


def test_update_keeps_content_height_when_text_and_width_are_unchanged():
    elements, _ = scene.apply_patch(
        _measured_markdown_card(),
        [{"op": "update", "id": "c1", "title": "Renamed", "height": 700, "markdown": "one", "width": 400}],
    )
    assert elements[0]["customData"]["contentHeight"] == 900


def test_place_naming_a_coordinate_puts_the_card_there():
    """`place: "x,y"` is a corner, not a directive — the same spot `x` and `y` name."""
    elements, _ = scene.apply_patch(
        [],
        [
            {"op": "add_markdown", "id": "c1", "title": "T", "markdown": "one"},
            {"op": "update", "id": "c1", "place": "352,1071"},
        ],
    )
    assert (elements[0]["x"], elements[0]["y"]) == (352.0, 1071.0)


def test_place_naming_a_coordinate_survives_decimal_and_negative_values():
    elements, _ = scene.apply_patch(
        [],
        [
            {"op": "add_markdown", "id": "c1", "title": "T", "markdown": "one"},
            {"op": "update", "id": "c1", "place": "-420.5 , 801.25"},
        ],
    )
    assert (elements[0]["x"], elements[0]["y"]) == (-420.5, 801.25)


def test_place_naming_nothing_raises_instead_of_falling_back_to_auto():
    """A place string used to become `auto` in silence, which is how a coordinate got lost."""
    with pytest.raises(PatchError) as failure:
        scene.apply_patch(
            [],
            [
                {"op": "add_markdown", "id": "c1", "title": "T", "markdown": "one"},
                {"op": "update", "id": "c1", "place": "next to the other card"},
            ],
        )
    assert "unknown place directive" in str(failure.value)


def test_place_saying_auto_still_falls_through_to_the_packer():
    elements, _ = scene.apply_patch(
        [],
        [
            {"op": "add_markdown", "id": "c1", "title": "T", "markdown": "one"},
            {"op": "add_markdown", "id": "c2", "title": "U", "markdown": "two", "place": "auto"},
        ],
    )
    active = _by_id(elements)
    assert active["c2"]["x"] > active["c1"]["x"]


def test_a_coordinate_too_large_to_hold_is_refused():
    """Enough digits make `float()` return `inf`, which the response encoder then refuses."""
    with pytest.raises(PatchError) as failure:
        scene.apply_patch(
            [],
            [
                {"op": "add_markdown", "id": "c1", "title": "T", "markdown": "one"},
                {"op": "update", "id": "c1", "place": "9" * 400 + ",0"},
            ],
        )
    assert "must be finite" in str(failure.value)


def test_an_x_field_too_large_to_hold_is_refused():
    with pytest.raises(PatchError) as failure:
        scene.apply_patch(
            [],
            [
                {"op": "add_markdown", "id": "c1", "title": "T", "markdown": "one"},
                {"op": "update", "id": "c1", "x": float("inf"), "y": 0},
            ],
        )
    assert "must be finite" in str(failure.value)
