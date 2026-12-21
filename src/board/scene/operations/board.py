"""`add_board`: create a card that names another board and opens it."""

from __future__ import annotations

import re
from typing import Any

from board.scene.constants import BOARD_EMBED_LINK
from board.scene.editor import SceneEditor
from board.scene.elements import create_base_element, resolve_colors
from board.scene.errors import PatchError
from board.scene.geometry import create_unique_id

# The store's own name rule. A name that fails it could never be opened, so it is
# refused while the card is being drawn rather than rendered later as a dead tile.
BOARD_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

DEFAULT_BOARD_CARD_WIDTH = 320.0
DEFAULT_BOARD_CARD_HEIGHT = 140.0


def add_board_card(editor: SceneEditor, operation: dict[str, Any]) -> None:
    """Draw a board card: a tile naming *board*, read as a door into that board.

    The target is not checked against the store here, because a scene has no store
    and because a card may name a board drawn after it. A missing target is the
    frontend's and the digest's problem, reported as a dead tile rather than a
    blank one.
    """
    requested_id = operation.get("id")
    element_id = create_unique_id(requested_id, "bd", editor.taken)
    if requested_id:
        editor.aliases[str(requested_id)] = element_id

    target = str(operation.get("board") or "").strip()
    if not target:
        raise PatchError(
            "add_board requires 'board', the name of the board the card points at"
        )
    if not BOARD_NAME_PATTERN.match(target):
        raise PatchError(
            f"add_board target {target!r} is not a board name: use letters, digits, "
            "dots, dashes and underscores starting with a letter or digit"
        )

    title = str(operation.get("title") or "").strip() or target
    width = round(float(operation.get("width") or DEFAULT_BOARD_CARD_WIDTH), 1)
    height = round(float(operation.get("height") or DEFAULT_BOARD_CARD_HEIGHT), 1)
    stroke, background = resolve_colors(
        str(operation.get("color") or "teal").strip().lower(), default="teal"
    )
    frame_id = _resolve_card_frame(editor, operation)
    x, y = editor.place_rectangle(
        width,
        height,
        x=operation.get("x"),
        y=operation.get("y"),
        place=operation.get("place"),
        frame_id=frame_id,
    )
    card = create_base_element(
        element_id,
        "embeddable",
        x,
        y,
        width,
        height,
        stroke=stroke,
        background=background,
        fill_style="solid",
        stroke_width=1,
        roughness=0,
        roundness={"type": 3},
        frame_id=frame_id,
    )
    card["link"] = BOARD_EMBED_LINK
    card["customData"] = {
        "kind": "board",
        "board": target,
        "title": title,
    }
    editor.add_element(card)
    editor.expand_frame_to_fit(frame_id, card)

    short_label = " ".join(title.split())[:36]
    editor.summary.append(
        f'+ board [{element_id}] "{short_label}" -> {target} '
        f"at ({round(x)},{round(y)} {round(width)}x{round(height)})"
    )


def _resolve_card_frame(
    editor: SceneEditor, operation: dict[str, Any]
) -> str | None:
    frame_reference = operation.get("frame")
    frame_id = editor.resolve_id(str(frame_reference)) if frame_reference else None
    if frame_id and frame_id not in editor.by_id:
        raise PatchError(f"frame {frame_reference!r} not found")
    return frame_id
