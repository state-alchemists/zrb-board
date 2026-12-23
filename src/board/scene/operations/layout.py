"""`layout`: re-run the graph layout engine over a frame or a set of elements."""

from __future__ import annotations

from typing import Any

from board.scene.arrange import (
    apply_plan,
    fit_frame,
    is_group_region,
    is_group_title,
    plan_graph,
    push_overlapping,
)
from board.scene.constants import DEFAULT_GAP, FRAME_HEADER_PAD, FRAME_PAD
from board.scene.editor import SceneEditor
from board.scene.errors import PatchError


def layout_elements(editor: SceneEditor, operation: dict[str, Any]) -> None:
    frame_id = _resolve_layout_frame(editor, operation)
    direction = "TB" if str(operation.get("direction") or "LR").strip().upper() == "TB" else "LR"
    gap = float(operation.get("gap") or DEFAULT_GAP)
    nodes = _collect_layout_nodes(editor, operation, frame_id)
    if not nodes:
        return

    node_ids = [str(node["id"]) for node in nodes]
    members = set(node_ids)
    arrow_ids = [
        str(arrow["id"])
        for arrow in editor.elements
        if not arrow.get("isDeleted")
        and arrow.get("type") == "arrow"
        and str((arrow.get("startBinding") or {}).get("elementId", "")) in members
        and str((arrow.get("endBinding") or {}).get("elementId", "")) in members
    ]
    group_ids = _groups_of(editor, nodes)
    plan = plan_graph(editor, node_ids, arrow_ids, group_ids, direction=direction, gap=gap)

    if frame_id:
        frame = editor.by_id[frame_id]
        origin = (float(frame["x"]) + FRAME_PAD, float(frame["y"]) + FRAME_HEADER_PAD)
    else:
        origin = (min(float(n["x"]) for n in nodes), min(float(n["y"]) for n in nodes))
    content = apply_plan(editor, plan, origin)

    moved: list[str] = []
    if frame_id:
        box = fit_frame(editor, editor.by_id[frame_id], content, shrink=True)
        moved = push_overlapping(editor, frame_id, box)

    scope = f"frame [{frame_id}]" if frame_id else f"{len(nodes)} nodes"
    editor.summary.append(f"~ laid out {scope} ({direction})")
    if moved:
        editor.summary.append("~ pushed aside to make room: " + ", ".join(moved))
    for warning in plan.layout.warnings:
        editor.summary.append(f"! {warning}")


def _resolve_layout_frame(
    editor: SceneEditor, operation: dict[str, Any]
) -> str | None:
    frame_reference = operation.get("frame")
    return editor.resolve_id(str(frame_reference)) if frame_reference else None


def _collect_layout_nodes(
    editor: SceneEditor,
    operation: dict[str, Any],
    frame_id: str | None,
) -> list[dict[str, Any]]:
    if operation.get("ids"):
        return [
            editor.require_active(str(element_id))
            for element_id in operation["ids"]
        ]
    if frame_id:
        frame = editor.require_active(frame_id)
        if frame.get("type") != "frame":
            raise PatchError(f"{operation.get('frame')!r} is not a frame")
        return [
            element
            for element in editor.elements
            if not element.get("isDeleted")
            and element.get("frameId") == frame_id
            and _is_layout_node(element)
        ]
    return [
        element
        for element in editor.elements
        if not element.get("isDeleted") and _is_layout_node(element)
    ]


def _is_layout_node(element: dict[str, Any]) -> bool:
    if element.get("type") in ("arrow", "line", "frame"):
        return False
    if is_group_region(element) or is_group_title(element):
        return False
    return not (
        element.get("type") == "text" and element.get("containerId")
    )


def _groups_of(editor: SceneEditor, nodes: list[dict[str, Any]]) -> list[str]:
    """The group regions the nodes belong to, in the order the board drew them."""
    wanted = {
        str((node.get("customData") or {}).get("group"))
        for node in nodes
        if (node.get("customData") or {}).get("group")
    }
    return [
        str(element["id"])
        for element in editor.elements
        if not element.get("isDeleted")
        and is_group_region(element)
        and str(element["id"]) in wanted
    ]
