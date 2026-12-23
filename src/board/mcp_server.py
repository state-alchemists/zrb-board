"""The board's nine tools as an MCP server, for an agent that is not zrb.

The tool list stays single: these are `board.tools`' functions, and FastMCP derives each
tool's schema from the signature and docstring, which already carry `purpose`. What is
registered here is only the transport.
"""

from mcp.server.fastmcp import FastMCP

from board.tools import (
    BoardCreate,
    BoardMap,
    BoardPatch,
    BoardRetireMarks,
    BoardSnapshot,
    BoardState,
    BoardValidate,
    BoardTransfer,
    BoardZoom,
)


def build() -> FastMCP:
    """An MCP server carrying the nine tools, ready to run on stdio or mount as HTTP."""
    server = FastMCP("zrb-board", mount_path="/mcp", streamable_http_path="/")
    for tool in (
        BoardState,
        BoardMap,
        BoardZoom,
        BoardCreate,
        BoardPatch,
        BoardValidate,
        BoardSnapshot,
        BoardTransfer,
        BoardRetireMarks,
    ):
        server.add_tool(tool)
    return server
