"""A moved group must not leave its arrows behind."""

from board.scene.anchors import STRANDED_DISTANCE, reanchor_stranded_arrows


def _card(card_id, x, y, width=200.0, height=100.0):
    return {
        "id": card_id,
        "type": "rectangle",
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "version": 1,
        "versionNonce": 1,
        "isDeleted": False,
    }


def _arrow(arrow_id, source_id, target_id, points):
    """*points* are absolute scene coordinates; Excalidraw stores them relative."""
    origin_x, origin_y = points[0]
    relative = [[x - origin_x, y - origin_y] for x, y in points]
    xs = [point[0] for point in relative]
    ys = [point[1] for point in relative]
    return {
        "id": arrow_id,
        "type": "arrow",
        "x": origin_x,
        "y": origin_y,
        "width": max(xs) - min(xs),
        "height": max(ys) - min(ys),
        "points": relative,
        "startBinding": {"elementId": source_id, "focus": 0, "gap": 6},
        "endBinding": {"elementId": target_id, "focus": 0, "gap": 6},
        "version": 1,
        "versionNonce": 1,
        "isDeleted": False,
    }


def _by_id(elements):
    return {element["id"]: element for element in elements}


def _endpoints(arrow):
    points = arrow["points"]
    return (
        (arrow["x"] + points[0][0], arrow["y"] + points[0][1]),
        (arrow["x"] + points[-1][0], arrow["y"] + points[-1][1]),
    )


def test_an_arrow_stranded_by_a_group_move_is_redrawn_on_its_cards():
    # Two cards side by side, arrow drawn edge to edge at y = 50.
    elements = [
        _card("left", 0, 0),
        _card("right", 400, 0),
        _arrow("e1", "left", "right", [[206, 50], [394, 50]]),
    ]

    # A frame drag moves the right-hand card down 300 px and redraws nothing.
    elements[1]["y"] = 300
    assert _endpoints(elements[2])[1] == (394, 50)

    fixed = _by_id(reanchor_stranded_arrows(elements))
    start, end = _endpoints(fixed["e1"])
    assert start == (206, 50)
    assert end == (394, 350)
    assert fixed["e1"]["startBinding"]["elementId"] == "left"
    assert fixed["e1"]["endBinding"]["elementId"] == "right"


def test_an_arrow_already_on_its_cards_is_left_exactly_as_it_was_drawn():
    # A hand-laid elbow: three points, both ends 6 px clear of their cards.
    elements = [
        _card("left", 0, 0),
        _card("right", 400, 200),
        _arrow("e1", "left", "right", [[206, 50], [303, 250], [394, 250]]),
    ]
    points_before = [list(point) for point in elements[2]["points"]]

    fixed = _by_id(reanchor_stranded_arrows(elements))

    assert fixed["e1"]["points"] == points_before


def test_a_threshold_between_a_nudge_and_a_move():
    drifted = [
        _card("left", 0, 0),
        _card("right", 400, 0),
        # End sits 10 px past the edge instead of 6: nudged, still anchored.
        _arrow("e1", "left", "right", [[206, 50], [398, 50]]),
    ]
    fixed = _by_id(reanchor_stranded_arrows(drifted))
    assert _endpoints(fixed["e1"]) == ((206, 50), (398, 50))

    moved = [
        _card("left", 0, 0),
        _card("right", 400, STRANDED_DISTANCE * 25),
        _arrow("e1", "left", "right", [[206, 50], [394, 50]]),
    ]
    fixed = _by_id(reanchor_stranded_arrows(moved))
    assert _endpoints(fixed["e1"])[1] == (394, STRANDED_DISTANCE * 25 + 50)


def test_arrows_without_two_distinct_bindings_are_ignored():
    elements = [
        _card("left", 0, 0),
        _arrow("self", "left", "left", [[206, 50], [394, 50]]),
        _arrow("loose", "left", "missing", [[206, 50], [900, 900]]),
    ]
    fixed = _by_id(reanchor_stranded_arrows(elements))
    assert _endpoints(fixed["self"]) == ((206, 50), (394, 50))
    assert _endpoints(fixed["loose"]) == ((206, 50), (900, 900))


def test_saving_a_board_re_anchors_an_arrow_left_behind(client, seed):
    seed("drag", "Drag")
    elements = [
        _card("left", 0, 0),
        _card("right", 400, 400),
        _arrow("e1", "left", "right", [[206, 50], [394, 50]]),
    ]
    res = client.put("/api/boards/drag", json={"elements": elements, "merge": True})
    assert res.status_code == 200

    stored = client.get("/api/boards/drag").json()["elements"]
    arrow = _by_id(stored)["e1"]
    start, end = _endpoints(arrow)
    assert start == (206, 50)
    assert end == (394, 450)
