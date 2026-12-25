"""Put a laid-out graph on the scene, fit its frame, and make room for it.

`graph_layout` is pure geometry; this module is where its answer meets Excalidraw elements:
moving nodes and their bound text, rewriting arrows as multi-point polylines, drawing group
regions, sizing a frame around the result, and pushing neighbours that the grown frame
would now overlap out of its way.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from board.scene.constants import DEFAULT_GAP, FRAME_HEADER_PAD, FRAME_PAD
from board.scene.editor import SceneEditor, parse_coordinate
from board.scene.elements import bump_element
from board.scene.errors import PatchError
from board.scene.geometry import Bounds, bounds_overlap, measure_bounds
from board.scene.graph_layout import (
    GraphEdge,
    GraphGroup,
    GraphLayout,
    GraphNode,
    layout_graph,
)

FRAME_SEPARATION = 96.0  # clear space kept between two frames
PUSH_SEPARATION = FRAME_SEPARATION / 2.0

_DIAGRAM_PLACE_HELP = (
    "unknown place directive {placement!r} for a diagram; "
    'use auto, right_of:<id>, below:<id>, or "x,y"'
)


@dataclass
class GraphPlan:
    """A graph read off the scene, laid out but not yet applied."""

    layout: GraphLayout
    node_ids: list[str]
    arrow_ids: list[str]
    group_ids: list[str]

    @property
    def width(self) -> float:
        return self.layout.width

    @property
    def height(self) -> float:
        return self.layout.height


def is_group_region(element: dict[str, Any]) -> bool:
    return (element.get("customData") or {}).get("role") == "group"


def is_group_title(element: dict[str, Any]) -> bool:
    return (element.get("customData") or {}).get("role") == "group_title"


def plan_graph(
    editor: SceneEditor,
    node_ids: list[str],
    arrow_ids: list[str],
    group_ids: list[str],
    *,
    direction: str,
    gap: float = DEFAULT_GAP,
) -> GraphPlan:
    """Lay out the elements named, using their real sizes and the arrows between them."""
    nodes = []
    for node_id in node_ids:
        element = editor.by_id[node_id]
        group = (element.get("customData") or {}).get("group")
        nodes.append(
            GraphNode(
                node_id,
                float(element["width"]),
                float(element["height"]),
                group if group in group_ids else None,
                rect_like=element.get("type") not in ("ellipse", "diamond"),
            )
        )
    edges = []
    for arrow_id in arrow_ids:
        arrow = editor.by_id[arrow_id]
        label = editor.find_bound_text(arrow)
        edges.append(
            GraphEdge(
                arrow_id,
                str(arrow["startBinding"]["elementId"]),
                str(arrow["endBinding"]["elementId"]),
                (float(label["width"]), float(label["height"])) if label else None,
            )
        )
    groups = []
    for group_id in group_ids:
        title = _group_title_element(editor, group_id)
        groups.append(GraphGroup(group_id, float(title["width"]) + 20.0 if title else 0.0))
    layout = layout_graph(nodes, edges, groups, direction=direction, gap=gap)
    return GraphPlan(layout, list(node_ids), list(arrow_ids), list(group_ids))


def apply_plan(
    editor: SceneEditor,
    plan: GraphPlan,
    origin: tuple[float, float],
    *,
    frame_id: str | None = None,
    set_frame: bool = False,
) -> Bounds:
    """Move the planned elements to *origin* + their laid-out position.

    Returns the bounds the diagram now occupies. With *set_frame*, every touched element
    is also made a child of *frame_id* (or of no frame when that is None).
    """
    ox, oy = origin
    layout = plan.layout

    for node_id in plan.node_ids:
        element = editor.by_id[node_id]
        x, y = layout.nodes[node_id]
        element["x"], element["y"] = round(ox + x, 1), round(oy + y, 1)
        if set_frame:
            element["frameId"] = frame_id
        bump_element(element)
        child = editor.find_bound_text(element)
        if child:
            editor.center_text_in(element, child)
            if set_frame:
                child["frameId"] = frame_id

    for arrow_id in plan.arrow_ids:
        arrow = editor.by_id[arrow_id]
        points = [(ox + x, oy + y) for x, y in layout.routes[arrow_id]]
        _set_polyline(arrow, points)
        if set_frame:
            arrow["frameId"] = frame_id
        label = editor.find_bound_text(arrow)
        if label:
            if arrow_id in layout.labels:
                cx, cy = layout.labels[arrow_id]
                label["x"] = round(ox + cx - float(label["width"]) / 2.0, 1)
                label["y"] = round(oy + cy - float(label["height"]) / 2.0, 1)
            if set_frame:
                label["frameId"] = frame_id
            bump_element(label)

    for group_id in plan.group_ids:
        region = editor.by_id[group_id]
        box = layout.groups.get(group_id)
        if box is None:
            continue
        x1, y1, x2, y2 = box
        region["x"], region["y"] = round(ox + x1, 1), round(oy + y1, 1)
        region["width"], region["height"] = round(x2 - x1, 1), round(y2 - y1, 1)
        if set_frame:
            region["frameId"] = frame_id
        bump_element(region)
        title = _group_title_element(editor, group_id)
        if title:
            title["x"], title["y"] = round(ox + x1 + 12.0, 1), round(oy + y1 + 10.0, 1)
            if set_frame:
                title["frameId"] = frame_id
            bump_element(title)

    moved = set(plan.node_ids)
    for arrow in editor.elements:
        if arrow.get("isDeleted") or arrow.get("type") != "arrow":
            continue
        if str(arrow["id"]) in plan.arrow_ids:
            continue
        ends = {
            str((arrow.get("startBinding") or {}).get("elementId", "")),
            str((arrow.get("endBinding") or {}).get("elementId", "")),
        }
        if ends & moved:
            editor.recalc_arrow(arrow)

    return (ox, oy, ox + layout.width, oy + layout.height)


def _group_title_element(editor: SceneEditor, group_id: str) -> dict[str, Any] | None:
    for element in editor.elements:
        if (
            not element.get("isDeleted")
            and is_group_title(element)
            and (element.get("customData") or {}).get("group") == group_id
        ):
            return element
    return None


def _set_polyline(arrow: dict[str, Any], points: list[tuple[float, float]]) -> None:
    x0, y0 = points[0]
    relative = [[round(x - x0, 1), round(y - y0, 1)] for x, y in points]
    xs = [point[0] for point in relative]
    ys = [point[1] for point in relative]
    arrow["x"], arrow["y"] = round(x0, 1), round(y0, 1)
    arrow["points"] = relative
    arrow["width"] = round(max(xs) - min(xs), 1)
    arrow["height"] = round(max(ys) - min(ys), 1)
    arrow["roundness"] = None  # sharp corners: a rounded arrow would be redrawn as a curve
    arrow["elbowed"] = False
    bump_element(arrow)


# --------------------------------------------------------------------------------------
# Frames
# --------------------------------------------------------------------------------------


def fit_frame(
    editor: SceneEditor, frame: dict[str, Any], content: Bounds, *, shrink: bool
) -> Bounds:
    """Size *frame* around *content* with the usual padding; keep its size unless *shrink*."""
    x1, y1 = content[0] - FRAME_PAD, content[1] - FRAME_HEADER_PAD
    x2, y2 = content[2] + FRAME_PAD, content[3] + FRAME_PAD
    if not shrink:
        current = measure_bounds(frame)
        x1, y1 = min(x1, current[0]), min(y1, current[1])
        x2, y2 = max(x2, current[2]), max(y2, current[3])
    frame["x"], frame["y"] = round(x1, 1), round(y1, 1)
    frame["width"], frame["height"] = round(x2 - x1, 1), round(y2 - y1, 1)
    bump_element(frame)
    return (x1, y1, x2, y2)


def content_origin(editor: SceneEditor, frame: dict[str, Any]) -> tuple[float, float, bool]:
    """Where new content goes inside *frame*: below what it holds. Also: is it empty?"""
    frame_id = str(frame["id"])
    children = [
        measure_bounds(element)
        for element in editor.elements
        if not element.get("isDeleted")
        and element.get("frameId") == frame_id
        and element.get("type") not in ("arrow", "line")
        and not (element.get("type") == "text" and element.get("containerId"))
    ]
    x = float(frame["x"]) + FRAME_PAD
    if not children:
        return x, float(frame["y"]) + FRAME_HEADER_PAD, True
    return x, max(box[3] for box in children) + DEFAULT_GAP, False


# --------------------------------------------------------------------------------------
# Making room
# --------------------------------------------------------------------------------------


@dataclass
class _Block:
    """Something that moves as one when pushed: a frame with its children, or one element."""

    key: str
    rect: Bounds
    members: set[str]


def _blocks(editor: SceneEditor, exclude: set[str]) -> list[_Block]:
    texts_of: dict[str, list[str]] = {}
    for element in editor.elements:
        container = element.get("containerId")
        if not element.get("isDeleted") and container:
            texts_of.setdefault(str(container), []).append(str(element["id"]))

    blocks: list[_Block] = []
    for element in editor.elements:
        if element.get("isDeleted"):
            continue
        element_id = str(element["id"])
        if element_id in exclude or element.get("type") == "arrow":
            continue
        if element.get("type") == "frame":
            members = {element_id}
            rect = measure_bounds(element)
            for child in editor.elements:
                if not child.get("isDeleted") and child.get("frameId") == element_id:
                    members.add(str(child["id"]))
                    if child.get("type") not in ("arrow", "line"):
                        box = measure_bounds(child)
                        rect = (min(rect[0], box[0]), min(rect[1], box[1]), max(rect[2], box[2]), max(rect[3], box[3]))
            blocks.append(_Block(element_id, rect, members))
        elif not element.get("frameId") and not element.get("containerId"):
            members = {element_id, *texts_of.get(element_id, [])}
            blocks.append(_Block(element_id, measure_bounds(element), members))
    return blocks


def find_free_spot(
    editor: SceneEditor,
    width: float,
    height: float,
    place: str | None,
    exclude: set[str],
) -> tuple[float, float]:
    """A top-left corner for a *width* x *height* frame that overlaps no frame or loose element.

    A `place` string naming a coordinate is that corner, taken as given: the diagram's own
    `x` and `y` fields skip this function entirely, so honouring the number is what keeps
    the two spellings of one request saying the same thing. Everything else is placed clear
    of what is already on the scene.
    """
    placement = (place or "").strip()
    coordinate = parse_coordinate(placement)
    if coordinate is not None:
        return coordinate
    blocks = _blocks(editor, exclude)
    rects = [block.rect for block in blocks]
    mode = "auto"
    if ":" in placement:
        mode, _, reference = placement.partition(":")
        mode = mode.strip().lower()
        if mode not in ("right_of", "below"):
            raise PatchError(_DIAGRAM_PLACE_HELP.format(placement=placement))
        target = editor.require_active(reference.strip())
        owner = editor.by_id.get(str(target.get("frameId") or ""))
        anchor = measure_bounds(owner or target)
        if mode == "right_of":
            x, y = anchor[2] + FRAME_SEPARATION, anchor[1]
        else:
            x, y = anchor[0], anchor[3] + FRAME_SEPARATION
    elif placement and placement.lower() != "auto":
        raise PatchError(_DIAGRAM_PLACE_HELP.format(placement=placement))
    elif rects:
        x, y = max(r[2] for r in rects) + FRAME_SEPARATION, min(r[1] for r in rects)
    else:
        return 80.0, 80.0

    for _ in range(200):
        candidate = (x, y, x + width, y + height)
        clash = next(
            (r for r in rects if bounds_overlap(candidate, r, padding=FRAME_SEPARATION / 2.0)),
            None,
        )
        if clash is None:
            break
        if mode == "below":
            y = clash[3] + FRAME_SEPARATION
        else:
            x = clash[2] + FRAME_SEPARATION
    return round(x, 1), round(y, 1)


def push_overlapping(editor: SceneEditor, anchor_id: str, anchor: Bounds) -> list[str]:
    """Push whatever overlaps *anchor* right or down; the pushed may push in turn.

    Returns the ids of the frames and loose elements that moved.
    """
    blocks = _blocks(editor, {anchor_id})
    queue: list[Bounds] = [anchor]
    pushed: set[str] = set()
    moved: list[str] = []
    while queue:
        pusher = queue.pop(0)
        for block in blocks:
            if block.key in pushed or not bounds_overlap(pusher, block.rect, padding=PUSH_SEPARATION):
                continue
            need_x = pusher[2] + PUSH_SEPARATION - block.rect[0]
            need_y = pusher[3] + PUSH_SEPARATION - block.rect[1]
            dx, dy = (need_x, 0.0) if need_x <= need_y else (0.0, need_y)
            _shift(editor, block, dx, dy)
            pushed.add(block.key)
            moved.append(block.key)
            queue.append(block.rect)
    return moved


def _shift(editor: SceneEditor, block: _Block, dx: float, dy: float) -> None:
    old_bounds = {
        member_id: measure_bounds(editor.by_id[member_id]) for member_id in block.members
    }
    for member_id in sorted(block.members):
        element = editor.by_id[member_id]
        element["x"] = round(float(element["x"]) + dx, 1)
        element["y"] = round(float(element["y"]) + dy, 1)
        bump_element(element)
    block.rect = (block.rect[0] + dx, block.rect[1] + dy, block.rect[2] + dx, block.rect[3] + dy)

    for arrow in editor.elements:
        if arrow.get("isDeleted") or arrow.get("type") != "arrow" or str(arrow["id"]) in block.members:
            continue
        start = str((arrow.get("startBinding") or {}).get("elementId", ""))
        end = str((arrow.get("endBinding") or {}).get("elementId", ""))
        inside = [end_id in block.members for end_id in (start, end) if end_id]
        if not inside or not any(inside):
            continue
        if all(inside) and len(inside) == 2:
            arrow["x"] = round(float(arrow["x"]) + dx, 1)
            arrow["y"] = round(float(arrow["y"]) + dy, 1)
            bump_element(arrow)
            label = editor.find_bound_text(arrow)
            if label:
                label["x"] = round(float(label["x"]) + dx, 1)
                label["y"] = round(float(label["y"]) + dy, 1)
                bump_element(label)
        else:
            # One end stays put: keep the route, moving only the pushed end.
            editor.recalc_arrow(arrow, old_bounds=old_bounds)
