import os
import time

import pytest

from board.store import (
    ORPHAN_ASSET_TTL_SECONDS,
    AssetNotFound,
    BoardExists,
    BoardNotFound,
    InvalidAsset,
    InvalidName,
    RevConflict,
    UnknownStamp,
    mark_id,
    reconcile_elements,
    scene_rev,
)
from conftest import TINY_PNG_BYTES, TINY_PNG_DATA_URL


def test_create_read_list_and_remove_board(store):
    created = store.create("auth-flow", title="Auth Flow")
    assert created.name == "auth-flow"
    assert created.title == "Auth Flow"
    assert len(created.rev) == 12
    assert (store.boards_dir / "auth-flow.excalidraw").is_file()

    assert [b.name for b in store.list_boards()] == ["auth-flow"]
    reloaded = store.read("auth-flow")
    assert reloaded.rev == created.rev

    store.remove("auth-flow")
    assert store.list_boards() == []
    with pytest.raises(BoardNotFound):
        store.read("auth-flow")


def test_remove_takes_the_legacy_annotation_file_with_the_board(store):
    # A board older than the canvas rewrite left its margin notes in the meta folder,
    # and nothing has written or read that file since. Deleting the board used to leave
    # it behind, so the folder collected notes no page could reach.
    store.create("old")
    legacy = store.meta_dir / "old.annotations.json"
    legacy.write_text('{"annotations": [{"id": "a1", "note": "a quote, annotated"}]}')

    store.remove("old")

    assert not legacy.exists()


def test_create_refuses_duplicate_or_unsafe_names(store):
    store.create("one")
    with pytest.raises(BoardExists):
        store.create("one")
    for bad in ("../escape", "a/b", ".hidden", "name.excalidraw", "has space"):
        with pytest.raises(InvalidName):
            store.create(bad)


def test_save_reconciles_concurrent_edits_when_merge_enabled(store):
    b = store.create("collab")
    el_a = {"id": "a", "type": "rectangle", "x": 0, "y": 0, "width": 100, "height": 50, "version": 1, "versionNonce": 10, "isDeleted": False}
    el_b = {"id": "b", "type": "rectangle", "x": 200, "y": 0, "width": 100, "height": 50, "version": 1, "versionNonce": 20, "isDeleted": False}

    b1, _ = store.save("collab", [el_a], rev=b.rev, actor="tara")
    # Browser had stale rev `b.rev` and added `el_b` concurrently: merge keeps both!
    b2, _ = store.save("collab", [el_b], rev=b.rev, actor="go", merge=True)
    ids = {e["id"] for e in b2.active_elements()}
    assert ids == {"a", "b"}
    assert b2.rev != b1.rev


def test_save_refuses_stale_revision_when_merge_disabled(store):
    b = store.create("strict")
    el = {"id": "a", "type": "rectangle", "x": 0, "y": 0, "width": 50, "height": 50, "version": 1, "versionNonce": 1, "isDeleted": False}
    store.save("strict", [el], rev=b.rev)
    with pytest.raises(RevConflict):
        store.save("strict", [], rev=b.rev, merge=False)


def test_reconcile_picks_higher_version_and_tiebreaks_by_nonce():
    base = [
        {"id": "x", "version": 2, "versionNonce": 5, "x": 10},
        {"id": "y", "version": 1, "versionNonce": 99, "x": 10},
    ]
    inc = [
        {"id": "x", "version": 1, "versionNonce": 999, "x": 99},
        {"id": "y", "version": 1, "versionNonce": 100, "x": 20},
    ]
    merged = {e["id"]: e for e in reconcile_elements(base, inc)}
    assert merged["x"]["x"] == 10  # base version 2 > incoming 1
    assert merged["y"]["x"] == 20  # same version, incoming nonce 100 > 99


def test_pasted_images_are_externalized_from_scene_json(store):
    store.create("visual")
    img_el = {
        "id": "img1",
        "type": "image",
        "fileId": "file_abc",
        "x": 10,
        "y": 20,
        "width": 100,
        "height": 80,
        "version": 1,
        "versionNonce": 1,
        "isDeleted": False,
    }
    files = {"file_abc": {"id": "file_abc", "mimeType": "image/png", "dataURL": TINY_PNG_DATA_URL}}
    board, changes = store.save("visual", [img_el], files=files, actor="go")

    # On-disk .excalidraw file must NOT contain base64 dataURL.
    raw_text = (store.boards_dir / "visual.excalidraw").read_text(encoding="utf-8")
    assert "data:image/png" not in raw_text
    assert "assetId" in raw_text
    assert any("pasted image [img1]" in c for c in changes)

    asset_id = board.files["file_abc"]["assetId"]
    path, mime = store.read_asset(asset_id)
    assert mime == "image/png"
    assert path.read_bytes() == TINY_PNG_BYTES

    # Saving identical bytes deduplicates to the exact same assetId.
    again = store.save_asset(TINY_PNG_BYTES, "image/png")
    assert again["assetId"] == asset_id


def test_invalid_or_missing_assets_are_refused(store):
    with pytest.raises(InvalidAsset):
        store.save_asset(b"", "image/png")
    with pytest.raises(InvalidAsset):
        store.save_asset(b"hello", "application/javascript")
    with pytest.raises(InvalidAsset):
        store.save_asset(b"<svg><script>alert(1)</script></svg>", "image/svg+xml")
    with pytest.raises(InvalidAsset):
        store.save_asset_data_url("not-a-data-url")
    with pytest.raises(AssetNotFound):
        store.read_asset("deadbeef12345678")
    assert store.asset_path("../etc/passwd") is None


def test_asset_hash_separates_different_mime_types(store):
    as_png = store.save_asset(TINY_PNG_BYTES, "image/png")
    as_jpg = store.save_asset(TINY_PNG_BYTES, "image/jpeg")
    assert as_png["assetId"] != as_jpg["assetId"]
    assert store.read_asset(as_png["assetId"])[1] == "image/png"
    assert store.read_asset(as_jpg["assetId"])[1] == "image/jpeg"


def test_deleting_board_removes_its_snapshots_and_unreferenced_assets(store):
    store.create("temp")
    store.create("keeper")
    shared_asset = store.save_asset(TINY_PNG_BYTES, "image/png")["assetId"]
    only_temp_bytes = TINY_PNG_BYTES + b"extra"
    only_temp_asset = store.save_asset(only_temp_bytes, "image/png")["assetId"]

    img_el = lambda eid, fid: {
        "id": eid, "type": "image", "fileId": fid, "x": 0, "y": 0,
        "width": 10, "height": 10, "version": 1, "versionNonce": 1, "isDeleted": False,
    }
    store.save(
        "temp",
        [img_el("i1", "f1"), img_el("i2", "f2")],
        files={
            "f1": {"id": "f1", "assetId": shared_asset, "mimeType": "image/png"},
            "f2": {"id": "f2", "assetId": only_temp_asset, "mimeType": "image/png"},
        },
    )
    store.save(
        "keeper",
        [img_el("i1", "f1")],
        files={"f1": {"id": "f1", "assetId": shared_asset, "mimeType": "image/png"}},
    )
    snap = store.save_snapshot("temp", TINY_PNG_BYTES, targets=["i1"])
    assert store.snapshot_path(snap["id"]) is not None

    store.remove("temp")
    # Snapshots and exclusively-owned assets are gone; shared assets stay for `keeper`.
    assert store.snapshot_path(snap["id"]) is None
    assert store.asset_path(only_temp_asset) is None
    assert store.asset_path(shared_asset) is not None

    # Recreating a board with the same name never resurrects old snapshots.
    store.create("temp")
    assert store.list_snapshots("temp") == []


def test_snapshot_upload_refuses_nonexistent_board(store):
    with pytest.raises(BoardNotFound):
        store.save_snapshot("does-not-exist", TINY_PNG_BYTES)


def test_snapshots_and_event_deltas(store):
    b0 = store.create("snapboard")
    snap = store.save_snapshot("snapboard", TINY_PNG_BYTES, targets=["n1"], label="bug")
    assert store.snapshot_path(snap["id"]).read_bytes() == TINY_PNG_BYTES
    listed = store.list_snapshots("snapboard")
    assert len(listed) == 1 and listed[0]["targets"] == ["n1"]

    el = {"id": "n1", "type": "rectangle", "x": 10, "y": 10, "width": 100, "height": 50, "version": 1, "versionNonce": 1, "isDeleted": False}
    b1, _ = store.save("snapboard", [el], rev=b0.rev, actor="go")
    el2 = {**el, "x": 200, "version": 2, "versionNonce": 2}
    store.save("snapboard", [el2], rev=b1.rev, actor="tara")

    since = store.events("snapboard", since_rev=b1.rev)
    assert len(since) == 1
    assert since[0]["actor"] == "tara"
    assert any("moved [n1]" in c for c in since[0]["changes"])


def test_rev_ignores_volatile_fields_and_deleted_elements():
    a = [{"id": "n1", "type": "rectangle", "x": 0, "y": 0, "width": 10, "height": 10, "updated": 1, "versionNonce": 1, "isDeleted": False}]
    b = [{"id": "n1", "type": "rectangle", "x": 0, "y": 0, "width": 10, "height": 10, "updated": 999, "versionNonce": 888, "isDeleted": False}]
    assert scene_rev(a, "T") == scene_rev(b, "T")


def test_inbox_notify_and_retire(store):
    store.notify("board: arch — first question")
    store.notify("board: arch — second question")
    lines = [line for line in store.inbox().splitlines() if line.strip()]
    assert len(lines) == 2

    first_id = mark_id(lines[0])
    assert store.retire_marks(identity=first_id) == 1
    remaining = [line for line in store.inbox().splitlines() if line.strip()]
    assert len(remaining) == 1
    assert "second question" in remaining[0]

    with pytest.raises(UnknownStamp):
        store.retire_marks(upto="not-a-timestamp")
    assert store.retire_marks() == 1
    assert store.inbox().strip() == ""


def test_deleting_board_retires_only_its_inbox_marks(store):
    store.create("ui")
    store.create("ui-v2")
    store.notify("board: ui [targets: n1] [snapshot: /tmp/s.png] — check layout")
    store.notify("board: ui — general question")
    store.notify("board: ui-v2 — keep this mark")
    store.notify("unrelated inbox note")

    store.remove("ui")
    remaining = [line for line in store.inbox().splitlines() if line.strip()]
    assert len(remaining) == 2
    assert any("board: ui-v2" in line for line in remaining)
    assert any("unrelated inbox note" in line for line in remaining)
    assert not any("board: ui " in line or line.endswith("board: ui") for line in remaining)


def test_saving_after_image_deletion_gcs_unreferenced_assets(store):
    store.create("canvas")
    store.create("other")
    only_canvas_asset = store.save_asset(TINY_PNG_BYTES + b"only-canvas", "image/png")["assetId"]
    shared_asset = store.save_asset(TINY_PNG_BYTES + b"shared", "image/png")["assetId"]
    in_flight_asset = store.save_asset(TINY_PNG_BYTES + b"in-flight", "image/png")["assetId"]
    stale_orphan = store.save_asset(TINY_PNG_BYTES + b"stale-orphan", "image/png")["assetId"]
    stale_path = store.asset_path(stale_orphan)
    assert stale_path is not None
    old_mtime = time.time() - ORPHAN_ASSET_TTL_SECONDS - 60
    os.utime(stale_path, (old_mtime, old_mtime))

    img_el = lambda eid, fid, deleted=False: {
        "id": eid, "type": "image", "fileId": fid, "x": 0, "y": 0,
        "width": 10, "height": 10, "version": 2 if deleted else 1,
        "versionNonce": 2 if deleted else 1, "isDeleted": deleted,
    }
    store.save(
        "canvas",
        [img_el("i1", "f1"), img_el("i2", "f2")],
        files={
            "f1": {"id": "f1", "assetId": only_canvas_asset, "mimeType": "image/png"},
            "f2": {"id": "f2", "assetId": shared_asset, "mimeType": "image/png"},
        },
    )
    store.save(
        "other",
        [img_el("i2", "f2")],
        files={"f2": {"id": "f2", "assetId": shared_asset, "mimeType": "image/png"}},
    )

    # Delete both images from `canvas` and save.
    store.save("canvas", [img_el("i1", "f1", deleted=True), img_el("i2", "f2", deleted=True)])

    assert store.asset_path(only_canvas_asset) is None  # immediately GC'd
    assert store.asset_path(shared_asset) is not None  # still referenced by `other`
    assert store.asset_path(in_flight_asset) is not None  # fresh upload preserved
    assert store.asset_path(stale_orphan) is None  # expired abandoned upload swept


def test_rapid_identical_snapshots_do_not_collide(store):
    store.create("ui")
    first = store.save_snapshot("ui", TINY_PNG_BYTES, targets=["n1"], label="first")
    second = store.save_snapshot("ui", TINY_PNG_BYTES, targets=["n2"], label="second")

    assert first["id"] != second["id"]
    assert store.snapshot_path(first["id"]) is not None
    assert store.snapshot_path(second["id"]) is not None
    listed = store.list_snapshots("ui")
    assert {item["id"] for item in listed} == {first["id"], second["id"]}
    assert {item["label"] for item in listed} == {"first", "second"}


def test_markdown_card_diff_tracks_add_body_edit_and_removal(store):
    b0 = store.create("notes")
    card_v1 = {
        "id": "md1",
        "type": "embeddable",
        "x": 10,
        "y": 20,
        "width": 400,
        "height": 260,
        "link": "https://zrb-board.local/markdown",
        "customData": {"kind": "markdown", "title": "Spec", "markdown": "- [ ] Item 1"},
        "version": 1,
        "versionNonce": 1,
        "isDeleted": False,
    }
    b1, add_changes = store.save("notes", [card_v1], rev=b0.rev)
    assert any('+ markdown [md1] "Spec"' in c for c in add_changes)

    card_v2 = {
        **card_v1,
        "customData": {"kind": "markdown", "title": "Spec", "markdown": "- [x] Item 1"},
        "version": 2,
        "versionNonce": 2,
    }
    b2, edit_changes = store.save("notes", [card_v2], rev=b1.rev)
    assert any('~ edited markdown [md1] "Spec"' in c for c in edit_changes)

    card_deleted = {**card_v2, "isDeleted": True, "version": 3, "versionNonce": 3}
    _, del_changes = store.save("notes", [card_deleted], rev=b2.rev)
    assert any('- removed markdown [md1] "Spec"' in c for c in del_changes)


def test_save_reports_a_rename_as_a_change_and_an_event(store):
    # A rename moves the rev, so a consumer holding the old rev must be told what moved;
    # without a change line the event log skipped it and the delta came back empty.
    created = store.create("map", title="A map")

    saved, changes = store.save("map", created.elements, rev=created.rev, title="A better map")

    assert saved.title == "A better map"
    assert saved.rev != created.rev
    assert changes == ['~ renamed the board to "A better map"']
    events = store.events("map", since_rev=created.rev)
    assert events[-1]["rev"] == saved.rev
    assert events[-1]["changes"] == changes


def test_save_leaves_the_changes_alone_when_the_title_stays(store):
    created = store.create("plain", title="Plain")
    saved, changes = store.save("plain", created.elements, rev=created.rev, title="Plain")
    assert saved.rev == created.rev
    assert changes == []


def _measured_card(height=940):
    return {
        "id": "c1",
        "type": "embeddable",
        "x": 0,
        "y": 0,
        "width": 400,
        "height": 300,
        "version": 1,
        "versionNonce": 1,
        "isDeleted": False,
        "link": "https://zrb-board.local/markdown",
        "customData": {"kind": "markdown", "title": "T", "markdown": "x", "contentHeight": height},
    }


def test_save_keeps_the_browser_measured_content_height(store):
    store.create("m", title="M")
    board, _ = store.save("m", [_measured_card()], actor="user")
    assert board.elements[0]["customData"]["contentHeight"] == 940
    # A stale-rev merge (agent saved meanwhile) keeps the newer element whole.
    newer = _measured_card(1200)
    newer["version"] = 2
    merged, _ = store.save("m", [newer], rev="stale", actor="user")
    assert store.read("m").elements[0]["customData"]["contentHeight"] == 1200
    assert merged.elements[0]["customData"]["markdown"] == "x"
