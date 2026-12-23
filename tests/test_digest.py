from board import digest, scene
from conftest import TINY_PNG_DATA_URL


def test_build_map_is_compact_and_groups_frames_connections_and_sketches(store):
    store.create("sys", title="System Map")
    els, _ = scene.apply_patch(
        [],
        [
            {"op": "add_frame", "id": "f1", "title": "Core"},
            {"op": "add_node", "id": "api", "text": "API Gateway", "frame": "f1"},
            {"op": "add_node", "id": "db", "text": "Database", "frame": "f1", "place": "right_of:api"},
            {"op": "connect", "id": "e1", "from": "api", "to": "db", "label": "SQL"},
        ],
    )
    # Add a pasted image and two overlapping freehand strokes near the image.
    els.append(
        {
            "id": "img1",
            "type": "image",
            "fileId": "file1",
            "x": 600,
            "y": 100,
            "width": 300,
            "height": 200,
            "version": 1,
            "versionNonce": 1,
            "isDeleted": False,
        }
    )
    els.extend(
        [
            {
                "id": "s1",
                "type": "freedraw",
                "x": 620,
                "y": 120,
                "width": 40,
                "height": 40,
                "points": [[0, 0], [40, 40]],
                "version": 1,
                "versionNonce": 1,
                "isDeleted": False,
            },
            {
                "id": "s2",
                "type": "freedraw",
                "x": 635,
                "y": 135,
                "width": 30,
                "height": 30,
                "points": [[0, 0], [30, 30]],
                "version": 1,
                "versionNonce": 2,
                "isDeleted": False,
            },
        ]
    )
    board, _ = store.save(
        "sys",
        els,
        files={"file1": {"id": "file1", "mimeType": "image/png", "dataURL": TINY_PNG_DATA_URL}},
        actor="go",
    )

    text = digest.build_map(board, events=store.events("sys"))
    assert "# System Map (board: sys)" in text
    assert '### [f1] "Core"' in text
    assert '[api] rect "API Gateway"' in text
    assert '[e1] [api] --"SQL"--> [db]' in text
    assert "[img1] image" in text
    assert "overlaid: 2 stroke(s)" in text
    assert "[sketch_1] 2 stroke(s)" in text
    assert "near [img1]" in text
    # Huge token efficiency vs raw Excalidraw JSON
    raw_len = len((store.boards_dir / "sys.excalidraw").read_text(encoding="utf-8"))
    assert len(text) < raw_len / 4


def test_build_zoom_resolves_frame_element_neighbors_and_image_paths(store):
    store.create("zoomable", title="Zoom Test")
    els, _ = scene.apply_patch(
        [],
        [
            {"op": "add_frame", "id": "f1", "title": "Auth"},
            {"op": "add_node", "id": "a", "text": "Login Handler\nMulti-line detailed spec", "frame": "f1"},
            {"op": "add_node", "id": "b", "text": "Token Store", "place": "right_of:a"},
            {"op": "connect", "id": "e1", "from": "a", "to": "b", "label": "issues"},
        ],
    )
    els.append(
        {
            "id": "img1",
            "type": "image",
            "fileId": "file1",
            "x": 50,
            "y": 400,
            "width": 200,
            "height": 150,
            "version": 1,
            "versionNonce": 1,
            "isDeleted": False,
        }
    )
    board, _ = store.save(
        "zoomable",
        els,
        files={"file1": {"id": "file1", "mimeType": "image/png", "dataURL": TINY_PNG_DATA_URL}},
    )

    z_frame = digest.build_zoom(board, "f1", asset_path_of=store.asset_path)
    assert 'Zoom on frame [f1] "Auth"' in z_frame
    assert "Multi-line detailed spec" in z_frame
    assert "[b]" in z_frame  # connected neighbor included

    z_img = digest.build_zoom(board, "img1", asset_path_of=store.asset_path)
    assert "file=" in z_img
    assert ".png" in z_img

    z_box = digest.build_zoom(board, "0,350,300,250", asset_path_of=store.asset_path)
    assert "[img1]" in z_box

    z_missing = digest.build_zoom(board, "nope")
    assert "not found" in z_missing


def test_map_summarizes_markdown_cards_and_zoom_returns_full_markdown(store):
    store.create("specs", title="Specs Board")
    md_body = (
        "## Rollout Plan\n\n"
        "- [x] Design review\n"
        "- [ ] Ship to prod\n\n"
        "| Service | Owner |\n| --- | --- |\n| Auth | Core |\n\n"
        "```mermaid\nsequenceDiagram\n  Client->>API: POST /login\n```"
    )
    els, _ = scene.apply_patch(
        [],
        [
            {"op": "add_markdown", "id": "plan", "title": "Rollout", "markdown": md_body},
        ],
    )
    board, _ = store.save("specs", els, actor="agent")

    bmap = digest.build_map(board)
    assert "1 markdown card(s)" in bmap
    assert '[plan] markdown "Rollout"' in bmap
    assert "table" in bmap
    assert "mermaid" in bmap
    assert "checklist 1/2" in bmap
    # BoardMap stays compact and does NOT dump the full markdown body.
    assert "Client->>API: POST /login" not in bmap

    zoom = digest.build_zoom(board, "plan")
    assert '[plan] markdown "Rollout"' in zoom
    assert "~~~~markdown" in zoom
    assert "Client->>API: POST /login" in zoom
    assert "| Auth | Core |" in zoom


def _card_board(store, **custom):
    store.create("cards", title="Cards")
    els, _ = scene.apply_patch(
        [],
        [{"op": "add_markdown", "id": "c1", "title": "Plan", "markdown": "- a\n- b", "width": 400, "height": 560}],
    )
    els[0]["customData"].update(custom)
    store.save("cards", els, actor="user")
    return store.read("cards")


def test_markdown_card_reports_overflow_from_the_browser_measurement(store):
    board = _card_board(store, contentHeight=940)
    assert "[overflows: content 940 > card 560]" in digest.build_map(board)
    assert "[overflows: content 940 > card 560]" in digest.build_zoom(board, "c1")


def test_markdown_card_reports_fits_within_the_tolerance(store):
    board = _card_board(store, contentHeight=300)
    assert "[fits]" in digest.build_map(board)
    assert "[fits]" in digest.build_zoom(board, "c1")
    assert "overflows" not in digest.build_map(_card_board_at(store, 561))


def _card_board_at(store, content):
    board = store.read("cards")
    els = board.elements
    els[0]["customData"]["contentHeight"] = content
    els[0]["version"] += 1
    store.save("cards", els, actor="user")
    return store.read("cards")


def test_unmeasured_markdown_card_is_silent_in_map_and_flagged_in_zoom(store):
    board = _card_board(store)
    mapped = digest.build_map(board)
    assert "fits" not in mapped and "overflows" not in mapped and "unmeasured" not in mapped
    assert "[unmeasured]" in digest.build_zoom(board, "c1")


def _title_only_board(store, **custom):
    store.create("empty", title="Empty")
    els, _ = scene.apply_patch(
        [], [{"op": "add_markdown", "id": "t1", "title": "Only a title", "width": 400, "height": 300}]
    )
    els[0]["customData"].update(custom)
    store.save("empty", els, actor="user")
    return store.read("empty")


def test_title_only_markdown_card_unmeasured_keeps_empty_and_flags_zoom(store):
    board = _title_only_board(store)
    zoom = digest.build_zoom(board, "t1")
    assert "[unmeasured] (empty)" in zoom
    mapped = digest.build_map(board)
    assert "unmeasured" not in mapped and "overflows" not in mapped


def test_title_only_markdown_card_measured_shows_fit_note(store):
    board = _title_only_board(store, contentHeight=420)
    assert "[overflows: content 420 > card 300] (empty)" in digest.build_zoom(board, "t1")
    assert "[overflows: content 420 > card 300]" in digest.build_map(board)
    board = _title_only_board_fit(store)
    assert "[fits] (empty)" in digest.build_zoom(board, "t1")
    assert "[fits]" in digest.build_map(board)


def _title_only_board_fit(store):
    board = store.read("empty")
    els = board.elements
    els[0]["customData"]["contentHeight"] = 80
    els[0]["version"] += 1
    store.save("empty", els, actor="user")
    return store.read("empty")
