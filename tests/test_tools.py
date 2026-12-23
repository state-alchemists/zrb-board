"""Agent tools: end-to-end against a TestClient-backed transport + pydantic-ai schema check."""

import json

import pytest
from pydantic_ai import Tool

from board import tools
from conftest import TINY_PNG_DATA_URL


@pytest.fixture
def wired_tools(client, monkeypatch):
    """Route `board.tools._request` directly into FastAPI's TestClient."""

    def fake_request(method, path, payload=None):
        res = client.request(method, path, json=payload)
        if res.status_code >= 400:
            detail = res.text
            try:
                parsed = res.json()
            except Exception:
                parsed = None
            if res.status_code == 409 and isinstance(parsed, dict) and "rev" in parsed:
                raise tools.BoardConflict(parsed)
            if isinstance(parsed, dict) and isinstance(parsed.get("detail"), str):
                detail = parsed["detail"]
            raise RuntimeError(
                f"[SYSTEM SUGGESTION] the board answered {method} {path} with HTTP "
                f"{res.status_code}: {detail}"
            )
        return res.headers.get("content-type", "text/plain"), res.text

    monkeypatch.setattr(tools, "_request", fake_request)
    return tools


def test_all_eight_tools_validate_with_pydantic_ai_including_purpose():
    all_tools = (
        tools.BoardState,
        tools.BoardMap,
        tools.BoardZoom,
        tools.BoardCreate,
        tools.BoardPatch,
        tools.BoardValidate,
        tools.BoardSnapshot,
        tools.BoardRetireMarks,
    )
    for fn in all_tools:
        schema = Tool(fn).function_schema.json_schema
        assert "purpose" in schema["properties"], f"{fn.__name__} missing purpose arg"


def test_end_to_end_agent_workflow(wired_tools, client):
    assert "(no canvas boards yet" in wired_tools.BoardState(purpose="check workspace")

    created = wired_tools.BoardCreate("design", title="System Design", purpose="start board")
    assert "Created board 'design'" in created

    patched = wired_tools.BoardPatch(
        "design",
        ops=[
            {"op": "add_frame", "id": "f1", "title": "API Layer"},
            {"op": "add_node", "id": "gw", "text": "Gateway", "frame": "f1"},
            {"op": "add_node", "id": "auth", "text": "Auth", "frame": "f1", "place": "right_of:gw"},
            {"op": "connect", "from": "gw", "to": "auth", "label": "verifies"},
            {"op": "add_note", "target": "auth", "text": "Cache JWKS keys"},
        ],
        purpose="sketch architecture",
    )
    assert "Patched design -> rev" in patched

    # Accepts JSON-encoded ops string gracefully too.
    again = wired_tools.BoardPatch(
        "design",
        ops=json.dumps([{"op": "layout", "frame": "f1", "direction": "LR"}]),
        purpose="tidy layout",
    )
    assert "laid out frame [f1]" in again

    board_map = wired_tools.BoardMap("design", purpose="overview")
    assert "API Layer" in board_map
    assert "Gateway" in board_map
    assert '--"verifies"-->' in board_map

    zoomed = wired_tools.BoardZoom("design", "f1", purpose="inspect auth")
    assert "Cache JWKS keys" in zoomed

    # Upload a snapshot & nudge, then verify BoardSnapshot + BoardState + BoardRetireMarks.
    snap = client.post(
        "/api/snapshots",
        json={"board": "design", "dataURL": TINY_PNG_DATA_URL, "targets": ["auth"]},
    ).json()
    client.post(
        "/api/inbox",
        json={"board": "design", "targets": ["auth"], "snapshot": snap["path"], "message": "ok?"},
    )

    visuals = wired_tools.BoardSnapshot("design", target="auth", purpose="find png")
    assert snap["path"] in visuals

    state = wired_tools.BoardState(purpose="check marks")
    assert "design" in state
    assert "frames: API Layer" in state

    retired = wired_tools.BoardRetireMarks(purpose="done")
    assert "Retired 1 mark" in retired


def test_board_patch_renames_the_board(wired_tools):
    wired_tools.BoardCreate("atlas", title="Atlas")

    renamed = wired_tools.BoardPatch(
        "atlas",
        ops=[{"op": "rename", "title": "Atlas, renamed"}],
        purpose="retitle the board",
    )
    assert "renamed the board to 'Atlas, renamed'" in renamed
    assert "atlas — Atlas, renamed" in wired_tools.BoardState()
