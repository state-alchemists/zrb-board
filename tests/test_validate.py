"""The geometry checks an agent cannot make by looking: one test per finding, the HTTP route,
the patch summary, and the placement that no longer overlaps silently."""

import pytest

from board import tools
from board.scene import apply_patch, validate
from board.scene.editor import SceneEditor
from board.scene.geometry import bounds_overlap
from board.scene.validate import FAIL, WARN, UnknownScope, validate_scene


def box(eid, x, y, w=100, h=60, **extra):
    return {
        "id": eid, "type": "rectangle", "x": x, "y": y, "width": w, "height": h,
        "isDeleted": False, "boundElements": [], **extra,
    }


def frame(eid, x, y, w=600, h=400):
    return {"id": eid, "type": "frame", "x": x, "y": y, "width": w, "height": h,
            "isDeleted": False, "name": eid}


def arrow(eid, x, y, dx, dy, start=None, end=None, **extra):
    return {
        "id": eid, "type": "arrow", "x": x, "y": y, "width": abs(dx), "height": abs(dy),
        "points": [[0, 0], [dx, dy]], "isDeleted": False, "boundElements": [],
        "startBinding": {"elementId": start} if start else None,
        "endBinding": {"elementId": end} if end else None, **extra,
    }


def label(eid, container, x, y, w=40, h=20, text="x"):
    return {"id": eid, "type": "text", "x": x, "y": y, "width": w, "height": h,
            "text": text, "containerId": container, "isDeleted": False}


def card(eid, x, y, w=300, h=200, markdown="hello", **custom):
    return {
        "id": eid, "type": "embeddable", "x": x, "y": y, "width": w, "height": h,
        "isDeleted": False,
        "customData": {"kind": "markdown", "title": "T", "markdown": markdown, **custom},
    }


def codes(elements, severity=None, scope=None):
    return [f.code for f in validate_scene(elements, scope) if severity in (None, f.severity)]


def test_clean_scene_has_no_findings():
    elements = [box("a", 0, 0), box("b", 300, 0), arrow("e", 106, 30, 188, 0, "a", "b")]
    assert validate_scene(elements) == []


def test_overlapping_nodes_fail():
    found = validate_scene([box("a", 0, 0), box("b", 50, 20)])
    assert [(f.severity, f.code) for f in found] == [(FAIL, "overlap")]
    assert set(found[0].ids) == {"a", "b"}


def test_touching_or_deleted_nodes_do_not_overlap():
    deleted = box("c", 0, 0, isDeleted=True)
    assert validate_scene([box("a", 0, 0), box("b", 100, 0), deleted]) == []


def test_overlap_ignores_bound_text_arrows_frames_and_groups():
    elements = [
        frame("f", -20, -20, 400, 300),
        box("a", 0, 0, frameId="f"),
        label("a_text", "a", 20, 20, text="A"),
        box("g1", 200, 0, groupIds=["g"], frameId="f"),
        box("g2", 220, 10, groupIds=["g"], frameId="f"),
        arrow("e", 0, 30, 300, 0, frameId="f"),
    ]
    assert "overlap" not in codes(elements)


def test_overlapping_frames_fail():
    found = validate_scene([frame("f1", 0, 0), frame("f2", 500, 100)])
    assert [(f.severity, f.code) for f in found] == [(FAIL, "frame_overlap")]


def test_child_outside_its_frame_fails():
    elements = [frame("f", 0, 0, 300, 200), box("a", 250, 50, frameId="f")]
    found = validate_scene(elements)
    assert [(f.severity, f.code) for f in found] == [(FAIL, "outside_frame")]
    assert set(found[0].ids) == {"a", "f"}


def test_child_of_a_missing_frame_fails():
    assert codes([box("a", 0, 0, frameId="gone")], FAIL) == ["frame_missing"]


def test_arrow_bound_to_missing_or_deleted_element_fails():
    elements = [box("a", 0, 0), box("b", 300, 0, isDeleted=True),
                arrow("e1", 106, 30, 188, 0, "a", "b"),
                arrow("e2", 106, 30, 188, 0, "a", "nowhere")]
    found = [f for f in validate_scene(elements) if f.code == "binding_missing"]
    assert [f.ids for f in found] == [("e1",), ("e2",)]
    assert all(f.severity == FAIL for f in found)


def test_arrow_label_on_a_node_warns():
    elements = [
        box("a", 0, 0), box("b", 300, 0), box("c", 140, 5, 80, 50),
        arrow("e", 106, 30, 188, 0, "a", "b"),
        label("e_label", "e", 150, 20, 60, 20, text="JWT"),
    ]
    found = [f for f in validate_scene(elements) if f.code == "label_on_node"]
    assert [f.severity for f in found] == [WARN]
    assert set(found[0].ids) == {"e_label", "e", "c"}


def test_arrow_through_an_unbound_node_warns_but_not_through_its_own_ends():
    elements = [
        box("a", 0, 0), box("b", 400, 0), box("mid", 180, 0),
        arrow("e", 106, 30, 288, 0, "a", "b"),
    ]
    found = [f for f in validate_scene(elements) if f.code == "arrow_through_node"]
    assert [(f.severity, set(f.ids)) for f in found] == [(WARN, {"e", "mid"})]
    assert "mid" in found[0].message


def test_crossing_arrows_warn_once_per_frame_and_list_pairs():
    elements = [
        arrow("e1", 0, 0, 200, 200, frameId="f"),
        arrow("e2", 200, 0, -200, 200, frameId="f"),
        arrow("e3", 0, 300, 200, 0, frameId="f"),
    ]
    found = [f for f in validate_scene(elements) if f.code == "arrow_crossings"]
    assert len(found) == 1 and found[0].severity == WARN
    assert "1 arrow crossing in frame f" in found[0].message
    assert "e1×e2" in found[0].message


def test_arrows_meeting_at_a_shared_end_do_not_cross():
    elements = [arrow("e1", 0, 0, 100, 50), arrow("e2", 0, 100, 100, -50)]
    assert "arrow_crossings" not in codes(elements)


def test_measured_card_content_taller_than_card_fails():
    found = validate_scene([card("c", 0, 0, h=200, contentHeight=340)])
    assert [(f.severity, f.code) for f in found] == [(FAIL, "card_overflow")]
    assert "content 340 taller than card 200" in found[0].message


def test_measured_card_content_that_fits_passes_even_when_text_is_long():
    long = "\n".join(f"line {i}" for i in range(40))
    elements = [card("c", 0, 0, h=200, markdown=long, contentHeight=180)]
    assert validate_scene(elements) == []


def test_unmeasured_card_overflow_is_an_estimate_warning():
    long = "\n".join(f"line {i}" for i in range(40))
    found = validate_scene([card("c", 0, 0, h=200, markdown=long)])
    assert [(f.severity, f.code) for f in found] == [(WARN, "card_overflow_estimated")]
    assert "estimated" in found[0].message


def test_card_sized_by_the_patch_engine_is_not_flagged():
    elements, _ = apply_patch(
        [], [{"op": "add_markdown", "id": "m", "title": "Latency",
              "markdown": "| a | b |\n|---|---|\n| 1 | 2 |\n\n- point\n- point"}],
    )
    assert validate_scene(elements) == []


def test_bound_text_larger_than_its_shape_warns():
    elements = [box("a", 0, 0, 100, 40, boundElements=[{"id": "t", "type": "text"}]),
                label("t", "a", 0, 0, 160, 80, text="far too long")]
    assert codes(elements, WARN) == ["text_overflow"]


def test_wide_frame_and_board_warn_about_readability():
    elements = [frame("f", 0, 0, 3200, 400), box("a", 100, 100, frameId="f")]
    found = {f.code: f for f in validate_scene(elements)}
    assert found["unreadable_frame"].ids == ("f",)
    assert "45%" in found["unreadable_frame"].message
    assert "7.2 px" in found["unreadable_frame"].message
    assert found["unreadable_board"].ids == ()
    assert "unreadable_board" not in codes(elements, scope="f")


def test_a_compact_board_is_readable():
    assert validate_scene([frame("f", 0, 0, 1400, 400)]) == []


def test_scope_keeps_findings_that_involve_the_frame_or_ids():
    elements = [
        frame("f1", 0, 0, 400, 300), box("a", 10, 60, frameId="f1"),
        box("b", 40, 80, frameId="f1"),
        box("c", 1000, 0), box("d", 1020, 10),
    ]
    assert len(validate_scene(elements)) == 2
    assert [set(f.ids) for f in validate_scene(elements, "f1")] == [{"a", "b"}]
    assert [set(f.ids) for f in validate_scene(elements, "c")] == [{"c", "d"}]
    with pytest.raises(UnknownScope):
        validate_scene(elements, "nope")


def test_fails_sort_before_warns():
    elements = [arrow("e1", 0, 0, 200, 200), arrow("e2", 200, 0, -200, 200),
                box("a", 0, 500), box("b", 20, 520)]
    assert [f.severity for f in validate_scene(elements)] == [FAIL, WARN]


def test_report_lists_sections_and_a_count_line():
    elements = [box("a", 0, 0), box("b", 50, 20)]
    report = validate.render_report("demo", "r1", elements)
    assert "## FAIL (1)" in report and "## WARN" not in report
    assert report.splitlines()[-1].startswith("NOT PASSING: 2 elements, 0 frames, 0 arrows")
    clean = validate.render_report("demo", "r1", [box("a", 0, 0)])
    assert clean.splitlines()[-1] == (
        "PASS: 1 elements, 0 frames, 0 arrows checked — 0 FAIL, 0 WARN"
    )


# --- route, tool, and patch summary --------------------------------------------------


OVERLAP_ELEMENTS = [
    {"op": "add_node", "id": "a", "text": "A", "x": 0, "y": 0},
    {"op": "add_node", "id": "b", "text": "B", "x": 40, "y": 10},
]


def test_route_returns_markdown_and_scopes(client, seed):
    seed("demo")
    client.post("/api/boards/demo/patch", json={"ops": OVERLAP_ELEMENTS})
    report = client.get("/api/boards/demo/validate.md")
    assert report.status_code == 200
    assert "## FAIL (1)" in report.text and "[a, b]" in report.text
    scoped = client.get("/api/boards/demo/validate.md", params={"scope": "a"})
    assert "[a, b]" in scoped.text
    assert client.get("/api/boards/demo/validate.md", params={"scope": "zz"}).status_code == 422
    assert client.get("/api/boards/missing/validate.md").status_code == 404


def test_patch_response_findings_cover_only_what_the_patch_touched(client, seed):
    seed("demo")
    first = client.post("/api/boards/demo/patch", json={"ops": OVERLAP_ELEMENTS}).json()
    assert [(f["severity"], f["code"]) for f in first["findings"]] == [("FAIL", "overlap")]
    second = client.post(
        "/api/boards/demo/patch",
        json={"ops": [{"op": "add_node", "id": "far", "text": "Far", "x": 900, "y": 0}]},
    ).json()
    assert second["findings"] == []


@pytest.fixture
def wired(client, monkeypatch):
    def fake_request(method, path, payload=None):
        res = client.request(method, path, json=payload)
        assert res.status_code < 400, res.text
        return res.headers.get("content-type", "text/plain"), res.text

    monkeypatch.setattr(tools, "_request", fake_request)
    return tools


def test_board_patch_ends_with_a_validate_line(wired):
    wired.BoardCreate("demo")
    clean = wired.BoardPatch("demo", [{"op": "add_node", "id": "a", "text": "A"}])
    assert clean.splitlines()[-1] == "validate: clean"
    bad = wired.BoardPatch("demo", OVERLAP_ELEMENTS)
    assert "validate: FAIL [" in bad.splitlines()[-1]


def test_board_patch_folds_findings_beyond_ten(wired):
    wired.BoardCreate("demo")
    ops = [{"op": "add_node", "id": f"n{i}", "text": "N", "x": 0, "y": 0} for i in range(6)]
    reply = wired.BoardPatch("demo", ops)
    lines = [ln for ln in reply.splitlines() if ln.startswith("validate:") or ln.startswith("+")]
    assert len([ln for ln in lines if ln.startswith("validate: FAIL")]) == 10
    assert lines[-1] == "+5 more — call BoardValidate"


def test_board_validate_tool_reads_the_route(wired):
    wired.BoardCreate("demo")
    wired.BoardPatch("demo", OVERLAP_ELEMENTS)
    assert "## FAIL (1)" in wired.BoardValidate("demo", purpose="check")
    assert "NOT PASSING" in wired.BoardValidate("demo", scope="a")


# --- placement ----------------------------------------------------------------------


def test_placement_in_a_frame_avoids_a_neighbouring_frames_cards():
    editor = SceneEditor(
        [
            frame("f1", 0, 0, 400, 300),
            frame("f2", 500, 0, 400, 300),
            box("theirs", 520, 60, 140, 60, frameId="f2"),
        ]
    )
    x, y = editor.nudge_to_free_spot(520, 60, 140, 60, frame_id="f1", step_y=92)
    placed = (x, y, x + 140, y + 60)
    assert not bounds_overlap(placed, (520, 60, 660, 120), padding=0)
    assert not editor.summary


def test_placement_steps_right_when_a_column_is_full():
    ops = [{"op": "add_node", "id": "a", "text": "A", "x": 0, "y": 0}]
    ops += [
        {"op": "add_node", "id": f"w{i}", "text": "W", "x": 200, "y": i * 76}
        for i in range(40)
    ]
    ops.append({"op": "add_node", "id": "z", "text": "Z", "place": "right_of:a"})
    elements, summary = apply_patch([], ops)
    assert not [f for f in validate_scene(elements) if f.code == "overlap"]
    assert not any(line.startswith("!") for line in summary)


def test_placement_warns_instead_of_overlapping_silently(monkeypatch):
    monkeypatch.setattr("board.scene.editor.PLACEMENT_RINGS", 0)
    editor = SceneEditor([box(f"b{i}", 0, i * 76, 140, 60) for i in range(26)])
    x, y = editor.nudge_to_free_spot(0, 0, 140, 60, frame_id=None, step_y=76)
    assert any(line.startswith("! warning: no free spot") for line in editor.summary)
    assert (x, y) == (0, 0)
