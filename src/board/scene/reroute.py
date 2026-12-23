"""Keep an arrow's route when the elements it is bound to move or resize.

A routed arrow (an elbow, a loop, a hand-drawn detour) carries waypoints that someone
chose. When an end element moves, only the ends have to follow: the arrow is translated
with its elements when both moved together, and otherwise the moved end slides to the same
side of its element while its neighbouring waypoint follows on the axis that keeps the
segment straight. A self loop keeps its shape outside the box through a monotone warp of
the box's old extent onto its new one.

Every function here is pure geometry on absolute scene coordinates. `None` from `reroute`
means "this route cannot be kept": the caller then redraws the arrow as a straight line.
"""

from __future__ import annotations

from typing import Any

from board.scene.geometry import Bounds

Point = tuple[float, float]

# Two coordinates closer than this are the same one (a segment is axis-aligned when its
# off-axis delta is below it).
EPSILON = 0.05


def arrow_points(arrow: dict[str, Any]) -> list[Point]:
    """The absolute scene points of *arrow*."""
    origin_x = float(arrow.get("x") or 0.0)
    origin_y = float(arrow.get("y") or 0.0)
    return [
        (origin_x + float(point[0]), origin_y + float(point[1]))
        for point in arrow.get("points") or []
        if isinstance(point, (list, tuple)) and len(point) >= 2
    ]


def label_anchor(points: list[Point]) -> Point:
    """Where Excalidraw centres an arrow's bound label.

    On the middle point for an odd count, between the two middle points for an even one:
    the middle of the middle segment, or the midpoint of a straight arrow.
    """
    count = len(points)
    if count % 2 == 1:
        return points[count // 2]
    first, second = points[count // 2 - 1], points[count // 2]
    return (first[0] + second[0]) / 2.0, (first[1] + second[1]) / 2.0


def reroute(
    points: list[Point],
    start_old: Bounds,
    start_new: Bounds,
    end_old: Bounds,
    end_new: Bounds,
    *,
    loop: bool,
) -> list[Point] | None:
    """The route of an arrow after its end elements moved from *old* to *new* bounds.

    Returns *points* itself when neither end element changed, and `None` when the route
    cannot be kept and the arrow should be redrawn as a straight line.
    """
    if len(points) < 2:
        return None
    start_changed = start_old != start_new
    end_changed = end_old != end_new
    if not start_changed and not end_changed:
        return points

    if loop:
        return _warp(points, start_old, start_new)

    start_shift = _translation(start_old, start_new)
    if start_shift is not None and start_shift == _translation(end_old, end_new):
        return [(x + start_shift[0], y + start_shift[1]) for x, y in points]

    if len(points) <= 2:
        return None

    moved = list(points)
    if start_changed:
        _follow(moved, points, 0, 1, start_old, start_new)
    if end_changed:
        _follow(moved, points, len(points) - 1, len(points) - 2, end_old, end_new)
    return moved if _keeps_shape(points, moved) else None


def _translation(old: Bounds, new: Bounds) -> tuple[float, float] | None:
    """The shift from *old* to *new* when the box only moved, else `None`."""
    if (
        abs((old[2] - old[0]) - (new[2] - new[0])) > EPSILON
        or abs((old[3] - old[1]) - (new[3] - new[1])) > EPSILON
    ):
        return None
    return round(new[0] - old[0], 3), round(new[1] - old[1], 3)


def _warp(points: list[Point], old: Bounds, new: Bounds) -> list[Point]:
    """Map *old* onto *new*, per axis, leaving the parts outside as rigid as they were.

    What lies left of (or above) the old box moves with its left (top) edge, what lies
    right of (below) it with its right (bottom) edge, and what lies inside is stretched.
    The map is monotone on each axis, so an axis-aligned segment stays axis-aligned and no
    segment can reverse.
    """

    def warp(value: float, old_low: float, old_high: float, new_low: float, new_high: float) -> float:
        if value <= old_low or old_high <= old_low:
            return value + (new_low - old_low)
        if value >= old_high:
            return value + (new_high - old_high)
        return new_low + (value - old_low) / (old_high - old_low) * (new_high - new_low)

    return [
        (
            warp(x, old[0], old[2], new[0], new[2]),
            warp(y, old[1], old[3], new[1], new[3]),
        )
        for x, y in points
    ]


def _follow(
    moved: list[Point],
    original: list[Point],
    index: int,
    neighbour: int,
    old: Bounds,
    new: Bounds,
) -> None:
    """Move the end at *index* to the same spot on *new* and drag its neighbour along."""
    end = original[index]
    target = _same_spot(end, old, new)
    moved[index] = target
    dx, dy = target[0] - end[0], target[1] - end[1]
    near = original[neighbour]
    segment_x, segment_y = near[0] - end[0], near[1] - end[1]
    current = moved[neighbour]
    if abs(segment_y) <= EPSILON:
        # A horizontal segment stays horizontal by sharing the end's new y.
        moved[neighbour] = (current[0], current[1] + dy)
    elif abs(segment_x) <= EPSILON:
        moved[neighbour] = (current[0] + dx, current[1])


def _same_spot(point: Point, old: Bounds, new: Bounds) -> Point:
    """*point* re-expressed on *new* at the side, distance and edge position it had on *old*."""
    x1, y1, x2, y2 = old
    outward = {
        "right": point[0] - x2,
        "left": x1 - point[0],
        "bottom": point[1] - y2,
        "top": y1 - point[1],
    }
    side = max(outward, key=lambda name: outward[name])
    gap = outward[side]
    nx1, ny1, nx2, ny2 = new
    if side in ("right", "left"):
        along = _fraction(point[1], y1, y2)
        y = ny1 + along * (ny2 - ny1)
        return (nx2 + gap if side == "right" else nx1 - gap), y
    along = _fraction(point[0], x1, x2)
    x = nx1 + along * (nx2 - nx1)
    return x, (ny2 + gap if side == "bottom" else ny1 - gap)


def _fraction(value: float, low: float, high: float) -> float:
    if high <= low:
        return 0.5
    return min(1.0, max(0.0, (value - low) / (high - low)))


def _keeps_shape(original: list[Point], moved: list[Point]) -> bool:
    """True when no segment reversed, and straight (axis-aligned) segments stayed straight."""
    for index in range(len(original) - 1):
        old_dx = original[index + 1][0] - original[index][0]
        old_dy = original[index + 1][1] - original[index][1]
        new_dx = moved[index + 1][0] - moved[index][0]
        new_dy = moved[index + 1][1] - moved[index][1]
        if abs(old_dx) <= EPSILON and abs(old_dy) <= EPSILON:
            continue
        if abs(old_dy) <= EPSILON and abs(new_dy) > EPSILON:
            return False
        if abs(old_dx) <= EPSILON and abs(new_dx) > EPSILON:
            return False
        if old_dx * new_dx + old_dy * new_dy <= 0.0:
            return False
    return True
