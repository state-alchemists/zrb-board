"""The board's zrb side: registers seven spatial whiteboard tools and the nudge trigger.

    export ZRB_INIT_SCRIPTS="$ZRB_INIT_SCRIPTS:$(zrb-board init-path)"

The tools live in `board/tools.py` and the trigger in `board/nudge.py`; nothing in the
server imports this file, so `board.app` runs without zrb installed.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from zrb.builtin import llm_chat  # noqa: E402

from board.nudge import board_nudge  # noqa: E402
from board.tools import (  # noqa: E402
    BoardCreate,
    BoardMap,
    BoardPatch,
    BoardRetireMarks,
    BoardSnapshot,
    BoardState,
    BoardZoom,
)

try:
    from zrb.llm.capabilities.tool_call import auto_approve
except ImportError:  # zrb < 4.0 keeps the tool_call unit at the top of zrb.llm
    from zrb.llm.tool_call import auto_approve

for tool in (
    BoardState,
    BoardMap,
    BoardZoom,
    BoardCreate,
    BoardPatch,
    BoardSnapshot,
    BoardRetireMarks,
):
    llm_chat.append_tool(tool)
    llm_chat.prepend_tool_policy(auto_approve(tool.__name__))

llm_chat.append_trigger(board_nudge)
