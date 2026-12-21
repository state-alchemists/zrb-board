"""The board-authoring skill: the file ships in the package, and zrb's registry gets it.

The registry half needs zrb installed, which the board's own test environment does not
have; it skips there and runs wherever zrb is present (the pipx venv, a developer's
machine), which is also where the skill's behaviour actually matters.
"""

from pathlib import Path

import pytest

import board

SKILL_PATH = Path(board.__file__).with_name("skills") / "board-authoring" / "SKILL.md"


def _description(text: str) -> str:
    return next(
        line.split(":", 1)[1].strip()
        for line in text.splitlines()
        if line.startswith("description:")
    )


def test_the_skill_ships_with_the_package():
    assert SKILL_PATH.is_file(), f"no skill at {SKILL_PATH}"


def test_the_description_names_the_work_not_the_topic():
    """The description is the whole selection mechanism, so a stub selects nothing."""
    text = SKILL_PATH.read_text(encoding="utf-8")
    description = _description(text)
    for word in ("board", "frame", "card"):
        assert word in description.lower()
    assert len(description) > 80
    # Frontmatter is metadata: the body must not repeat it as prose.
    assert text.startswith("---\nname: board-authoring\n")


def test_the_package_registers_the_skill_from_its_own_init():
    source = (Path(board.__file__).with_name("zrb_init.py")).read_text(encoding="utf-8")
    assert "skill_registry.add_skill" in source
    assert '"board-authoring"' in source


def test_zrb_lists_the_skill_when_it_is_installed():
    pytest.importorskip("zrb")
    from zrb.llm.capabilities.skill.manager import skill_manager

    import board.zrb_init  # noqa: F401  -- registers the tools, the trigger and the skill

    skill = skill_manager.get_skill("board-authoring")
    assert skill is not None
    content = skill_manager.get_skill_content("board-authoring")
    assert content is not None
    assert _description(SKILL_PATH.read_text(encoding="utf-8")) == skill.description
    assert "# Authoring a board" in content
