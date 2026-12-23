"""`update`: edit text, markdown, title, color, shape, frame, size, or position."""

from __future__ import annotations

from typing import Any

from board.scene.constants import (
    BOARD_EMBED_LINK,
    CONTENT_HEIGHT_KEY,
    DEFAULT_FONT_SIZE,
    MARKDOWN_EMBED_LINK,
)
from board.scene.editor import SceneEditor
from board.scene.elements import (
    bump_element,
    create_text_element,
    is_board_card,
    is_markdown_card,
    resolve_colors,
)
from board.scene.errors import PatchError
from board.scene.geometry import Bounds, create_unique_id, measure_bounds
from board.scene.operations.board import BOARD_NAME_PATTERN
from board.scene.text import measure_text, wrap_text


def update_element(editor: SceneEditor, operation: dict[str, Any]) -> None:
    reference = operation.get("id")
    if not reference:
        raise PatchError("update requires 'id'")
    element = editor.require_active(str(reference))
    element_id = str(element["id"])
    is_markdown = is_markdown_card(element)
    is_board = is_board_card(element)
    old_bounds = measure_bounds(element)

    _update_content(element, operation, is_markdown, is_board)
    _update_color(element, operation)
    _update_shape(element, operation, is_markdown or is_board)
    _update_frame_membership(editor, element, operation)
    _update_text(
        editor, element, operation, is_markdown or is_board, element_id
    )
    _update_size(element, operation)
    _move_element(editor, element, operation)
    _refresh_dependents(editor, element, element_id, old_bounds)
    editor.summary.append(f"~ updated [{element_id}]")


def _update_content(
    element: dict[str, Any],
    operation: dict[str, Any],
    is_markdown: bool,
    is_board: bool,
) -> None:
    if is_markdown:
        custom_data = dict(element.get("customData") or {})
        custom_data["kind"] = "markdown"
        before = custom_data.get("markdown")
        if "title" in operation and operation["title"] is not None:
            custom_data["title"] = str(operation["title"]).strip()
        if "markdown" in operation and operation["markdown"] is not None:
            custom_data["markdown"] = str(operation["markdown"])
        elif "content" in operation and operation["content"] is not None:
            custom_data["markdown"] = str(operation["content"])
        elif "text" in operation and operation["text"] is not None:
            custom_data["markdown"] = str(operation["text"])
        if custom_data.get("markdown") != before:
            # The browser measured the old text; it re-measures the new one.
            custom_data.pop(CONTENT_HEIGHT_KEY, None)
        element["customData"] = custom_data
        if not element.get("link"):
            element["link"] = MARKDOWN_EMBED_LINK
    elif is_board:
        custom_data = dict(element.get("customData") or {})
        custom_data["kind"] = "board"
        if "title" in operation and operation["title"] is not None:
            custom_data["title"] = str(operation["title"]).strip()
        if "board" in operation and operation["board"] is not None:
            target = str(operation["board"]).strip()
            if not BOARD_NAME_PATTERN.match(target):
                raise PatchError(
                    f"update target {target!r} is not a board name: use letters, "
                    "digits, dots, dashes and underscores starting with a letter "
                    "or digit"
                )
            custom_data["board"] = target
        element["customData"] = custom_data
        if not element.get("link"):
            element["link"] = BOARD_EMBED_LINK
    elif "title" in operation and element.get("type") == "frame":
        element["name"] = str(operation["title"]).strip()


def _update_color(element: dict[str, Any], operation: dict[str, Any]) -> None:
    if "color" not in operation or not operation["color"]:
        return
    stroke, background = resolve_colors(str(operation["color"]))
    element["strokeColor"] = stroke
    if element.get("type") not in ("arrow", "line", "text", "frame"):
        element["backgroundColor"] = background


def _update_shape(
    element: dict[str, Any], operation: dict[str, Any], is_markdown: bool
) -> None:
    if "shape" not in operation or not operation["shape"] or is_markdown:
        return
    shape = str(operation["shape"]).strip().lower()
    if shape not in ("rectangle", "ellipse", "diamond"):
        return
    element["type"] = shape
    element["roundness"] = (
        {"type": 3}
        if shape == "rectangle"
        else ({"type": 2} if shape == "diamond" else None)
    )


def _update_frame_membership(
    editor: SceneEditor, element: dict[str, Any], operation: dict[str, Any]
) -> None:
    if "frame" not in operation:
        return
    frame_reference = operation["frame"]
    if frame_reference in (None, "", "none"):
        element["frameId"] = None
        return
    target_frame = editor.require_active(str(frame_reference))
    element["frameId"] = str(target_frame["id"])


def _update_text(
    editor: SceneEditor,
    element: dict[str, Any],
    operation: dict[str, Any],
    is_markdown: bool,
    element_id: str,
) -> None:
    if "text" not in operation or operation["text"] is None or is_markdown:
        return
    new_text = str(operation["text"]).strip()
    if element.get("type") == "frame":
        element["name"] = new_text
        return
    if element.get("type") == "text":
        _update_standalone_text(element, new_text)
        return
    _update_container_text(editor, element, new_text, element_id)


def _update_standalone_text(element: dict[str, Any], new_text: str) -> None:
    wrapped_text = wrap_text(new_text)
    font_size = int(element.get("fontSize") or DEFAULT_FONT_SIZE)
    width, height = measure_text(wrapped_text, font_size)
    element["text"] = wrapped_text
    element["originalText"] = wrapped_text
    element["width"] = width
    element["height"] = height


def _update_container_text(
    editor: SceneEditor,
    container: dict[str, Any],
    new_text: str,
    element_id: str,
) -> None:
    wrapped_text = wrap_text(new_text)
    child = editor.find_bound_text(container)
    old_center = (
        (
            float(child["x"]) + float(child["width"]) / 2.0,
            float(child["y"]) + float(child["height"]) / 2.0,
        )
        if child
        else None
    )
    font_size = int((child or {}).get("fontSize") or DEFAULT_FONT_SIZE)
    text_width, text_height = measure_text(wrapped_text, font_size)
    if child is None:
        child = _create_bound_text(
            editor,
            container,
            element_id,
            wrapped_text,
            font_size,
            text_width,
            text_height,
        )
    else:
        child["text"] = wrapped_text
        child["originalText"] = wrapped_text
        child["width"] = text_width
        child["height"] = text_height

    if container.get("type") != "arrow":
        container["width"] = round(max(float(container["width"]), text_width + 32.0), 1)
        container["height"] = round(
            max(float(container["height"]), text_height + 24.0), 1
        )
        editor.center_text_in(container, child)
    else:
        editor.place_arrow_label(container, child, old_center)


def _create_bound_text(
    editor: SceneEditor,
    container: dict[str, Any],
    element_id: str,
    wrapped_text: str,
    font_size: int,
    text_width: float,
    text_height: float,
) -> dict[str, Any]:
    text_id = create_unique_id(f"{element_id}_text", "t", editor.taken)
    child = create_text_element(
        text_id,
        wrapped_text,
        float(container["x"]),
        float(container["y"]),
        text_width,
        text_height,
        container_id=element_id,
        frame_id=container.get("frameId"),
    )
    container["boundElements"] = [
        *(container.get("boundElements") or []),
        {"id": text_id, "type": "text"},
    ]
    editor.add_element(child)
    return child


def _update_size(element: dict[str, Any], operation: dict[str, Any]) -> None:
    if "width" in operation and operation["width"] is not None:
        new_width = round(float(operation["width"]), 1)
        if new_width != element.get("width") and isinstance(
            element.get("customData"), dict
        ):
            # Text reflows at a new width, so the measured height is stale.
            element["customData"].pop(CONTENT_HEIGHT_KEY, None)
        element["width"] = new_width
    if "height" in operation and operation["height"] is not None:
        element["height"] = round(float(operation["height"]), 1)


def _move_element(
    editor: SceneEditor, element: dict[str, Any], operation: dict[str, Any]
) -> None:
    if not any(key in operation for key in ("place", "x", "y")):
        return
    old_x, old_y = float(element["x"]), float(element["y"])
    x = (
        operation.get("x")
        if "x" in operation
        else (None if "place" in operation else old_x)
    )
    y = (
        operation.get("y")
        if "y" in operation
        else (None if "place" in operation else old_y)
    )
    new_x, new_y = editor.place_rectangle(
        float(element["width"]),
        float(element["height"]),
        x=x,
        y=y,
        place=operation.get("place"),
        frame_id=element.get("frameId"),
    )
    element["x"], element["y"] = new_x, new_y


def _refresh_dependents(
    editor: SceneEditor,
    element: dict[str, Any],
    element_id: str,
    old_bounds: Bounds,
) -> None:
    """Re-centre the element's text, and queue its arrows if it moved or resized.

    An update that left the bounds alone (colour, title, markdown, shape) touches no
    arrow. The queued arrows follow in `SceneEditor.flush_arrows`.
    """
    bump_element(element)
    child = editor.find_bound_text(element)
    if child and element.get("type") != "arrow":
        editor.center_text_in(element, child)
    if measure_bounds(element) != old_bounds:
        editor.defer_arrows(element_id, old_bounds)
    editor.expand_frame_to_fit(element.get("frameId"), element)
