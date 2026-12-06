"""`add_node`: create an auto-sized box, ellipse, diamond, sticky, or text node."""

from __future__ import annotations

from typing import Any

from board.scene.constants import DEFAULT_FONT_SIZE
from board.scene.editor import SceneEditor
from board.scene.elements import create_base_element, create_text_element, resolve_colors
from board.scene.errors import PatchError
from board.scene.geometry import create_unique_id
from board.scene.text import measure_text, wrap_text

_SHAPE_TYPES = ("rectangle", "ellipse", "diamond", "text")


def add_node(editor: SceneEditor, operation: dict[str, Any]) -> None:
    requested_id = operation.get("id")
    shape_name = str(operation.get("shape") or "rectangle").strip().lower()
    is_sticky = shape_name == "sticky"
    element_type = "rectangle" if is_sticky else shape_name
    if element_type not in _SHAPE_TYPES:
        raise PatchError(
            f"unsupported shape {shape_name!r}; use rectangle, ellipse, diamond, "
            "sticky, or text"
        )
    prefix = "s" if is_sticky else ("t" if element_type == "text" else "n")
    element_id = create_unique_id(requested_id, prefix, editor.taken)
    if requested_id:
        editor.aliases[str(requested_id)] = element_id

    raw_text = str(operation.get("text") or "").strip()
    font_size = int(
        operation.get("font_size") or (16 if is_sticky else DEFAULT_FONT_SIZE)
    )
    wrapped_text = (
        wrap_text(raw_text, max_chars=28 if is_sticky else 34) if raw_text else ""
    )
    text_width, text_height = (
        measure_text(wrapped_text, font_size) if wrapped_text else (80.0, 28.0)
    )
    frame_id = _resolve_frame_id(editor, operation)

    if element_type == "text":
        _add_text_node(
            editor,
            operation,
            element_id,
            frame_id,
            raw_text,
            wrapped_text,
            font_size,
            (text_width, text_height),
        )
        return
    _add_shape_node(
        editor,
        operation,
        element_id,
        frame_id,
        raw_text,
        wrapped_text,
        font_size,
        (text_width, text_height),
        element_type,
        is_sticky,
    )


def _resolve_frame_id(
    editor: SceneEditor, operation: dict[str, Any]
) -> str | None:
    frame_reference = operation.get("frame")
    frame_id = editor.resolve_id(frame_reference) if frame_reference else None
    placement = operation.get("place")
    if (
        not frame_id
        and isinstance(placement, str)
        and placement.strip().lower().startswith("inside:")
    ):
        frame_id = editor.resolve_id(placement.split(":", 1)[1].strip())
    if frame_id:
        frame = editor.require_active(frame_id)
        if frame.get("type") != "frame":
            raise PatchError(f"{frame_reference!r} is not a frame")
    return frame_id


def _add_text_node(
    editor: SceneEditor,
    operation: dict[str, Any],
    element_id: str,
    frame_id: str | None,
    raw_text: str,
    wrapped_text: str,
    font_size: int,
    text_size: tuple[float, float],
) -> None:
    stroke, _ = resolve_colors(operation.get("color"), default="transparent")
    width = float(operation.get("width") or text_size[0])
    height = float(operation.get("height") or text_size[1])
    x, y = editor.place_rectangle(
        width,
        height,
        x=operation.get("x"),
        y=operation.get("y"),
        place=operation.get("place"),
        frame_id=frame_id,
    )
    text_element = create_text_element(
        element_id,
        wrapped_text or "text",
        x,
        y,
        width,
        height,
        stroke=stroke,
        font_size=font_size,
        align="left",
        valign="top",
        container_id=None,
        frame_id=frame_id,
    )
    editor.add_element(text_element)
    editor.expand_frame_to_fit(frame_id, text_element)
    editor.summary.append(
        f'+ text [{element_id}] "{wrapped_text[:36]}" at ({round(x)},{round(y)})'
    )


def _add_shape_node(
    editor: SceneEditor,
    operation: dict[str, Any],
    element_id: str,
    frame_id: str | None,
    raw_text: str,
    wrapped_text: str,
    font_size: int,
    text_size: tuple[float, float],
    element_type: str,
    is_sticky: bool,
) -> None:
    default_color = "sticky" if is_sticky else "blue"
    stroke, background = resolve_colors(operation.get("color"), default=default_color)
    pad_x = 44.0 if element_type in ("diamond", "ellipse") else 32.0
    pad_y = 36.0 if element_type == "diamond" else 24.0
    min_width = 180.0 if is_sticky else 140.0
    min_height = 84.0 if is_sticky else 60.0
    width = float(operation.get("width") or max(min_width, text_size[0] + pad_x))
    height = float(operation.get("height") or max(min_height, text_size[1] + pad_y))
    x, y = editor.place_rectangle(
        width,
        height,
        x=operation.get("x"),
        y=operation.get("y"),
        place=operation.get("place"),
        frame_id=frame_id,
    )
    roundness = (
        {"type": 3}
        if element_type == "rectangle"
        else ({"type": 2} if element_type == "diamond" else None)
    )
    container = create_base_element(
        element_id,
        element_type,
        x,
        y,
        width,
        height,
        stroke=stroke,
        background=background,
        fill_style="solid",
        stroke_width=1 if is_sticky else 2,
        roughness=1,
        roundness=roundness,
        frame_id=frame_id,
    )
    if is_sticky:
        container["customData"] = {"role": "sticky"}
    editor.add_element(container)

    if wrapped_text:
        _add_bound_text(
            editor,
            container,
            wrapped_text,
            font_size,
            text_size,
            is_sticky,
        )
    editor.expand_frame_to_fit(frame_id, container)
    kind_label = "sticky" if is_sticky else element_type
    short_label = " ".join(raw_text.split())[:36]
    editor.summary.append(
        f'+ {kind_label} [{element_id}] "{short_label}" '
        f"at ({round(x)},{round(y)} {round(width)}x{round(height)})"
    )


def _add_bound_text(
    editor: SceneEditor,
    container: dict[str, Any],
    wrapped_text: str,
    font_size: int,
    text_size: tuple[float, float],
    is_sticky: bool,
) -> None:
    text_width, text_height = text_size
    text_id = create_unique_id(f"{container['id']}_text", "t", editor.taken)
    text_x = float(container["x"]) + (float(container["width"]) - text_width) / 2.0
    text_y = float(container["y"]) + (float(container["height"]) - text_height) / 2.0
    text_element = create_text_element(
        text_id,
        wrapped_text,
        text_x,
        text_y,
        text_width,
        text_height,
        stroke="#1e1e1e",
        font_size=font_size,
        align="left" if is_sticky else "center",
        valign="middle",
        container_id=str(container["id"]),
        frame_id=container.get("frameId"),
    )
    container["boundElements"].append({"id": text_id, "type": "text"})
    editor.add_element(text_element)
