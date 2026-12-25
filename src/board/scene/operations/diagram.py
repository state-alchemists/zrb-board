"""`add_diagram`: describe a graph, let the server lay it out.

The caller names nodes, labelled edges and optional groups; this operation creates the
elements, runs `graph_layout`, sizes the frame around the result and makes room for it.
"""

from __future__ import annotations

from typing import Any

from board.scene.arrange import (
    apply_plan,
    content_origin,
    find_free_spot,
    fit_frame,
    plan_graph,
    push_overlapping,
)
from board.scene.constants import DEFAULT_GAP, FRAME_HEADER_PAD, FRAME_PAD
from board.scene.editor import SceneEditor, require_finite_point
from board.scene.elements import create_base_element, create_text_element, resolve_colors
from board.scene.errors import PatchError
from board.scene.geometry import create_unique_id
from board.scene.operations.connection import connect_elements
from board.scene.operations.frame import add_frame
from board.scene.operations.markdown import add_markdown_card
from board.scene.operations.node import add_node
from board.scene.text import measure_text

NODE_WORD_LIMIT = 12
MARKDOWN_CHAR_LIMIT = 400
MARKDOWN_LINE_LIMIT = 10
GROUP_TITLE_FONT_SIZE = 16


def add_diagram(editor: SceneEditor, operation: dict[str, Any]) -> None:
    direction = str(operation.get("direction") or "LR").strip().upper()
    if direction not in ("LR", "TB"):
        raise PatchError(f"unknown direction {direction!r}; use LR or TB")
    node_specs = _spec_list(operation, "nodes", required=True)
    edge_specs = _spec_list(operation, "edges")
    group_specs = _spec_list(operation, "groups")

    frame_reference = operation.get("frame")
    frame: dict[str, Any] | None = None
    if frame_reference:
        frame = editor.require_active(str(frame_reference))
        if frame.get("type") != "frame":
            raise PatchError(f"{frame_reference!r} is not a frame")
    elif not str(operation.get("title") or "").strip():
        raise PatchError(
            "add_diagram needs 'frame' (an existing frame) or 'title' (for the frame it creates)"
        )

    _validate(node_specs, edge_specs, group_specs)
    base_summary = len(editor.summary)

    created_frame = frame is None
    if frame is None:
        add_frame(
            editor,
            {
                "id": operation.get("id"),
                "title": operation["title"],
                "x": 0,
                "y": 0,
                "width": 10,
                "height": 10,
            },
        )
        frame = editor.elements[-1]
    frame_id = str(frame["id"])

    # Regions first so they sit behind everything else.
    group_ids: dict[str, str] = {}
    for spec in group_specs:
        group_ids[str(spec["id"]).strip()] = _add_group(editor, spec)

    node_ids: dict[str, str] = {}
    warnings: list[str] = []
    for spec in node_specs:
        element_id = _add_diagram_node(editor, spec, group_ids, warnings)
        node_ids[str(spec["id"]).strip()] = element_id

    arrow_ids: list[str] = []
    for spec in edge_specs:
        before = len(editor.elements)
        connect_elements(
            editor,
            {
                "id": spec.get("id"),
                "from": node_ids[_endpoint(spec, "from", "source")],
                "to": node_ids[_endpoint(spec, "to", "target")],
                "label": spec.get("label"),
                "style": spec.get("style"),
                "color": spec.get("color"),
            },
        )
        arrow_ids.append(
            next(
                str(element["id"])
                for element in editor.elements[before:]
                if element.get("type") == "arrow"
            )
        )

    gap = float(operation.get("gap") or DEFAULT_GAP)
    plan = plan_graph(
        editor,
        list(node_ids.values()),
        arrow_ids,
        list(group_ids.values()),
        direction=direction,
        gap=gap,
    )

    if created_frame:
        width = max(plan.width + 2 * FRAME_PAD, 240.0)
        height = plan.height + FRAME_HEADER_PAD + FRAME_PAD
        temporary = {
            *node_ids.values(),
            *group_ids.values(),
            *(str(e["id"]) for e in editor.elements if (e.get("customData") or {}).get("role") == "group_title"),
            frame_id,
        }
        if operation.get("x") is not None and operation.get("y") is not None:
            spot = require_finite_point(operation["x"], operation["y"], "x and y")
        else:
            spot = find_free_spot(editor, width, height, operation.get("place"), temporary)
        origin = (spot[0] + FRAME_PAD, spot[1] + FRAME_HEADER_PAD)
        shrink = True
    else:
        x, y, empty = content_origin(editor, frame)
        origin = (x, y)
        shrink = empty

    content = apply_plan(editor, plan, origin, frame_id=frame_id, set_frame=True)
    if created_frame:
        # Keep the frame at least as wide as its own title row.
        content = (content[0], content[1], max(content[2], content[0] + 240.0 - 2 * FRAME_PAD), content[3])
    box = fit_frame(editor, frame, content, shrink=shrink)
    moved = push_overlapping(editor, frame_id, box)

    # Replace the per-element lines of the building blocks with one account.
    arrow_lines = [line for line in editor.summary[base_summary:] if line.startswith("+ arrow")]
    del editor.summary[base_summary:]
    title = str(frame.get("name") or frame_id)
    editor.summary.append(
        f'+ diagram in frame [{frame_id}] "{title}" ({direction}): {len(node_ids)} nodes, '
        f"{len(arrow_ids)} edges, {len(group_ids)} groups; frame at "
        f"({round(box[0])},{round(box[1])} {round(box[2] - box[0])}x{round(box[3] - box[1])})"
    )
    renamed = [
        f"{wanted}->{actual}"
        for wanted, actual in {**node_ids, **group_ids}.items()
        if wanted != actual
    ]
    editor.summary.append("  nodes: " + ", ".join(node_ids.values()))
    if group_ids:
        editor.summary.append("  groups: " + ", ".join(group_ids.values()))
    if renamed:
        editor.summary.append("  ids already taken, used instead: " + ", ".join(renamed))
    for line in arrow_lines:
        editor.summary.append("  " + line[2:])
    if moved:
        editor.summary.append("~ pushed aside to make room: " + ", ".join(moved))
    for warning in [*warnings, *plan.layout.warnings]:
        editor.summary.append(f"! {warning}")


def _spec_list(operation: dict[str, Any], key: str, required: bool = False) -> list[dict[str, Any]]:
    value = operation.get(key)
    if value is None or value == []:
        if required:
            raise PatchError(f"add_diagram requires a non-empty '{key}' list")
        return []
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise PatchError(f"add_diagram '{key}' must be a list of objects")
    return value


def _endpoint(spec: dict[str, Any], *keys: str) -> str:
    for key in keys:
        if spec.get(key):
            return str(spec[key]).strip()
    raise PatchError(f"add_diagram edge {spec!r} needs '{keys[0]}' and 'to'")


def _validate(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]], groups: list[dict[str, Any]]
) -> None:
    group_names: set[str] = set()
    for spec in groups:
        name = str(spec.get("id") or "").strip()
        if not name:
            raise PatchError("add_diagram groups need an 'id'")
        if name in group_names:
            raise PatchError(f"add_diagram group id {name!r} is used twice")
        group_names.add(name)
    node_names: set[str] = set()
    used_groups = {str(spec.get("group")).strip() for spec in nodes if spec.get("group")}
    for name in sorted(group_names - used_groups):
        raise PatchError(
            f"group {name!r} has no member nodes; give a node \"group\": {name!r} or drop the group"
        )
    for spec in nodes:
        name = str(spec.get("id") or "").strip()
        if not name:
            raise PatchError("add_diagram nodes need an 'id'")
        if name in node_names:
            raise PatchError(f"add_diagram node id {name!r} is used twice")
        node_names.add(name)
        group = spec.get("group")
        if group and str(group).strip() not in group_names:
            raise PatchError(
                f"node {name!r} names group {group!r}, which 'groups' does not define"
            )
    for spec in edges:
        for keys in (("from", "source"), ("to", "target")):
            name = _endpoint(spec, *keys)
            if name not in node_names:
                raise PatchError(
                    f"edge {name!r} is not a node of this diagram; "
                    f"nodes: {', '.join(sorted(node_names))}"
                )


def _add_group(editor: SceneEditor, spec: dict[str, Any]) -> str:
    requested = str(spec["id"]).strip()
    region_id = create_unique_id(requested, "g", editor.taken)
    editor.aliases[requested] = region_id
    title = str(spec.get("title") or spec.get("name") or "").strip()
    stroke, background = resolve_colors(str(spec.get("color") or "gray"), default="gray")
    region = create_base_element(
        region_id,
        "rectangle",
        0,
        0,
        10,
        10,
        stroke=stroke,
        background=background,
        fill_style="solid",
        stroke_width=1,
        stroke_style="dashed",
        roughness=0,
        roundness={"type": 3},
    )
    region["opacity"] = 45
    region["customData"] = {"role": "group", "title": title}
    editor.add_element(region)
    if title:
        width, height = measure_text(title, GROUP_TITLE_FONT_SIZE)
        text = create_text_element(
            create_unique_id(f"{region_id}_title", "t", editor.taken),
            title,
            0,
            0,
            width,
            height,
            stroke=stroke,
            font_size=GROUP_TITLE_FONT_SIZE,
            align="left",
            valign="top",
        )
        text["customData"] = {"role": "group_title", "group": region_id}
        editor.add_element(text)
    return region_id


def _add_diagram_node(
    editor: SceneEditor,
    spec: dict[str, Any],
    group_ids: dict[str, str],
    warnings: list[str],
) -> str:
    requested = str(spec["id"]).strip()
    shape = str(spec.get("shape") or "rectangle").strip().lower()
    text = str(spec.get("text") or "").strip()
    common: dict[str, Any] = {"id": requested, "x": 0, "y": 0}
    for key in ("color", "width", "height"):
        if spec.get(key):
            common[key] = spec[key]

    if shape == "markdown":
        markdown = str(spec.get("markdown") or "").strip("\n")
        title = str(spec.get("title") or "").strip() or (text if markdown or text else "")
        if not markdown and not title:
            raise PatchError(f"markdown node {requested!r} needs 'markdown' or 'title'")
        add_markdown_card(editor, {**common, "title": title, "markdown": markdown})
        if len(markdown) > MARKDOWN_CHAR_LIMIT or markdown.count("\n") + 1 > MARKDOWN_LINE_LIMIT:
            warnings.append(
                f"markdown node [{requested}] is long ({len(markdown)} chars); diagram "
                "nodes should be short -- put detail in a separate card"
            )
    else:
        if spec.get("font_size"):
            common["font_size"] = spec["font_size"]
        add_node(editor, {**common, "shape": shape, "text": text})
        words = len(text.split())
        if words > NODE_WORD_LIMIT:
            warnings.append(
                f"node [{requested}] has {words} words; diagram nodes should be short "
                "-- put detail in a separate card"
            )

    element_id = editor.resolve_id(requested) or requested
    group = spec.get("group")
    if group:
        element = editor.by_id[element_id]
        element["customData"] = {
            **(element.get("customData") or {}),
            "group": group_ids[str(group).strip()],
        }
    return element_id
