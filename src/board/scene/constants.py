"""Shared palette, spacing, and Excalidraw defaults."""

from __future__ import annotations

PALETTE: dict[str, tuple[str, str]] = {
    "blue": ("#1971c2", "#d0ebff"),
    "green": ("#2f9e44", "#d3f9d8"),
    "yellow": ("#e67700", "#fff3bf"),
    "sticky": ("#e67700", "#fff3bf"),
    "red": ("#e03131", "#ffe3e3"),
    "pink": ("#c2255c", "#ffdeeb"),
    "purple": ("#6741d9", "#e5dbff"),
    "orange": ("#e8590c", "#ffe8cc"),
    "teal": ("#0c8599", "#c5f6fa"),
    "gray": ("#495057", "#f1f3f5"),
    "white": ("#1e1e1e", "#ffffff"),
    "transparent": ("#1e1e1e", "transparent"),
    "none": ("#1e1e1e", "transparent"),
}

DEFAULT_GAP = 72
FRAME_PAD = 40
FRAME_HEADER_PAD = 48
# Clearance kept around a placed element, and how many rings of positions around the start
# the placement search tries before it gives up and warns.
PLACEMENT_PADDING = 16.0
PLACEMENT_RINGS = 12
DEFAULT_FONT_SIZE = 18
LABEL_FONT_SIZE = 15
LINE_HEIGHT = 1.25
DEFAULT_FONT_FAMILY = 5
MARKDOWN_EMBED_LINK = "https://zrb-board.local/markdown"
BOARD_EMBED_LINK = "https://zrb-board.local/board"
CONTENT_HEIGHT_KEY = "contentHeight"  # customData: browser-measured card content height
