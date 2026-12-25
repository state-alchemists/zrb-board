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
        tools.BoardTransfer,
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


def test_board_transfer_reports_copies_ids_dropped_arrows_and_revisions(wired_tools):
    wired_tools.BoardCreate("big")
    wired_tools.BoardCreate("small")
    wired_tools.BoardPatch(
        "big",
        ops=[
            {"op": "add_node", "id": "a", "text": "A"},
            {"op": "add_node", "id": "b", "text": "B", "place": "right_of:a"},
            {"op": "connect", "from": "a", "to": "b", "id": "ab"},
        ],
    )
    wired_tools.BoardPatch("small", ops=[{"op": "add_node", "id": "a", "text": "Taken"}])

    said = wired_tools.BoardTransfer("big", "small", "a, b", mode="move", purpose="split")
    assert said.startswith("Moved 3 element(s)")
    assert "a -> a-2" in said
    assert "big is now at rev" in said and "small is now at rev" in said

    dropped = wired_tools.BoardTransfer("small", "big", ["a-2"], purpose="back")
    assert "Copied 1 element(s)" in dropped
    assert "Dropped arrow ab is bound to" in dropped
    assert "small is unchanged at rev" in dropped


def test_patch_and_state_docs_point_at_the_authoring_skill():
    from board import tools

    assert "`board-authoring` skill" in tools.BoardPatch.__doc__
    assert "`board-authoring` skill" in tools.BoardState.__doc__


def test_tool_docs_stay_short_and_the_skill_holds_the_patch_rules():
    """Tool descriptions go with every model request; the detail lives in the skill."""
    from pathlib import Path

    from board import tools

    assert len(tools.BoardPatch.__doc__) < 1200
    for name in ("BoardPatch", "BoardValidate", "BoardTransfer"):
        assert "`board-authoring` skill" in getattr(tools, name).__doc__

    skill = (
        Path(tools.__file__).with_name("skills") / "board-authoring" / "SKILL.md"
    ).read_text(encoding="utf-8")
    for op in (
        "rename", "add_frame", "add_node", "add_note", "add_markdown", "add_board",
        "connect", "update", "delete", "layout", "add_diagram",
    ):
        assert f"`{op}`" in skill
        assert op in tools.BoardPatch.__doc__
