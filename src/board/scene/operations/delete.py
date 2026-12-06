"""`delete`: soft-delete elements and clean up their bound text and arrows."""

from __future__ import annotations

from typing import Any

from board.scene.editor import SceneEditor
from board.scene.elements import bump_element
from board.scene.errors import PatchError


def delete_elements(editor: SceneEditor, operation: dict[str, Any]) -> None:
    raw_ids = (
        operation.get("ids")
        if "ids" in operation
        else ([operation["id"]] if "id" in operation else [])
    )
    if not raw_ids:
        raise PatchError("delete requires 'ids' (list of element ids)")
    target_ids = {
        editor.resolve_id(str(raw_id)) or str(raw_id) for raw_id in raw_ids
    }
    removed = _soft_delete_targets(editor, target_ids)
    if removed:
        quoted_ids = ", ".join(f"[{element_id}]" for element_id in removed)
        editor.summary.append(f"- deleted {quoted_ids}")


def _soft_delete_targets(
    editor: SceneEditor, target_ids: set[str]
) -> list[str]:
    removed: list[str] = []
    for element_id in list(target_ids):
        element = editor.by_id.get(element_id)
        if not element or element.get("isDeleted"):
            continue
        _soft_delete_element(element)
        removed.append(element_id)
        _soft_delete_bound_elements(editor, element)
    return removed


def _soft_delete_bound_elements(
    editor: SceneEditor, element: dict[str, Any]
) -> None:
    for bound in element.get("boundElements") or []:
        other = editor.by_id.get(str(bound.get("id", "")))
        if not other or other.get("isDeleted"):
            continue
        if bound.get("type") == "text":
            _soft_delete_element(other)
        elif bound.get("type") == "arrow":
            _soft_delete_element(other)
            arrow_label = editor.find_bound_text(other)
            if arrow_label:
                _soft_delete_element(arrow_label)


def _soft_delete_element(element: dict[str, Any]) -> None:
    element["isDeleted"] = True
    bump_element(element)
