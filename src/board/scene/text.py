"""Text measurement and wrapping estimates used to size generated elements."""

from __future__ import annotations

import math
import textwrap

from board.scene.constants import DEFAULT_FONT_SIZE, LINE_HEIGHT


def estimate_markdown_size(title: str, markdown: str) -> tuple[float, float]:
    """Estimate a comfortable initial (width, height) for a Markdown card."""
    lines = markdown.splitlines() or [""]
    lowered = markdown.lower()
    has_mermaid = "```mermaid" in lowered
    has_table = any("|" in line and "---" in line for line in lines)
    longest_line = max((len(line) for line in lines), default=20)
    if title:
        longest_line = max(longest_line, len(title) + 6)

    width = min(640.0, max(360.0, longest_line * 7.6 + 56.0))
    if has_table:
        width = max(width, 460.0)
    if has_mermaid:
        width = max(width, 500.0)

    mermaid_count = lowered.count("```mermaid")
    height = 84.0 + len(lines) * 23.0 + mermaid_count * 210.0
    if has_table:
        height += 32.0
    height = min(560.0, max(200.0, height))
    return round(width, 1), round(height, 1)


def estimate_markdown_height(title: str, markdown: str, width: float) -> float:
    """Estimate the height a Markdown card's content needs at *width*, wrapping long lines."""
    lowered = markdown.lower()
    chars_per_line = max(8.0, (width - 56.0) / 7.6)
    rows = sum(
        max(1, math.ceil(len(line) / chars_per_line))
        for line in (markdown.splitlines() or [""])
    )
    height = 84.0 + rows * 23.0 + lowered.count("```mermaid") * 210.0
    if any("|" in line and "---" in line for line in markdown.splitlines()):
        height += 32.0
    if title and len(title) + 6 > chars_per_line:
        height += 23.0
    return round(height, 1)


def wrap_text(text: str, max_chars: int = 34) -> str:
    """Wrap long prose cleanly into lines while preserving intentional newlines."""
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        if not paragraph.strip():
            lines.append("")
            continue
        wrapped = textwrap.wrap(
            paragraph,
            width=max_chars,
            break_long_words=False,
            break_on_hyphens=False,
        )
        lines.extend(wrapped or [""])
    return "\n".join(lines)


def measure_text(text: str, font_size: int = DEFAULT_FONT_SIZE) -> tuple[float, float]:
    """Conservative bounding-box estimate so Excalidraw never clips generated text."""
    lines = text.splitlines() or [""]
    longest_line = max((len(line) for line in lines), default=1)
    char_width = font_size * 0.58
    width = max(48.0, longest_line * char_width + 12.0)
    height = max(font_size * LINE_HEIGHT, len(lines) * font_size * LINE_HEIGHT + 4.0)
    return round(width, 1), round(height, 1)
