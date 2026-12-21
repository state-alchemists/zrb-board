"""The board's zrb side: registers seven spatial whiteboard tools, the nudge trigger, and the
board-authoring skill.

    export ZRB_INIT_MODULES="${ZRB_INIT_MODULES:+$ZRB_INIT_MODULES,}board.zrb_init"

A white-labeled zrb reads `<its prefix>_INIT_MODULES` (`_ZRB_ENV_PREFIX` names the prefix);
`zrb-board init-path` prints that line with the prefix in force.

The tools live in `board/tools.py`, the trigger in `board/nudge.py`, and the instructions in
`board/skills/board-authoring/SKILL.md`; nothing in the server imports this file, so
`board.app` runs without zrb installed.
"""

from pathlib import Path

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

try:  # zrb < 4.0 has no skill registry to register into
    from zrb.llm.capabilities.skill.manager import Skill
    from zrb.llm.capabilities.skill.registry import skill_registry
except ImportError:
    Skill = None
    skill_registry = None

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

# The skill's instructions live in the package and are registered from here, so they can
# never drift from the tools they describe. `Skill.path` is the markdown file: activation
# renders its directory and reads the body from it.
if Skill is not None and skill_registry is not None:
    _skill_path = Path(__file__).with_name("skills") / "board-authoring" / "SKILL.md"
    # The description is what the model matches on, and it belongs beside the
    # instructions rather than copied into this file -- a copy drifts. One line, by test.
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

llm_chat.append_trigger(board_nudge)
