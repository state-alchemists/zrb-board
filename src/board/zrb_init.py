"""The board's zrb side: registers nine spatial whiteboard tools, the nudge trigger, the
board-authoring skill, and the `zrb board` commands.

    export ZRB_INIT_MODULES="${ZRB_INIT_MODULES:+$ZRB_INIT_MODULES,}board.zrb_init"

A white-labeled zrb reads `<its prefix>_INIT_MODULES` (`_ZRB_ENV_PREFIX` names the prefix);
`zrb-board init-path` prints that line with the prefix in force.

The tools live in `board/tools.py`, the trigger in `board/nudge.py`, the commands in
`board/tasks.py`, and the instructions in `board/skills/board-authoring/SKILL.md`; nothing
in the server imports this file, so `board.app` runs without zrb installed.
"""

from pathlib import Path

from zrb.plugin import require_plugin_api

require_plugin_api(1, 0, plugin="zrb-board")

from zrb.plugin import Skill, auto_approve, on_chat, skill_registry  # noqa: E402

import board.tasks  # noqa: E402,F401 -- registers the `zrb board` commands
from board.nudge import board_nudge  # noqa: E402
from board.tools import (  # noqa: E402
    BoardCreate,
    BoardMap,
    BoardPatch,
    BoardRetireMarks,
    BoardSnapshot,
    BoardState,
    BoardTransfer,
    BoardValidate,
    BoardZoom,
)

TOOLS = (
    BoardState,
    BoardMap,
    BoardZoom,
    BoardCreate,
    BoardPatch,
    BoardValidate,
    BoardSnapshot,
    BoardTransfer,
    BoardRetireMarks,
)


def register_chat_units(task) -> None:
    """Give the chat the nine tools, their approvals, and the nudge trigger.

    Each tool is approved by name: the board is the agent's own workspace, and a prompt per
    call would ask the same question about every card.
    """
    for tool in TOOLS:
        task.append_tool(tool)
        task.prepend_tool_policy(auto_approve(tool.__name__))
    task.append_trigger(board_nudge)


on_chat(register_chat_units)

# The skill ships in this package, so its instructions cannot drift from these tools.
_skill_path = Path(__file__).with_name("skills") / "board-authoring" / "SKILL.md"
_skill_description = next(
    line.split(":", 1)[1].strip()
    for line in _skill_path.read_text(encoding="utf-8").splitlines()
    if line.startswith("description:")
)
skill_registry.add_skill(
    Skill(
        name="board-authoring",
        path=str(_skill_path),
        description=_skill_description,
    )
)
