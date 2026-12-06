"""`add_markdown`: create a rich Markdown card on the canvas."""

from __future__ import annotations

from typing import Any

from board.scene.constants import MARKDOWN_EMBED_LINK
from board.scene.editor import SceneEditor
from board.scene.elements import create_base_element, resolve_colors
from board.scene.errors import PatchError
from board.scene.geometry import create_unique_id
from board.scene.text import estimate_markdown_size


def add_markdown_card(editor: SceneEditor, operation: dict[str, Any]) -> None:
    requested_id = operation.get("id")
    element_id = create_unique_id(requested_id, "md", editor.taken)
    if requested_id:
        editor.aliases[str(requested_id)] = element_id

    raw_markdown = operation.get("markdown")
    if raw_markdown is None:
        raw_markdown = (
            operation.get("content")
            if "content" in operation
            else operation.get("text", "")
        )
    markdown = str(raw_markdown or "").strip("\n")
    title = str(operation.get("title") or "").strip()
    if not title and not markdown:
        raise PatchError("add_markdown requires 'markdown' (or 'title')")

    frame_id = _resolve_card_frame(editor, operation)
    width, height = _measure_card(operation, title, markdown)
    stroke, background = _resolve_card_colors(operation)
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
    card["link"] = MARKDOWN_EMBED_LINK
    card["customData"] = {
        "kind": "markdown",
        "title": title,
        "markdown": markdown,
    }
    editor.add_element(card)
    editor.expand_frame_to_fit(frame_id, card)

    label = title or (
        markdown.splitlines()[0].lstrip("# ").strip() if markdown else element_id
    )
    short_label = " ".join(label.split())[:36]
    editor.summary.append(
        f'+ markdown [{element_id}] "{short_label}" '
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


def _measure_card(
    operation: dict[str, Any], title: str, markdown: str
) -> tuple[float, float]:
    estimated_width, estimated_height = estimate_markdown_size(title, markdown)
    width = round(max(180.0, float(operation.get("width") or estimated_width)), 1)
    height = round(max(120.0, float(operation.get("height") or estimated_height)), 1)
    return width, height


def _resolve_card_colors(operation: dict[str, Any]) -> tuple[str, str]:
    color_name = str(operation.get("color") or "white").strip().lower()
    stroke, background = resolve_colors(color_name, default="white")
    if color_name == "white":
        stroke = "#ced4da"
    return stroke, background
