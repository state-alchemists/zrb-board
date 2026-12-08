"""The board's zrb side: registers seven spatial whiteboard tools and the nudge trigger.

    export ZRB_INIT_MODULES="${ZRB_INIT_MODULES:+$ZRB_INIT_MODULES,}board.zrb_init"

A white-labeled zrb reads `<its prefix>_INIT_MODULES` (`_ZRB_ENV_PREFIX` names the prefix);
`zrb-board init-path` prints that line with the prefix in force.

The tools live in `board/tools.py` and the trigger in `board/nudge.py`; nothing in the
server imports this file, so `board.app` runs without zrb installed.
"""

from zrb.builtin import llm_chat

from board.nudge import board_nudge
from board.tools import (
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
