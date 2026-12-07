"""Build and patch standard Excalidraw scenes from concise semantic operations.

The public surface is intentionally small: callers validate errors with `PatchError`,
detect Markdown cards with `is_markdown_card`, and apply one atomic batch of operations
with `apply_patch`.
"""

from __future__ import annotations

from board.scene.constants import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    DEFAULT_GAP,
    FRAME_HEADER_PAD,
    FRAME_PAD,
    LABEL_FONT_SIZE,
    LINE_HEIGHT,
    MARKDOWN_EMBED_LINK,
    PALETTE,
)
from board.scene.elements import is_markdown_card
from board.scene.errors import PatchError
from board.scene.patch import TITLE_OP, apply_patch, split_title_operation

__all__ = [
    "DEFAULT_FONT_FAMILY",
    "DEFAULT_FONT_SIZE",
    "DEFAULT_GAP",
    "FRAME_HEADER_PAD",
    "FRAME_PAD",
    "LABEL_FONT_SIZE",
    "LINE_HEIGHT",
    "MARKDOWN_EMBED_LINK",
    "PALETTE",
    "PatchError",
    "TITLE_OP",
    "apply_patch",
    "is_markdown_card",
    "split_title_operation",
]
