"""Apply concise semantic operations to an Excalidraw scene, atomically.

Supported operations are `add_frame`, `add_node`, `add_note`, `add_markdown`,
`connect`, `update`, `delete`, and `layout`. A failed operation raises `PatchError`
before any modified scene is returned, so callers can keep the original scene.
"""

from __future__ import annotations

from typing import Any

from board.scene.editor import SceneEditor
from board.scene.errors import PatchError
from board.scene.operations import PATCH_OPERATIONS


def apply_patch(
    elements: list[dict[str, Any]], operations: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Apply a list of semantic patch operations to *elements* atomically."""
    if not isinstance(operations, list) or not operations:
        raise PatchError("ops must be a non-empty list of operations")
    editor = SceneEditor(elements)
    for index, operation in enumerate(operations):
        if not isinstance(operation, dict):
            raise PatchError(f"op[{index}] must be an object")
        kind = str(operation.get("op") or "").strip().lower()
        handler = PATCH_OPERATIONS.get(kind)
        if handler is None:
            allowed = ", ".join(sorted(PATCH_OPERATIONS))
            raise PatchError(
                f"op[{index}] has unknown op {kind!r}; expected one of: {allowed}"
            )
        handler(editor, operation)
    return editor.elements, editor.summary
