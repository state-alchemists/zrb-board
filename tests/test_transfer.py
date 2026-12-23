"""Copy and move elements between boards: selection, ids, placement, revisions, assets."""

import pytest

from board.scene import apply_patch
from board.scene.geometry import measure_bounds
from board.store import BoardNotFound
from board.transfer import TransferError
from conftest import TINY_PNG_BYTES, TINY_PNG_DATA_URL


def _patch(store, name, ops):
    board = store.read(name)
    elements, _ = apply_patch(board.elements, ops)
    store.save(name, elements=elements, files=board.files, actor="test", merge=False)


def _active(board):
    return {el["id"]: el for el in board.active_elements()}


@pytest.fixture
def split(store):
    """`big` holds a frame with two cards and a labelled arrow, plus things outside it."""
    store.create("big", title="Big")
    store.create("small", title="Small")
    _patch(
        store,
        "big",
        [
            {"op": "add_frame", "id": "f1", "title": "Auth"},
            {"op": "add_node", "id": "gw", "text": "Gateway", "frame": "f1"},
            {"op": "add_node", "id": "auth", "text": "Auth", "frame": "f1", "place": "right_of:gw"},
            {"op": "connect", "from": "gw", "to": "auth", "label": "verifies", "id": "inner"},
            {"op": "add_markdown", "id": "spec", "title": "Spec", "markdown": "# Spec", "frame": "f1"},
            {"op": "add_node", "id": "ext", "text": "Elsewhere", "place": "below:f1"},
            {"op": "connect", "from": "auth", "to": "ext", "id": "outer"},
        ],
    )
    return store


def test_copy_frame_brings_children_labels_and_internal_arrows(split):
    store = split
    before = store.read("big")

    result = store.transfer("big", "small", ["f1"], mode="copy", actor="tara")

    big, small = store.read("big"), store.read("small")
    assert big.rev == before.rev  # a copy leaves the source alone
    assert result["source_rev"] == before.rev and result["target_rev"] == small.rev
    moved = _active(small)
    assert {"f1", "gw", "auth", "spec", "inner"} <= set(moved)
    assert "ext" not in moved and "outer" not in moved
    labels = [el["text"] for el in moved.values() if el["type"] == "text"]
    assert sorted(labels) == ["Auth", "Gateway", "verifies"]
    assert moved["spec"]["customData"]["kind"] == "markdown"
    assert moved["spec"]["frameId"] == "f1"
    assert moved["inner"]["startBinding"]["elementId"] == "gw"
    assert moved["inner"]["endBinding"]["elementId"] == "auth"
    assert any("outer" in line and "ext" in line for line in result["dropped"])
    # the arrow to the unselected card left no dangling binding on the copied card
    assert all(b["id"] != "outer" for b in moved["auth"]["boundElements"])
    assert result["mapping"]["gw"] == "gw"


def test_move_deletes_from_source_and_bumps_both_revisions_and_events(split):
    store = split
    big_before, small_before = store.read("big"), store.read("small")
    queue = store.subscribe("small")

    result = store.transfer("big", "small", "f1", mode="move", actor="tara")

    big, small = store.read("big"), store.read("small")
    assert big.rev != big_before.rev and small.rev != small_before.rev
    assert result["source_rev"] == big.rev and result["target_rev"] == small.rev
    remaining = _active(big)
    assert set(remaining) == {"ext"} | {
        el["id"] for el in remaining.values() if el["type"] == "text" and el["text"] == "Elsewhere"
    }
    # the arrow left behind with a missing end is removed with it, not left dangling
    assert "outer" not in remaining

    small_events = store.events("small", since_rev=small_before.rev)
    assert [e["rev"] for e in small_events] == [small.rev]
    assert small_events[0]["actor"] == "tara"
    assert any("from board big" in line for line in small_events[0]["changes"])
    big_events = store.events("big", since_rev=big_before.rev)
    assert [e["rev"] for e in big_events] == [big.rev]
    assert any("to board small" in line for line in big_events[0]["changes"])
    assert queue.get_nowait()["rev"] == small.rev


def test_colliding_ids_get_fresh_names_and_every_reference_follows(split):
    store = split
    store.transfer("big", "small", ["f1"])  # first copy keeps its ids
    again = store.transfer("big", "small", ["f1"], place="below:f1")

    mapping = again["mapping"]
    assert all(mapping[old] != old for old in ("f1", "gw", "auth", "spec", "inner"))
    small = store.read("small")
    by_id = _active(small)
    new_gw, new_auth, new_arrow = mapping["gw"], mapping["auth"], mapping["inner"]
    assert by_id[new_gw]["frameId"] == mapping["f1"]
    arrow = by_id[new_arrow]
    assert arrow["startBinding"]["elementId"] == new_gw
    assert arrow["endBinding"]["elementId"] == new_auth
    assert any(b["id"] == new_arrow for b in by_id[new_gw]["boundElements"])
    # each bound text points at its renamed container and the container lists it
    for el in by_id.values():
        if el["type"] == "text" and el["containerId"] in (new_gw, new_auth, new_arrow):
            assert any(b["id"] == el["id"] for b in by_id[el["containerId"]]["boundElements"])
    # the original copy is untouched
    assert by_id["gw"]["frameId"] == "f1"


def test_group_ids_are_renamed_when_the_target_already_uses_them(store):
    store.create("a")
    store.create("b")
    pair = [
        {"id": "p1", "type": "rectangle", "x": 0, "y": 0, "width": 50, "height": 50,
         "groupIds": ["g"], "version": 1, "versionNonce": 1, "isDeleted": False},
        {"id": "p2", "type": "rectangle", "x": 80, "y": 0, "width": 50, "height": 50,
         "groupIds": ["g"], "version": 1, "versionNonce": 1, "isDeleted": False},
    ]
    store.save("a", elements=pair)
    store.save("b", elements=[{**pair[0], "id": "q1"}])

    result = store.transfer("a", "b", "p1")  # selecting one member brings the group

    assert set(result["ids"]) == {"p1", "p2"}
    moved = [el for el in store.read("b").elements if el["id"] in ("p1", "p2")]
    assert len(moved) == 2
    new_group = moved[0]["groupIds"][0]
    assert new_group != "g" and moved[1]["groupIds"] == [new_group]


def test_auto_placement_keeps_layout_and_clears_existing_frames(split):
    store = split
    store.create("target")
    _patch(store, "target", [{"op": "add_frame", "id": "t1", "title": "Existing"},
                              {"op": "add_node", "id": "tn", "text": "N", "frame": "t1"}])
    existing = store.read("target")
    frame = _active(existing)["t1"]
    _, _, right_edge, _ = measure_bounds(frame)

    store.transfer("big", "target", "f1")

    target = store.read("target")
    by_id = _active(target)
    assert by_id["f1"]["x"] > right_edge
    source = _active(store.read("big"))
    # relative positions inside the bundle are preserved
    dx = by_id["f1"]["x"] - source["f1"]["x"]
    dy = by_id["f1"]["y"] - source["f1"]["y"]
    assert by_id["auth"]["x"] - source["auth"]["x"] == pytest.approx(dx, abs=0.2)
    assert by_id["auth"]["y"] - source["auth"]["y"] == pytest.approx(dy, abs=0.2)


def test_explicit_and_relative_placement(split):
    store = split
    store.create("t1")
    store.create("t2")
    store.create("t3")
    store.transfer("big", "t1", "gw", place="300,-40")
    gw = _active(store.read("t1"))["gw"]
    assert (gw["x"], gw["y"]) == (300.0, -40.0)

    store.transfer("big", "t2", "gw")
    store.transfer("big", "t2", "auth", place="right_of:gw")
    t2 = _active(store.read("t2"))
    assert t2["auth"]["x"] >= t2["gw"]["x"] + t2["gw"]["width"]

    store.transfer("big", "t3", "gw")
    store.transfer("big", "t3", "auth", place="below:gw")
    t3 = _active(store.read("t3"))
    assert t3["auth"]["y"] >= t3["gw"]["y"] + t3["gw"]["height"]

    # right_of a card that already has something beside it slides clear instead of overlapping
    store.transfer("big", "t3", "ext", place="right_of:gw")
    t3 = _active(store.read("t3"))
    assert t3["ext"]["x"] > t3["gw"]["x"]


def test_bad_place_selection_and_mode_are_refused_before_any_write(split):
    store = split
    before = (store.read("big").rev, store.read("small").rev)
    for kwargs in (
        {"ids": ["nope"]},
        {"ids": ["f1"], "place": "sideways"},
        {"ids": ["f1"], "place": "right_of:ghost"},
        {"ids": ["f1"], "mode": "teleport"},
        {"ids": []},
        {"ids": ["outer"]},  # only arrow, bound to an unselected card
    ):
        with pytest.raises(TransferError):
            store.transfer("big", "small", **kwargs)
    with pytest.raises(TransferError):
        store.transfer("big", "big", ["f1"])
    with pytest.raises(BoardNotFound):
        store.transfer("big", "ghost", ["f1"])
    assert (store.read("big").rev, store.read("small").rev) == before


def test_image_keeps_its_file_and_asset_survives_the_source_gc(store):
    store.create("a")
    store.create("b")
    asset = store.save_asset_data_url(TINY_PNG_DATA_URL)
    store.save(
        "a",
        elements=[
            {"id": "img", "type": "image", "fileId": "fid", "x": 5, "y": 5, "width": 40,
             "height": 40, "version": 1, "versionNonce": 1, "isDeleted": False}
        ],
        files={"fid": {"id": "fid", "assetId": asset["assetId"], "mimeType": "image/png"}},
    )

    store.transfer("a", "b", ["img"], mode="move")

    assert store.read("a").files == {}
    target = store.read("b")
    assert _active(target)["img"]["fileId"] == "fid"
    assert target.files["fid"]["assetId"] == asset["assetId"]
    path, _ = store.read_asset(asset["assetId"])
    assert path.read_bytes() == TINY_PNG_BYTES
    store._gc_unreferenced_assets(candidate_ids=None, orphan_ttl_seconds=0)
    assert store.asset_path(asset["assetId"]) is not None


def test_image_file_id_collision_with_a_different_asset_gets_a_new_file_id(store):
    store.create("a")
    store.create("b")
    first = store.save_asset(TINY_PNG_BYTES, "image/png")
    second = store.save_asset(TINY_PNG_BYTES + b"\x00", "image/png")
    image = {"type": "image", "fileId": "fid", "x": 0, "y": 0, "width": 10, "height": 10,
             "version": 1, "versionNonce": 1, "isDeleted": False}
    store.save("a", elements=[{**image, "id": "i1"}],
               files={"fid": {"id": "fid", "assetId": first["assetId"], "mimeType": "image/png"}})
    store.save("b", elements=[{**image, "id": "i2"}],
               files={"fid": {"id": "fid", "assetId": second["assetId"], "mimeType": "image/png"}})

    store.transfer("a", "b", "i1")

    target = store.read("b")
    by_id = _active(target)
    assert by_id["i2"]["fileId"] == "fid"
    assert by_id["i1"]["fileId"] != "fid"
    assert target.files[by_id["i1"]["fileId"]]["assetId"] == first["assetId"]
    assert target.files["fid"]["assetId"] == second["assetId"]


def test_failed_target_write_leaves_the_source_untouched(split, monkeypatch):
    store = split
    before_big = store.read("big")
    real_save = store.save

    def failing_save(name, *args, **kwargs):
        if name == "small":
            raise OSError("disk full")
        return real_save(name, *args, **kwargs)

    monkeypatch.setattr(store, "save", failing_save)
    with pytest.raises(OSError):
        store.transfer("big", "small", ["f1"], mode="move")

    after = store.read("big")
    assert after.rev == before_big.rev
    assert after.elements == before_big.elements
    assert store.read("small").active_elements() == []
    assert store.events("big", since_rev=before_big.rev) == []


def test_failed_source_write_rolls_the_target_back(store, monkeypatch):
    store.create("a")
    store.create("b")
    asset = store.save_asset_data_url(TINY_PNG_DATA_URL)
    image = {"id": "img", "type": "image", "fileId": "fid", "x": 5, "y": 5, "width": 40,
             "height": 40, "version": 1, "versionNonce": 1, "isDeleted": False}
    store.save(
        "a",
        elements=[image, {**image, "id": "other", "fileId": None, "type": "rectangle", "x": 300}],
        files={"fid": {"id": "fid", "assetId": asset["assetId"], "mimeType": "image/png"}},
    )
    store.save("b", elements=[{**image, "id": "keep", "fileId": None, "type": "rectangle"}])
    before_a, before_b = store.read("a"), store.read("b")
    queue = store.subscribe("b")
    real_save = store.save

    def failing_save(name, *args, **kwargs):
        if name == "a":
            raise OSError("disk full")
        return real_save(name, *args, **kwargs)

    monkeypatch.setattr(store, "save", failing_save)
    with pytest.raises(OSError, match="disk full"):
        store.transfer("a", "b", ["img"], mode="move", actor="tara")

    after_a, after_b = store.read("a"), store.read("b")
    assert after_a.elements == before_a.elements and after_a.files == before_a.files
    assert after_b.elements == before_b.elements and after_b.files == before_b.files
    assert after_b.rev == before_b.rev
    assert store.asset_path(asset["assetId"]) is not None
    # the copy and its rollback are both on the log and were both published to open browsers
    events = store.events("b")
    assert [e["rev"] for e in events][-1] == before_b.rev
    assert events[-2]["rev"] != before_b.rev
    assert any("rolled back" in line for line in events[-1]["changes"])
    assert queue.get_nowait()["rev"] != before_b.rev
    assert queue.get_nowait()["rev"] == before_b.rev
    # a retry once the disk recovers moves it exactly once
    monkeypatch.setattr(store, "save", real_save)
    store.transfer("a", "b", ["img"], mode="move")
    assert [el["id"] for el in store.read("b").active_elements()].count("img") == 1
    assert "img" not in _active(store.read("a"))


def test_http_route_and_error_statuses(client, split):
    store = split
    ok = client.post(
        "/api/boards/big/transfer",
        json={"target": "small", "ids": "f1,ext", "mode": "copy", "place": "auto", "actor": "tara"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["target_rev"] == store.read("small").rev
    assert body["mapping"]["f1"] == "f1"
    assert "ext" in body["ids"]
    # now the arrow between auth and ext has both ends selected, so it travels too
    assert body["dropped"] == []
    assert "outer" in _active(store.read("small"))

    assert client.post("/api/boards/ghost/transfer", json={"target": "small", "ids": ["x"]}).status_code == 404
    assert client.post("/api/boards/big/transfer", json={"target": "ghost", "ids": ["f1"]}).status_code == 404
    bad = client.post("/api/boards/big/transfer", json={"target": "small", "ids": ["zzz"]})
    assert bad.status_code == 422 and "zzz" in bad.json()["detail"]
    same = client.post("/api/boards/big/transfer", json={"target": "big", "ids": ["f1"]})
    assert same.status_code == 422


def test_map_since_rev_reports_the_transfer_on_both_boards(client, split):
    store = split
    small_rev = store.read("small").rev
    big_rev = store.read("big").rev
    client.post("/api/boards/big/transfer", json={"target": "small", "ids": ["f1"], "mode": "move"})

    small_map = client.get(f"/api/boards/small/map.md?since_rev={small_rev}").text
    big_map = client.get(f"/api/boards/big/map.md?since_rev={big_rev}").text
    assert "from board big" in small_map
    assert "to board small" in big_map


def test_diagram_group_references_follow_renamed_regions(store):
    """A diagram node names its group region by id; a rename on transfer must carry it along."""
    diagram = {
        "op": "add_diagram", "frame": None, "title": "Plan",
        "groups": [{"id": "g1", "title": "Prep"}],
        "nodes": [{"id": "a", "text": "A", "group": "g1"}, {"id": "b", "text": "B", "group": "g1"}],
        "edges": [{"from": "a", "to": "b"}],
    }
    diagram.pop("frame")
    store.create("src")
    store.create("dst")
    _patch(store, "src", [diagram])
    _patch(store, "dst", [diagram])  # the target already uses g1, a, b and the frame id

    frame_id = next(el["id"] for el in store.read("src").active_elements() if el["type"] == "frame")
    result = store.transfer("src", "dst", frame_id)

    mapping = result["mapping"]
    region = mapping["g1"]
    assert region != "g1"
    moved = _active(store.read("dst"))
    assert moved[mapping["a"]]["customData"]["group"] == region
    assert moved[mapping["b"]]["customData"]["group"] == region
    assert moved[mapping["g1_title"]]["customData"]["group"] == region
    # The target's own diagram still points at its own region.
    assert moved["a"]["customData"]["group"] == "g1"
