"""Geometry helpers shared by placement, connection, and layout operations."""

from __future__ import annotations

from typing import Any

Bounds = tuple[float, float, float, float]


def compute_edge_anchors(
    source: dict[str, Any], target: dict[str, Any]
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Compute clean edge-to-edge endpoints between two elements."""
    source_x1, source_y1, source_x2, source_y2 = measure_bounds(source)
    target_x1, target_y1, target_x2, target_y2 = measure_bounds(target)
    source_center_x = (source_x1 + source_x2) / 2.0
    source_center_y = (source_y1 + source_y2) / 2.0
    target_center_x = (target_x1 + target_x2) / 2.0
    target_center_y = (target_y1 + target_y2) / 2.0
    delta_x = target_center_x - source_center_x
    delta_y = target_center_y - source_center_y
    gap = 6.0

    if abs(delta_x) >= abs(delta_y):
        if delta_x >= 0:
            return (source_x2 + gap, source_center_y), (target_x1 - gap, target_center_y)
        return (source_x1 - gap, source_center_y), (target_x2 + gap, target_center_y)
    if delta_y >= 0:
        return (source_center_x, source_y2 + gap), (target_center_x, target_y1 - gap)
    return (source_center_x, source_y1 - gap), (target_center_x, target_y2 + gap)


def measure_bounds(element: dict[str, Any]) -> Bounds:
    """Axis-aligned (x1, y1, x2, y2) for any element, including negative deltas."""
    x = float(element.get("x", 0))
    y = float(element.get("y", 0))
    points = element.get("points")
    if isinstance(points, list) and points:
        point_bounds = _measure_point_bounds(x, y, points)
        if point_bounds is not None:
            return point_bounds
    width = float(element.get("width", 0))
    height = float(element.get("height", 0))
    return min(x, x + width), min(y, y + height), max(x, x + width), max(y, y + height)


def bounds_overlap(first: Bounds, second: Bounds, padding: float = 16.0) -> bool:
    return not (
        first[2] + padding <= second[0]
        or second[2] + padding <= first[0]
        or first[3] + padding <= second[1]
        or second[3] + padding <= first[1]
    )


def create_unique_id(preferred: str | None, prefix: str, taken: set[str]) -> str:
    """Return *preferred* when it is free, otherwise a stable unique fallback."""
    if preferred:
        cleaned = "".join(
            char if char.isalnum() or char in "_-" else "_"
            for char in preferred.strip()
        )[:40]
        if cleaned and cleaned not in taken:
            taken.add(cleaned)
            return cleaned
        if cleaned:
            index = 2
            while f"{cleaned}_{index}" in taken:
                index += 1
            chosen = f"{cleaned}_{index}"
            taken.add(chosen)
            return chosen
    index = 1
    while f"{prefix}{index}" in taken:
        index += 1
    chosen = f"{prefix}{index}"
    taken.add(chosen)
    return chosen


def _measure_point_bounds(
    x: float, y: float, points: list[Any]
) -> Bounds | None:
    xs = [
        x + float(point[0])
        for point in points
        if isinstance(point, (list, tuple)) and len(point) >= 2
    ]
    ys = [
        y + float(point[1])
        for point in points
        if isinstance(point, (list, tuple)) and len(point) >= 2
    ]
    if not xs or not ys:
        return None
    return min(xs), min(ys), max(xs), max(ys)
