from conftest import TINY_PNG_BYTES, TINY_PNG_DATA_URL


def test_board_crud_and_patch_flow(client, monkeypatch):
    monkeypatch.setenv("ZRB_BOARD_AGENT_NAME", "Atlas")
    cfg = client.get("/api/config").json()
    assert cfg["agentName"] == "Atlas"
    assert cfg["userName"] == "user"
    assert cfg["collapseBelow"] == 0.6

    assert client.get("/api/boards").json() == {"boards": []}

    created = client.post("/api/boards", json={"name": "arch", "title": "Architecture"})
    assert created.status_code == 201
    rev0 = created.json()["rev"]

    # Duplicate creation is refused with 409.
    assert client.post("/api/boards", json={"name": "arch"}).status_code == 409
    assert client.post("/api/boards", json={"name": "../bad"}).status_code == 422

    # Patch via semantic ops.
    patched = client.post(
        "/api/boards/arch/patch",
        json={
            "ops": [
                {"op": "add_frame", "id": "f1", "title": "Backend"},
                {"op": "add_node", "id": "api", "text": "FastAPI", "frame": "f1"},
                {"op": "add_node", "id": "db", "text": "SQLite", "frame": "f1", "place": "right_of:api"},
                {"op": "connect", "from": "api", "to": "db", "label": "reads"},
            ],
            "rev": rev0,
            "actor": "tara",
        },
    )
    assert patched.status_code == 200
    rev1 = patched.json()["rev"]
    assert rev1 != rev0

    # Stale strict rev on patch returns 409.
    stale = client.post(
        "/api/boards/arch/patch",
        json={"ops": [{"op": "add_node", "text": "x"}], "rev": rev0},
    )
    assert stale.status_code == 409

    # Map & zoom endpoints return compact text digests.
    map_res = client.get("/api/boards/arch/map.md")
    assert map_res.status_code == 200
    assert "FastAPI" in map_res.text
    assert '--"reads"-->' in map_res.text

    zoom_res = client.get("/api/boards/arch/zoom.md", params={"target": "f1"})
    assert zoom_res.status_code == 200
    assert "SQLite" in zoom_res.text

    # Delete cleans up.
    assert client.delete("/api/boards/arch").status_code == 200
    assert client.get("/api/boards/arch").status_code == 404


def test_assets_snapshots_and_structured_inbox(client):
    client.post("/api/boards", json={"name": "ui", "title": "UI Review"})

    # Upload pasted image asset; SVG uploads are refused and responses carry nosniff.
    svg = client.post(
        "/api/assets",
        json={"dataURL": "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4="},
    )
    assert svg.status_code == 422

    asset = client.post("/api/assets", json={"dataURL": TINY_PNG_DATA_URL})
    assert asset.status_code == 201
    asset_id = asset.json()["assetId"]
    fetched = client.get(f"/api/assets/{asset_id}")
    assert fetched.status_code == 200
    assert fetched.headers.get("x-content-type-options") == "nosniff"
    assert fetched.content == TINY_PNG_BYTES

    # Snapshot upload for a nonexistent board returns 404.
    missing_snap = client.post(
        "/api/snapshots",
        json={"board": "ghost", "dataURL": TINY_PNG_DATA_URL},
    )
    assert missing_snap.status_code == 404

    # Save board referencing that asset via PUT.
    put = client.put(
        "/api/boards/ui",
        json={
            "elements": [
                {
                    "id": "img1",
                    "type": "image",
                    "fileId": "f_img",
                    "x": 10,
                    "y": 10,
                    "width": 100,
                    "height": 100,
                    "version": 1,
                    "versionNonce": 1,
                    "isDeleted": False,
                }
            ],
            "files": {"f_img": {"id": "f_img", "assetId": asset_id, "mimeType": "image/png"}},
        },
    )
    assert put.status_code == 200

    # Upload composited visual snapshot.
    snap = client.post(
        "/api/snapshots",
        json={"board": "ui", "dataURL": TINY_PNG_DATA_URL, "targets": ["img1"], "label": "circled"},
    )
    assert snap.status_code == 201
    snap_path = snap.json()["path"]
    assert client.get(snap.json()["url"]).content == TINY_PNG_BYTES

    # Visuals endpoint lists both snapshot and pasted image path.
    vis = client.get("/api/boards/ui/visuals").json()
    assert len(vis["snapshots"]) == 1
    assert len(vis["images"]) == 1
    assert vis["images"][0]["element_id"] == "img1"

    # Structured canvas nudge lands in inbox cleanly.
    nudge_res = client.post(
        "/api/inbox",
        json={
            "board": "ui",
            "targets": ["img1"],
            "snapshot": snap_path,
            "message": "Fix header spacing",
        },
    )
    assert nudge_res.status_code == 201
    inbox = client.get("/api/inbox").text
    assert "board: ui" in inbox
    assert "[targets: img1]" in inbox
    assert f"[snapshot: {snap_path}]" in inbox
    assert "Fix header spacing" in inbox

    # SPA routes serve the built Excalidraw index page.
    assert client.get("/").status_code == 200
    assert client.get("/b/ui").status_code == 200


def test_patch_renames_a_board_beside_its_elements(client):
    created = client.post("/api/boards", json={"name": "map", "title": "A map"}).json()

    patched = client.post(
        "/api/boards/map/patch",
        json={
            "ops": [
                {"op": "add_node", "id": "n1", "text": "Gateway"},
                {"op": "rename", "title": "Where each piece lives"},
            ],
            "actor": "tara",
        },
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["applied"][0] == "renamed the board to 'Where each piece lives'"

    board = client.get("/api/boards/map").json()
    assert board["title"] == "Where each piece lives"
    assert [e["id"] for e in board["elements"] if e["type"] == "rectangle"] == ["n1"]
    assert board["rev"] == body["rev"] != created["rev"]

    # A rename on its own is a whole patch: the elements stay as they were.
    renamed_only = client.post(
        "/api/boards/map/patch", json={"ops": [{"op": "rename", "title": "Still a map"}]}
    )
    assert renamed_only.status_code == 200
    assert client.get("/api/boards/map").json()["title"] == "Still a map"
    assert len(client.get("/api/boards/map").json()["elements"]) == len(board["elements"])

    # A blank title is refused before anything is written.
    refused = client.post(
        "/api/boards/map/patch", json={"ops": [{"op": "rename", "title": "  "}]}
    )
    assert refused.status_code == 422
    assert client.get("/api/boards/map").json()["title"] == "Still a map"

    # An empty patch is still refused: splitting a rename out must not turn it into a no-op.
    assert client.post("/api/boards/map/patch", json={"ops": []}).status_code == 422


def test_search_reads_card_text_and_the_summary_carries_the_canvas_colour(client):
    rev0 = client.post("/api/boards", json={"name": "umg", "title": "Goodbye UMG"}).json()["rev"]
    client.post(
        "/api/boards/umg/patch",
        json={
            "ops": [
                {"op": "add_frame", "id": "f1", "title": "Wire formats"},
                {
                    "op": "add_markdown",
                    "id": "wire",
                    "title": "The payload",
                    "markdown": "The adaptor serializes the whole map.",
                    "frame": "f1",
                },
            ],
            "rev": rev0,
        },
    )

    summary = client.get("/api/boards").json()["boards"][0]
    assert summary["background"] == "#ffffff"

    # One character is not a search: it would match almost everything.
    assert client.get("/api/search", params={"q": "a"}).json()["matches"] == []

    body = client.get("/api/search", params={"q": "serializes"}).json()["matches"]
    assert [m["name"] for m in body] == ["umg"]
    assert body[0]["hits"] >= 1

    # A title, a frame name and a card title all count too.
    for needle in ("goodbye", "wire format", "the payload"):
        names = [m["name"] for m in client.get("/api/search", params={"q": needle}).json()["matches"]]
        assert names == ["umg"], needle

    assert client.get("/api/search", params={"q": "zzzz"}).json()["matches"] == []
