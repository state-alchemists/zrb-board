"""`add_note`: drop a sticky note beside a target, with an optional pointer."""

from __future__ import annotations

from typing import Any

from board.scene.editor import SceneEditor
from board.scene.operations.connection import connect_elements
from board.scene.operations.node import add_node


def add_note(editor: SceneEditor, operation: dict[str, Any]) -> None:
    target_reference = operation.get("target")
    note_operation = {
        "id": operation.get("id"),
        "shape": "sticky",
        "text": operation.get("text") or operation.get("note") or "",
        "color": operation.get("color") or "yellow",
        "frame": operation.get("frame"),
        "x": operation.get("x"),
        "y": operation.get("y"),
        "place": operation.get("place")
        or (f"right_of:{target_reference}" if target_reference else "auto"),
    }
    if target_reference and not note_operation["frame"]:
        target = editor.require_active(str(target_reference))
        if target.get("frameId"):
            note_operation["frame"] = target["frameId"]
    first_new_element = len(editor.elements)
    add_node(editor, note_operation)
    if target_reference and operation.get("pointer", True):
        sticky = editor.elements[first_new_element]
        connect_elements(
            editor,
            {
                "from": str(sticky["id"]),
                "to": str(target_reference),
                "style": "dashed",
                "color": "orange",
            },
        )
