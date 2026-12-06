"""`add_frame`: create a named region that groups and zooms its children."""

from __future__ import annotations

from typing import Any

from board.scene.editor import SceneEditor
from board.scene.elements import create_base_element
from board.scene.geometry import create_unique_id


def add_frame(editor: SceneEditor, operation: dict[str, Any]) -> None:
    requested_id = operation.get("id")
    element_id = create_unique_id(requested_id, "f", editor.taken)
    if requested_id:
        editor.aliases[str(requested_id)] = element_id
    title = str(operation.get("title") or operation.get("name") or element_id).strip()
    width = float(operation.get("width") or 640)
    height = float(operation.get("height") or 420)
    x, y = editor.place_rectangle(
        width,
        height,
        x=operation.get("x"),
        y=operation.get("y"),
        place=operation.get("place"),
        gap=96.0,
    )
    frame = create_base_element(
        element_id,
        "frame",
        x,
        y,
        width,
        height,
        stroke="#868e96",
        background="transparent",
        stroke_width=2,
        roughness=0,
        roundness=None,
    )
    frame["name"] = title
    editor.add_element(frame)
    editor.summary.append(
        f'+ frame [{element_id}] "{title}" '
        f"at ({round(x)},{round(y)} {round(width)}x{round(height)})"
    )
