"""`layout`: layered topological auto-layout for a frame or selected nodes."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from board.scene.constants import DEFAULT_GAP, FRAME_HEADER_PAD, FRAME_PAD
from board.scene.editor import SceneEditor
from board.scene.elements import bump_element
from board.scene.errors import PatchError


def layout_elements(editor: SceneEditor, operation: dict[str, Any]) -> None:
    frame_id = _resolve_layout_frame(editor, operation)
    direction = str(operation.get("direction") or "LR").strip().upper()
    gap = float(operation.get("gap") or DEFAULT_GAP)
    nodes = _collect_layout_nodes(editor, operation, frame_id)
    if not nodes:
        return

    node_ids = {str(node["id"]) for node in nodes}
    layers = _build_layers(editor, node_ids)
    origin_x, origin_y = _layout_origin(editor, frame_id, nodes)
    _place_layers(editor, layers, origin_x, origin_y, direction, gap)
    for node_id in node_ids:
        editor.recalc_arrows_touching(node_id)
    if frame_id:
        _fit_frame_to_nodes(editor, frame_id, node_ids)

    scope = f"frame [{frame_id}]" if frame_id else f"{len(nodes)} nodes"
    editor.summary.append(f"~ laid out {scope} ({direction})")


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
    return not (
        element.get("type") == "text" and element.get("containerId")
    )


def _build_layers(editor: SceneEditor, node_ids: set[str]) -> list[list[str]]:
    adjacency: dict[str, list[str]] = defaultdict(list)
    indegree = {node_id: 0 for node_id in node_ids}
    for element in editor.elements:
        if element.get("isDeleted") or element.get("type") != "arrow":
            continue
        source_id = (element.get("startBinding") or {}).get("elementId")
        target_id = (element.get("endBinding") or {}).get("elementId")
        if (
            source_id in node_ids
            and target_id in node_ids
            and source_id != target_id
        ):
            adjacency[source_id].append(target_id)
            indegree[target_id] += 1

    layers: list[list[str]] = []
    remaining = set(node_ids)
    while remaining:
        ready = sorted(
            node_id for node_id in remaining if indegree[node_id] <= 0
        )
        if not ready:
            ready = [min(remaining)]
        layers.append(ready)
        for node_id in ready:
            remaining.remove(node_id)
            for next_id in adjacency.get(node_id, []):
                if next_id in remaining:
                    indegree[next_id] -= 1
    return layers


def _layout_origin(
    editor: SceneEditor,
    frame_id: str | None,
    nodes: list[dict[str, Any]],
) -> tuple[float, float]:
    if frame_id:
        frame = editor.by_id[frame_id]
        return (
            float(frame["x"]) + FRAME_PAD,
            float(frame["y"]) + FRAME_HEADER_PAD,
        )
    return (
        min(float(node["x"]) for node in nodes),
        min(float(node["y"]) for node in nodes),
    )


def _place_layers(
    editor: SceneEditor,
    layers: list[list[str]],
    origin_x: float,
    origin_y: float,
    direction: str,
    gap: float,
) -> None:
    cursor_major = origin_x if direction == "LR" else origin_y
    for layer in layers:
        layer_elements = [editor.by_id[node_id] for node_id in layer]
        cursor_minor = origin_y if direction == "LR" else origin_x
        max_span = 0.0
        for element in layer_elements:
            width, height = float(element["width"]), float(element["height"])
            if direction == "LR":
                element["x"], element["y"] = round(cursor_major, 1), round(
                    cursor_minor, 1
                )
                cursor_minor += height + gap * 0.75
                max_span = max(max_span, width)
            else:
                element["x"], element["y"] = round(cursor_minor, 1), round(
                    cursor_major, 1
                )
                cursor_minor += width + gap * 0.75
                max_span = max(max_span, height)
            bump_element(element)
            child = editor.find_bound_text(element)
            if child:
                editor.center_text_in(element, child)
        cursor_major += max_span + gap


def _fit_frame_to_nodes(
    editor: SceneEditor, frame_id: str, node_ids: set[str]
) -> None:
    frame = editor.by_id[frame_id]
    x1_values = [float(editor.by_id[node_id]["x"]) for node_id in node_ids]
    y1_values = [float(editor.by_id[node_id]["y"]) for node_id in node_ids]
    x2_values = [
        float(editor.by_id[node_id]["x"]) + float(editor.by_id[node_id]["width"])
        for node_id in node_ids
    ]
    y2_values = [
        float(editor.by_id[node_id]["y"]) + float(editor.by_id[node_id]["height"])
        for node_id in node_ids
    ]
    frame["x"] = round(min(x1_values) - FRAME_PAD, 1)
    frame["y"] = round(min(y1_values) - FRAME_HEADER_PAD, 1)
    frame["width"] = round(max(x2_values) - frame["x"] + FRAME_PAD, 1)
    frame["height"] = round(max(y2_values) - frame["y"] + FRAME_PAD, 1)
    bump_element(frame)
