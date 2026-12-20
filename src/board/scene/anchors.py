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

from typing import Any

from board.scene.editor import SceneEditor
from board.scene.geometry import Bounds, measure_bounds

# A freshly drawn arrow ends 6 px clear of the edge of the element it is bound
# to (geometry.compute_edge_anchors). Further than this and the arrow has been
# left behind by a move rather than nudged by a person.
STRANDED_DISTANCE = 12.0


def _edge_distance(x: float, y: float, bounds: Bounds) -> float:
    x1, y1, x2, y2 = bounds
    dx = max(x1 - x, 0.0, x - x2)
    dy = max(y1 - y, 0.0, y - y2)
    return (dx * dx + dy * dy) ** 0.5


def _endpoints(arrow: dict[str, Any]) -> tuple[tuple[float, float], tuple[float, float]]:
    points = arrow.get("points") or [[0.0, 0.0], [0.0, 0.0]]
    origin_x = float(arrow.get("x") or 0.0)
    origin_y = float(arrow.get("y") or 0.0)
    return (
        (origin_x + float(points[0][0]), origin_y + float(points[0][1])),
        (origin_x + float(points[-1][0]), origin_y + float(points[-1][1])),
    )


def is_stranded(
    arrow: dict[str, Any],
    source: dict[str, Any],
    target: dict[str, Any],
) -> bool:
    """True when either end of *arrow* sits away from the element it is bound to."""
    start, end = _endpoints(arrow)
    return (
        _edge_distance(*start, measure_bounds(source)) > STRANDED_DISTANCE
        or _edge_distance(*end, measure_bounds(target)) > STRANDED_DISTANCE
    )


def reanchor_stranded_arrows(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return *elements* with every stranded arrow redrawn onto its bindings.

    An arrow already sitting on its two elements is returned untouched, which is
    what keeps a hand-laid diagram — one drawn as an elbow or a curve — as it was
    drawn rather than flattened to a straight line.
    """
    editor = SceneEditor(elements)
    for arrow in editor.elements:
        if arrow.get("isDeleted") or arrow.get("type") != "arrow":
            continue
        source_id = (arrow.get("startBinding") or {}).get("elementId")
        target_id = (arrow.get("endBinding") or {}).get("elementId")
        if not source_id or not target_id or str(source_id) == str(target_id):
            continue
        source = editor.by_id.get(str(source_id))
        target = editor.by_id.get(str(target_id))
        if not source or not target:
            continue
        if source.get("isDeleted") or target.get("isDeleted"):
            continue
        if is_stranded(arrow, source, target):
            editor.recalc_arrow(arrow)
    return editor.elements
