"""The same nine tools, over MCP, answered by the functions zrb already registers.

The failure this guards against is a second hand-written copy of the tools drifting from
`board.tools`; nothing at import time would notice. So a tool call goes through a real MCP
session, and the reply has to come from `board.tools`' own request path.
"""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from board import mcp_server as mcp_module
from board import tools as tools_module
from mcp.shared.memory import create_connected_server_and_client_session

TOOL_NAMES = [
    "BoardState",
    "BoardMap",
    "BoardZoom",
    "BoardCreate",
    "BoardPatch",
    "BoardValidate",
    "BoardSnapshot",
    "BoardTransfer",
    "BoardRetireMarks",
]


def _drive(monkeypatch, reply, call_name=None, arguments=None):
    """List the tools, and optionally call one, over an in-memory MCP session.

    The board's HTTP calls are stubbed at `board.tools._request`, so a tool that answers is
    the one zrb registers and not a lookalike.
    """
    calls = []

    def _stub(method, path, payload=None):
        calls.append((method, path, payload))
        return "application/json", json.dumps(reply)

    monkeypatch.setattr(tools_module, "_request", _stub)

    async def go():
        async with create_connected_server_and_client_session(
            mcp_module.build()
        ) as session:
            listed = await session.list_tools()
            if call_name is None:
                return listed, None
            return listed, await session.call_tool(call_name, arguments or {})

    listed, result = asyncio.run(go())
    return listed, result, calls


def test_should_offer_the_eight_tools_and_nothing_else(monkeypatch):
    listed, _, _ = _drive(monkeypatch, {})
    assert [tool.name for tool in listed.tools] == TOOL_NAMES


def test_should_take_each_tools_own_signature(monkeypatch):
    listed, _, _ = _drive(monkeypatch, {})
    for tool in listed.tools:
        assert "purpose" in tool.inputSchema["properties"], tool.name


def test_should_answer_a_tool_call_from_board_tools(monkeypatch):
    reply = {"name": "arch", "title": "Architecture", "rev": "rev1"}
    _, result, calls = _drive(
        monkeypatch,
        reply,
        "BoardCreate",
        {"name": "arch", "title": "Architecture"},
    )
    assert result.isError is False
    said = result.content[0].text
    assert "Created board 'arch' (Architecture) at rev rev1." in said
    assert calls == [("POST", "/api/boards", {"name": "arch", "title": "Architecture"})]


def test_should_keep_its_own_stdout_clean():
    loaded = subprocess.run(
        [sys.executable, "-c", "import board.mcp_server"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert loaded.stdout == ""


def test_should_leave_the_name_mcp_to_the_sdk():
    """`import mcp` reaches the SDK even with this package's directory on `sys.path`.

    zrb's exec-by-path loader appended `.../src/board` to PYTHONPATH, so a module named
    `mcp` in that directory answered `import mcp` and the server imported itself instead
    of the SDK. The file is `mcp_server.py` for that reason, and this keeps it that way.
    """
    package_dir = Path(mcp_module.__file__).parent
    loaded = subprocess.run(
        [sys.executable, "-c", "import mcp; print(mcp.__file__)"],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONPATH": str(package_dir)},
    )
    assert Path(loaded.stdout.strip()).parent != package_dir
