"""Where the board keeps its scenes, assets, and metadata, and how to point it elsewhere.

Nothing of yours lives in the checkout. A board home is one folder:

    <home>/boards     one `.excalidraw` JSON file per board — the truth
    <home>/assets     content-addressed pasted images (externalized from scene JSON)
    <home>/.board     nudge inbox, claim ledger, change log, and visual snapshots

<home> is `$ZRB_BOARD_HOME`, `~/.zrb/board` by default: the same shape as
zrb-avatar's `~/.zrb/avatar`. The `ZRB` prefix is read from `_ZRB_ENV_PREFIX`
so a white-labeled zrb points this at its own variables without a code change.

Every setting is `$<prefix>_BOARD_<NAME>`:

    HOME          the folder above; `~` is expanded
    BOARDS        the boards folder alone, instead of `<home>/boards`
    ASSETS        the externalized images folder alone, instead of `<home>/assets`
    META          the sidecar folder alone, instead of `<home>/.board`
    DOCS          legacy markdown folder (untouched by the canvas board)
    HOST          the address to bind — 127.0.0.1 by default, because this is a desk
    PORT          8765 by default
    NUDGE         `1` lets a canvas mark start a turn on its own; off by default
    NUDGE_EVERY   seconds between looks at the inbox, 5 by default
    NUDGE_SETTLE  seconds of no new marks before a turn starts, 10 by default
    COLLAPSE_BELOW  zoom under which a card draws only its title, 0.6 by default
"""

from __future__ import annotations

import os
from pathlib import Path

PREFIX_VAR = "_ZRB_ENV_PREFIX"
DEFAULT_PREFIX = "ZRB"
DEFAULT_HOME = "~/.zrb/board"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_NUDGE_EVERY = 5.0
DEFAULT_NUDGE_SETTLE = 10.0
DEFAULT_COLLAPSE_BELOW = 0.6
DEFAULT_AGENT_NAME = "agent"
DEFAULT_USER_NAME = "user"


def prefix() -> str:
    """The prefix zrb is running under: the bare `_ZRB_ENV_PREFIX`, else `ZRB`."""
    return os.getenv(PREFIX_VAR) or DEFAULT_PREFIX


def env_name(setting: str, env_prefix: str | None = None) -> str:
    """The variable that holds a board setting: `HOME` -> `ZRB_BOARD_HOME`."""
    return f"{env_prefix or prefix()}_BOARD_{setting}"


def env_get(setting: str, default: str = "", env_prefix: str | None = None) -> str:
    """A board setting's value, spelled with the prefix zrb is running under."""
    return os.getenv(env_name(setting, env_prefix), default)


def _folder(setting: str, fallback: Path) -> Path:
    wanted = env_get(setting).strip()
    return Path(os.path.expanduser(wanted)) if wanted else fallback


def home() -> Path:
    """The board's own folder, holding `boards/`, `assets/`, and `.board/`."""
    return Path(os.path.expanduser(env_get("HOME", DEFAULT_HOME)))


def boards_dir() -> Path:
    """Where `.excalidraw` board scenes are read and written."""
    return _folder("BOARDS", home() / "boards")


def assets_dir() -> Path:
    """Where pasted/uploaded images are stored by content hash."""
    return _folder("ASSETS", home() / "assets")


def docs_dir() -> Path:
    """Legacy markdown documents folder (preserved, never modified by canvas routes)."""
    return _folder("DOCS", home() / "docs")


def meta_dir() -> Path:
    """Where the nudge inbox, claim ledger, change log, and snapshots live."""
    return _folder("META", home() / ".board")


def snapshots_dir() -> Path:
    """Where composited visual snapshots exported for the agent live."""
    return meta_dir() / "snapshots"


def host() -> str:
    return env_get("HOST", DEFAULT_HOST)


def port() -> int:
    return int(env_get("PORT", str(DEFAULT_PORT)))


def agent_name() -> str:
    """Display/author name for the agent (`ZRB_BOARD_AGENT_NAME` or `BOARD_AUTHOR`, default 'agent')."""
    return (
        env_get("AGENT_NAME").strip()
        or os.getenv("BOARD_AUTHOR", "").strip()
        or DEFAULT_AGENT_NAME
    )


def user_name() -> str:
    """Display/author name for the human (`ZRB_BOARD_USER_NAME`, default 'user')."""
    return env_get("USER_NAME").strip() or DEFAULT_USER_NAME


def nudge_enabled() -> bool:
    """Whether a mark may start a turn. Off unless `..._BOARD_NUDGE` says otherwise."""
    return env_get("NUDGE").strip().lower() in ("1", "true", "yes", "on")


def nudge_every() -> float:
    """How long to wait between looks at the inbox, in seconds."""
    said = env_get("NUDGE_EVERY").strip()
    try:
        return float(said) if said else DEFAULT_NUDGE_EVERY
    except ValueError:
        return DEFAULT_NUDGE_EVERY


def nudge_settle() -> float:
    """How long marking has to have stopped before a turn starts, in seconds."""
    said = env_get("NUDGE_SETTLE").strip()
    try:
        return float(said) if said else DEFAULT_NUDGE_SETTLE
    except ValueError:
        return DEFAULT_NUDGE_SETTLE


def collapse_below() -> float:
    """The zoom under which a card draws only its title.

    A zoom is between 0 and 1, so a value outside that is a typo: it falls back
    to the default rather than leaving every card blank or every body drawn.
    """
    said = env_get("COLLAPSE_BELOW").strip()
    try:
        value = float(said) if said else DEFAULT_COLLAPSE_BELOW
    except ValueError:
        return DEFAULT_COLLAPSE_BELOW
    return value if 0 < value <= 1 else DEFAULT_COLLAPSE_BELOW


def url() -> str:
    """Where the board is *reached*, from the address it *binds*."""
    address = host().strip() or DEFAULT_HOST
    if address in ("0.0.0.0", "::"):
        address = "127.0.0.1"
    elif ":" in address and not address.startswith("["):
        address = f"[{address}]"
    return f"http://{address}:{port()}"
