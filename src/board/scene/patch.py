"""Apply concise semantic operations to an Excalidraw scene, atomically.

Supported operations are `rename`, `add_frame`, `add_node`, `add_note`, `add_markdown`,
`add_diagram`, `connect`, `update`, `delete`, and `layout`. A failed operation raises `PatchError`
before any modified scene is returned, so callers can keep the original scene.
"""

from __future__ import annotations

from typing import Any

from board.scene.editor import SceneEditor
from board.scene.errors import PatchError
from board.scene.operations import PATCH_OPERATIONS

TITLE_OP = "rename"


def split_title_operation(
    operations: list[dict[str, Any]],
) -> tuple[str | None, list[dict[str, Any]]]:
    """Take the board's new title out of a patch, leaving the element operations.

    A title belongs to the board document rather than to an element, so no
    `SceneEditor` can apply it: the caller writes it with the same save that writes
    the elements, and the two land in one revision. A patch carries at most one
    `rename`, because two titles in one batch is a question rather than an edit.
    """
    if not operations:
        raise PatchError("ops must be a non-empty list of operations")
    title: str | None = None
    title_index = 0
    element_ops: list[dict[str, Any]] = []
    for index, operation in enumerate(operations):
        if not isinstance(operation, dict):
            raise PatchError(f"op[{index}] must be an object")
        if str(operation.get("op") or "").strip().lower() != TITLE_OP:
            element_ops.append(operation)
            continue
        if title is not None:
            raise PatchError(
                f"op[{index}] renames a board that op[{title_index}] already renamed; "
                "send one rename per patch"
            )
        value = operation.get("title")
        if not isinstance(value, str) or not value.strip():
            raise PatchError(f"op[{index}] rename needs a non-empty `title`")
        title, title_index = value.strip(), index
    return title, element_ops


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
        if kind != "update":
            # Arrows catch up with moved elements before any other operation reads them.
            editor.flush_arrows()
        handler(editor, operation)
    editor.flush_arrows()
    return editor.elements, editor.summary
