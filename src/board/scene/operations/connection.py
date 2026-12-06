"""`connect`: create a bound arrow, optionally labelled, between two elements."""

from __future__ import annotations

from typing import Any

from board.scene.constants import LABEL_FONT_SIZE
from board.scene.editor import SceneEditor
from board.scene.elements import (
    bump_element,
    create_base_element,
    create_text_element,
    resolve_colors,
)
from board.scene.errors import PatchError
from board.scene.geometry import compute_edge_anchors, create_unique_id
from board.scene.text import measure_text


def connect_elements(editor: SceneEditor, operation: dict[str, Any]) -> None:
    source_reference = operation.get("from") or operation.get("source")
    target_reference = operation.get("to") or operation.get("target")
    if not source_reference or not target_reference:
        raise PatchError("connect requires 'from' and 'to' element ids")
    source = editor.require_active(str(source_reference))
    target = editor.require_active(str(target_reference))

    requested_id = operation.get("id")
    element_id = create_unique_id(requested_id, "e", editor.taken)
    if requested_id:
        editor.aliases[str(requested_id)] = element_id

    (start_x, start_y), (end_x, end_y) = compute_edge_anchors(source, target)
    delta_x = round(end_x - start_x, 1)
    delta_y = round(end_y - start_y, 1)
    stroke, _ = resolve_colors(operation.get("color"), default="transparent")
    stroke_style = str(operation.get("style") or "solid").strip().lower()
    if stroke_style not in ("solid", "dashed", "dotted"):
        stroke_style = "solid"
    frame_id = (
        source.get("frameId")
        if source.get("frameId") == target.get("frameId")
        else None
    )
    arrow = create_base_element(
        element_id,
        "arrow",
        start_x,
        start_y,
        abs(delta_x),
        abs(delta_y),
        stroke=stroke,
        background="transparent",
        stroke_width=2,
        stroke_style=stroke_style,
        roughness=1,
        roundness={"type": 2},
        frame_id=frame_id,
    )
    arrow.update(
        {
            "points": [[0, 0], [delta_x, delta_y]],
            "lastCommittedPoint": None,
            "startBinding": {
                "elementId": str(source["id"]),
                "focus": 0,
                "gap": 4,
            },
            "endBinding": {
                "elementId": str(target["id"]),
                "focus": 0,
                "gap": 4,
            },
            "startArrowhead": None,
            "endArrowhead": "arrow",
            "elbowed": False,
        }
    )
    editor.add_element(arrow)
    for endpoint in (source, target):
        bound_elements = list(endpoint.get("boundElements") or [])
        bound_elements.append({"id": element_id, "type": "arrow"})
        endpoint["boundElements"] = bound_elements
        bump_element(endpoint)

    label_text = str(operation.get("label") or "").strip()
    if label_text:
        _add_arrow_label(
            editor,
            arrow,
            label_text,
            stroke,
            frame_id,
            (start_x, start_y),
            (delta_x, delta_y),
        )
    quoted = f' "{label_text}"' if label_text else ""
    editor.summary.append(
        f"+ arrow [{element_id}] {source['id']} -> {target['id']}{quoted}"
    )


def _add_arrow_label(
    editor: SceneEditor,
    arrow: dict[str, Any],
    label_text: str,
    stroke: str,
    frame_id: str | None,
    start: tuple[float, float],
    delta: tuple[float, float],
) -> None:
    label_id = create_unique_id(f"{arrow['id']}_label", "t", editor.taken)
    label_width, label_height = measure_text(label_text, LABEL_FONT_SIZE)
    start_x, start_y = start
    delta_x, delta_y = delta
    label = create_text_element(
        label_id,
        label_text,
        start_x + delta_x / 2.0 - label_width / 2.0,
        start_y + delta_y / 2.0 - label_height / 2.0,
        label_width,
        label_height,
        stroke=stroke,
        font_size=LABEL_FONT_SIZE,
        align="center",
        valign="middle",
        container_id=str(arrow["id"]),
        frame_id=frame_id,
    )
    arrow["boundElements"].append({"id": label_id, "type": "text"})
    editor.add_element(label)
