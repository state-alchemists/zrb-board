"""Re-anchor the arrows a moved group leaves behind.

Dragging a frame on the canvas moves the cards inside it, while the arrows
bound to those cards keep the points they were drawn with: the arrows then
float beside the cards they belong to, or cross them. Nothing recalculates
them, because a redraw only runs for the element that changed — a frame, not
its children.

Every save runs this pass, so a board is never stored with an arrow pointing at
where a card used to be.
"""

from __future__ import annotations

import math
from typing import Any

from board.scene.editor import SceneEditor
from board.scene.geometry import Bounds, bounds_overlap, measure_bounds

# A freshly drawn arrow ends 6 px clear of the edge of the element it is bound
# to (geometry.compute_edge_anchors). Further than this outside the edge and
# the arrow has been left behind by a move rather than nudged by a person.
STRANDED_DISTANCE = 12.0

# An endpoint touching a shape's stroke can sit a pixel or two inside the
# outline; anything deeper inside the shape is a card moved over the arrow.
EDGE_INSET_TOLERANCE = 2.0


def _points(arrow: dict[str, Any]) -> list[tuple[float, float]]:
    raw = arrow.get("points") or [[0.0, 0.0], [0.0, 0.0]]
    origin_x = float(arrow.get("x") or 0.0)
    origin_y = float(arrow.get("y") or 0.0)
    pts = [
        (origin_x + float(point[0]), origin_y + float(point[1]))
        for point in raw
        if isinstance(point, (list, tuple)) and len(point) >= 2
    ]
    return pts or [(origin_x, origin_y), (origin_x, origin_y)]


def _endpoint_off_boundary(x: float, y: float, element: dict[str, Any]) -> bool:
    """True when *(x, y)* is too far outside or too deep inside *element*."""
    x1, y1, x2, y2 = measure_bounds(element)
    kind = element.get("type")

    if kind in ("ellipse", "diamond"):
        rx = (x2 - x1) / 2.0
        ry = (y2 - y1) / 2.0
        if rx > 0.0 and ry > 0.0:
            cx = (x1 + x2) / 2.0
            cy = (y1 + y2) / 2.0
            px = abs(x - cx)
            py = abs(y - cy)
            if kind == "diamond":
                abx, aby = -rx, ry
                t = ((px - rx) * abx + py * aby) / (abx * abx + aby * aby)
                t = max(0.0, min(1.0, t))
                dist = math.hypot(px - (rx + t * abx), py - t * aby)
                if px / rx + py / ry > 1.0:
                    return dist > STRANDED_DISTANCE
                return dist > EDGE_INSET_TOLERANCE

            # Ellipse: compare against expanded outer and shrunk inner ellipses.
            if math.hypot(px / (rx + STRANDED_DISTANCE), py / (ry + STRANDED_DISTANCE)) > 1.0:
                return True
            rx_in = rx - EDGE_INSET_TOLERANCE
            ry_in = ry - EDGE_INSET_TOLERANCE
            if rx_in > 0.0 and ry_in > 0.0:
                return math.hypot(px / rx_in, py / ry_in) < 1.0
            return False

    dx = max(x1 - x, 0.0, x - x2)
    dy = max(y1 - y, 0.0, y - y2)
    if dx > 0.0 or dy > 0.0:
        return math.hypot(dx, dy) > STRANDED_DISTANCE
    inset = min(x - x1, x2 - x, y - y1, y2 - y)
    return inset > EDGE_INSET_TOLERANCE


def _segment_hits_box(
    start: tuple[float, float],
    end: tuple[float, float],
    box: Bounds,
) -> bool:
    """True when segment *start*->*end* passes through the open interior of *box*."""
    ix1, iy1, ix2, iy2 = box
    if ix1 >= ix2 or iy1 >= iy2:
        return False
    ax, ay = start
    bx, by = end
    t_min, t_max = 0.0, 1.0

    for origin, delta, lo, hi in (
        (ax, bx - ax, ix1, ix2),
        (ay, by - ay, iy1, iy2),
    ):
        if delta == 0.0:
            if origin <= lo or origin >= hi:
                return False
        else:
            t1 = (lo - origin) / delta
            t2 = (hi - origin) / delta
            t_min = max(t_min, min(t1, t2))
            t_max = min(t_max, max(t1, t2))
            if t_min >= t_max:
                return False
    return t_min < t_max


def _segment_enters_element(
    start: tuple[float, float],
    end: tuple[float, float],
    element: dict[str, Any],
) -> bool:
    """True when segment *start*->*end* cuts into the interior of *element*."""
    x1, y1, x2, y2 = measure_bounds(element)
    width = x2 - x1
    height = y2 - y1
    if width <= 0.0 or height <= 0.0:
        return False

    pad_x = min(EDGE_INSET_TOLERANCE, width / 4.0)
    pad_y = min(EDGE_INSET_TOLERANCE, height / 4.0)
    kind = element.get("type")

    if kind in ("ellipse", "diamond"):
        cx = (x1 + x2) / 2.0
        cy = (y1 + y2) / 2.0
        rx_in = width / 2.0 - pad_x
        ry_in = height / 2.0 - pad_y
        if rx_in <= 0.0 or ry_in <= 0.0:
            return False
        u0, v0 = (start[0] - cx) / rx_in, (start[1] - cy) / ry_in
        u1, v1 = (end[0] - cx) / rx_in, (end[1] - cy) / ry_in
        if kind == "diamond":
            return _segment_hits_box((u0 + v0, u0 - v0), (u1 + v1, u1 - v1), (-1.0, -1.0, 1.0, 1.0))
        du, dv = u1 - u0, v1 - v0
        denom = du * du + dv * dv
        t = 0.0 if denom == 0.0 else max(0.0, min(1.0, -(u0 * du + v0 * dv) / denom))
        uc, vc = u0 + t * du, v0 + t * dv
        return uc * uc + vc * vc < 1.0

    return _segment_hits_box(start, end, (x1 + pad_x, y1 + pad_y, x2 - pad_x, y2 - pad_y))


def is_stranded(
    arrow: dict[str, Any],
    source: dict[str, Any],
    target: dict[str, Any],
) -> bool:
    """True when either end of *arrow* sits off its element's edge or crosses into it."""
    pts = _points(arrow)
    start, end = pts[0], pts[-1]
    if _endpoint_off_boundary(*start, source) or _endpoint_off_boundary(*end, target):
        return True

    if len(pts) >= 2 and not bounds_overlap(
        measure_bounds(source), measure_bounds(target), padding=STRANDED_DISTANCE
    ):
        start_next = next((pt for pt in pts[1:] if pt != start), pts[1])
        end_prev = next((pt for pt in reversed(pts[:-1]) if pt != end), pts[-2])
        if _segment_enters_element(start, start_next, source) or _segment_enters_element(
            end_prev, end, target
        ):
            return True

    return False


def reanchor_stranded_arrows(
    elements: list[dict[str, Any]],
    previous: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Return *elements* with every stranded arrow redrawn onto its bindings.

    An arrow already sitting on its two elements is returned untouched, which is
    what keeps a hand-laid diagram — one drawn as an elbow or a curve — as it was
    drawn rather than flattened to a straight line.

    *previous* is the scene as last stored. With it the pass knows how far each element
    moved, so a stranded arrow keeps its route: it is carried along with elements that
    moved together (a dragged frame) and otherwise only its ends follow. Without it, or
    when its elements did not move, a stranded arrow is redrawn straight.
    """
    editor = SceneEditor(elements)
    old_bounds = _previous_bounds(previous)
    for arrow in editor.elements:
        if arrow.get("isDeleted") or arrow.get("type") != "arrow":
            continue
        source_id = (arrow.get("startBinding") or {}).get("elementId")
        target_id = (arrow.get("endBinding") or {}).get("elementId")
        if not source_id or not target_id:
            continue
        source = editor.by_id.get(str(source_id))
        target = editor.by_id.get(str(target_id))
        if not source or not target:
            continue
        if source.get("isDeleted") or target.get("isDeleted"):
            continue
        if is_stranded(arrow, source, target):
            moved = any(
                old_bounds.get(str(end_id), measure_bounds(end)) != measure_bounds(end)
                for end_id, end in ((source_id, source), (target_id, target))
            )
            editor.recalc_arrow(arrow, old_bounds if moved else None)
    return editor.elements


def _previous_bounds(
    previous: list[dict[str, Any]] | None,
) -> dict[str, Bounds]:
    return {
        str(element["id"]): measure_bounds(element)
        for element in previous or []
        if "id" in element
        and not element.get("isDeleted")
        and element.get("type") not in ("arrow", "line")
    }
