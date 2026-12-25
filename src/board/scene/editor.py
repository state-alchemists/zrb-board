"""Mutable working copy of a scene during one atomic patch."""

from __future__ import annotations

import copy
import math
import re
from typing import Any

from board.scene.constants import (
    DEFAULT_GAP,
    FRAME_HEADER_PAD,
    FRAME_PAD,
    PLACEMENT_PADDING,
    PLACEMENT_RINGS,
)
from board.scene.elements import bump_element
from board.scene.errors import PatchError
from board.scene.geometry import (
    Bounds,
    bounds_overlap,
    compute_edge_anchors,
    measure_bounds,
)
from board.scene.reroute import Point, arrow_points, label_anchor, reroute

_COORDINATE = re.compile(r"^(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)$")

_PLACE_HELP = (
    "unknown place directive {placement!r}; use right_of:<id>, left_of:<id>, "
    'below:<id>, above:<id>, inside:<frame_id>, "x,y", or auto'
)


def require_finite_point(x: float, y: float, source: str) -> tuple[float, float]:
    """`(x, y)` as floats, refusing a point no scene can hold.

    A decimal with enough digits becomes `inf` on the way through `float()`, and an infinite
    coordinate is written into the saved scene and then refused by the response encoder — the
    caller gets a 500 for a patch that has already landed.
    """
    point = (float(x), float(y))
    if not all(math.isfinite(value) for value in point):
        raise PatchError(f"{source} must be finite: {point[0]!r}, {point[1]!r}")
    return point


def parse_coordinate(placement: str) -> tuple[float, float] | None:
    """The corner a `place` string names when it holds a coordinate rather than a directive.

    `place` took directives alone — `right_of:<id>`, `auto` — and anything else fell through
    to `auto` without a word. A coordinate now reads as itself: `"352,1071"` is the top-left
    corner, the same as passing `x` and `y`. An empty string still means auto, and a coordinate
    too large to hold is refused rather than turned into `inf`.
    """
    match = _COORDINATE.match(placement.strip())
    if match is None:
        return None
    return require_finite_point(
        float(match.group(1)),
        float(match.group(2)),
        "the coordinate",
    )


class SceneEditor:
    """Track element identity, placement, and dependent updates for one patch."""

    def __init__(self, elements: list[dict[str, Any]]) -> None:
        self.elements: list[dict[str, Any]] = copy.deepcopy(elements)
        self.by_id: dict[str, dict[str, Any]] = {
            str(element["id"]): element
            for element in self.elements
            if "id" in element
        }
        self.taken: set[str] = set(self.by_id.keys())
        self.aliases: dict[str, str] = {}
        self.summary: list[str] = []
        # Elements that moved or resized, with their bounds before the first change, whose
        # arrows have not followed yet. Arrows follow once the run of updates is over, so
        # elements moved one after another by the same amount carry their arrows along
        # instead of dragging them across the board in between.
        self.pending_bounds: dict[str, Bounds] = {}

    def resolve_id(self, reference: str | None) -> str | None:
        if not reference:
            return None
        key = str(reference).strip()
        return self.aliases.get(key, key)

    def require_active(self, reference: str) -> dict[str, Any]:
        element_id = self.resolve_id(reference)
        element = self.by_id.get(element_id or "")
        if element is None or element.get("isDeleted"):
            raise PatchError(f"element {reference!r} not found")
        return element

    def add_element(self, element: dict[str, Any]) -> None:
        self.elements.append(element)
        self.by_id[str(element["id"])] = element

    def place_rectangle(
        self,
        width: float,
        height: float,
        *,
        x: float | None = None,
        y: float | None = None,
        place: str | None = None,
        frame_id: str | None = None,
        gap: float = DEFAULT_GAP,
    ) -> tuple[float, float]:
        if x is not None and y is not None:
            return require_finite_point(x, y, "x and y")

        placement = (place or "").strip()
        coordinate = parse_coordinate(placement)
        if coordinate is not None:
            return coordinate
        if ":" in placement:
            direction, _, target_reference = placement.partition(":")
            direction = direction.strip().lower()
            target = self.require_active(target_reference.strip())
            target_x1, target_y1, target_x2, target_y2 = measure_bounds(target)
            target_center_x = (target_x1 + target_x2) / 2.0
            target_center_y = (target_y1 + target_y2) / 2.0

            if direction == "inside":
                frame_id = str(target["id"])
                return self.place_inside_frame(target, width, height, gap=36.0)
            if direction == "right_of":
                center_x = target_x2 + gap
                center_y = target_center_y - height / 2.0
            elif direction == "left_of":
                center_x = target_x1 - gap - width
                center_y = target_center_y - height / 2.0
            elif direction == "below":
                center_x = target_center_x - width / 2.0
                center_y = target_y2 + gap
            elif direction == "above":
                center_x = target_center_x - width / 2.0
                center_y = target_y1 - gap - height
            else:
                raise PatchError(_PLACE_HELP.format(placement=placement))
            return self.nudge_to_free_spot(
                center_x,
                center_y,
                width,
                height,
                frame_id=frame_id,
                step_y=height + 32.0,
            )

        if placement and placement != "auto":
            raise PatchError(_PLACE_HELP.format(placement=placement))

        if frame_id:
            frame = self.require_active(frame_id)
            return self.place_inside_frame(frame, width, height, gap=36.0)

        boxes = self.collect_active_boxes(exclude_frames=False)
        if not boxes:
            return 80.0, 80.0
        max_x = max(box[2] for box in boxes)
        min_y = min(box[1] for box in boxes)
        return self.nudge_to_free_spot(
            max_x + gap,
            min_y,
            width,
            height,
            frame_id=None,
            step_y=height + 36.0,
        )

    def place_inside_frame(
        self, frame: dict[str, Any], width: float, height: float, gap: float = 36.0
    ) -> tuple[float, float]:
        frame_x = float(frame["x"])
        frame_y = float(frame["y"])
        frame_width = float(frame["width"])
        frame_id = str(frame["id"])
        children = self.collect_active_boxes(exclude_frames=True, frame_id=frame_id)
        if not children:
            return frame_x + FRAME_PAD, frame_y + FRAME_HEADER_PAD

        last_y = max(box[1] for box in children)
        row_boxes = [box for box in children if abs(box[1] - last_y) < 80]
        next_x = max(box[2] for box in row_boxes) + gap
        if next_x + width <= frame_x + max(frame_width, 720.0) - FRAME_PAD:
            return self.nudge_to_free_spot(
                next_x,
                last_y,
                width,
                height,
                frame_id=frame_id,
                step_y=height + gap,
            )
        max_y = max(box[3] for box in children)
        return self.nudge_to_free_spot(
            frame_x + FRAME_PAD,
            max_y + gap,
            width,
            height,
            frame_id=frame_id,
            step_y=height + gap,
        )

    def nudge_to_free_spot(
        self,
        center_x: float,
        center_y: float,
        width: float,
        height: float,
        *,
        frame_id: str | None,
        step_y: float,
    ) -> tuple[float, float]:
        """The nearest position at or after (x, y) that overlaps nothing on the board.

        Every active box counts, whichever frame it is in, and so does every frame but the
        one the element is placed in (or starts in), so a new element never lands on a
        neighbouring frame's cards. It steps down first, then searches a growing ring of
        positions around the start. If the board has no free spot in reach, the least
        overlapping position is returned and a warning joins the patch summary: an
        overlap is never silent.
        """
        obstacles = self.collect_active_boxes(exclude_frames=True)
        start_point = (center_x + width / 2.0, center_y + height / 2.0)
        for frame in self.elements:
            if frame.get("isDeleted") or frame.get("type") != "frame":
                continue
            frame_box = measure_bounds(frame)
            home = str(frame["id"]) == frame_id or (
                frame_box[0] <= start_point[0] <= frame_box[2]
                and frame_box[1] <= start_point[1] <= frame_box[3]
            )
            if not home:
                obstacles.append(frame_box)

        def crowded(x: float, y: float) -> bool:
            candidate = (x, y, x + width, y + height)
            return any(
                bounds_overlap(candidate, box, padding=PLACEMENT_PADDING)
                for box in obstacles
            )

        def overlap_area(x: float, y: float) -> float:
            candidate = (x, y, x + width, y + height)
            return sum(
                max(0.0, min(candidate[2], box[2]) - max(candidate[0], box[0]))
                * max(0.0, min(candidate[3], box[3]) - max(candidate[1], box[1]))
                for box in obstacles
            )

        step_x = width + DEFAULT_GAP / 2.0
        step_y = max(step_y, 1.0)
        candidates = [(center_x, center_y + row * step_y) for row in range(25)]
        ring_cells = [
            (col, row)
            for ring in range(1, PLACEMENT_RINGS + 1)
            for col in range(-ring, ring + 1)
            for row in range(-ring, ring + 1)
            if max(abs(col), abs(row)) == ring
        ]
        # Nearest ring first; within a ring prefer right and down over left and up.
        ring_cells.sort(
            key=lambda cell: (
                max(abs(cell[0]), abs(cell[1])),
                (cell[0] < 0) + (cell[1] < 0),
                abs(cell[0]) + abs(cell[1]),
            )
        )
        candidates += [
            (center_x + col * step_x, center_y + row * step_y) for col, row in ring_cells
        ]
        for x, y in candidates:
            if not crowded(x, y):
                return round(x, 1), round(y, 1)
        best_x, best_y = min(candidates, key=lambda point: overlap_area(*point))
        self.summary.append(
            f"! warning: no free spot for a {round(width)}x{round(height)} element near "
            f"({round(center_x)},{round(center_y)}); placed at ({round(best_x)},"
            f"{round(best_y)}) where it overlaps existing elements — move it, then call "
            "BoardValidate"
        )
        return round(best_x, 1), round(best_y, 1)

    def collect_active_boxes(
        self, exclude_frames: bool = True, frame_id: str | None = None
    ) -> list[tuple[float, float, float, float]]:
        boxes: list[tuple[float, float, float, float]] = []
        for element in self.elements:
            if element.get("isDeleted"):
                continue
            if element.get("type") in ("arrow", "line"):
                continue
            if element.get("type") == "text" and element.get("containerId"):
                continue
            if exclude_frames and element.get("type") == "frame":
                continue
            if frame_id is not None and element.get("frameId") != frame_id:
                continue
            boxes.append(measure_bounds(element))
        return boxes

    def expand_frame_to_fit(
        self, frame_id: str | None, element: dict[str, Any]
    ) -> None:
        if not frame_id:
            return
        frame = self.by_id.get(frame_id)
        if not frame or frame.get("isDeleted") or frame.get("type") != "frame":
            return
        element_x1, element_y1, element_x2, element_y2 = measure_bounds(element)
        frame_x1, frame_y1, frame_x2, frame_y2 = measure_bounds(frame)
        next_x1 = min(frame_x1, element_x1 - FRAME_PAD)
        next_y1 = min(frame_y1, element_y1 - FRAME_HEADER_PAD)
        next_x2 = max(frame_x2, element_x2 + FRAME_PAD)
        next_y2 = max(frame_y2, element_y2 + FRAME_PAD)
        if (next_x1, next_y1, next_x2, next_y2) != (
            frame_x1,
            frame_y1,
            frame_x2,
            frame_y2,
        ):
            frame["x"] = round(next_x1, 1)
            frame["y"] = round(next_y1, 1)
            frame["width"] = round(next_x2 - next_x1, 1)
            frame["height"] = round(next_y2 - next_y1, 1)
            bump_element(frame)

    def find_bound_text(self, container: dict[str, Any]) -> dict[str, Any] | None:
        for bound in container.get("boundElements") or []:
            if bound.get("type") == "text":
                child = self.by_id.get(str(bound.get("id", "")))
                if child and not child.get("isDeleted"):
                    return child
        return None

    def center_text_in(
        self, container: dict[str, Any], text_element: dict[str, Any]
    ) -> None:
        text_element["x"] = round(
            float(container["x"])
            + (float(container["width"]) - float(text_element["width"])) / 2.0,
            1,
        )
        text_element["y"] = round(
            float(container["y"])
            + (float(container["height"]) - float(text_element["height"])) / 2.0,
            1,
        )
        text_element["frameId"] = container.get("frameId")
        bump_element(text_element)

    def place_arrow_label(
        self,
        arrow: dict[str, Any],
        label: dict[str, Any],
        center: Point | None,
    ) -> None:
        """Seat *label* on *arrow* after its text changed, leaving the arrow's route alone.

        A label that was already placed keeps its *center*; a new one (no *center*) goes
        where Excalidraw puts it, on the middle of the arrow.
        """
        if center is None:
            points = arrow_points(arrow)
            center = label_anchor(points) if points else (0.0, 0.0)
        label["x"] = round(center[0] - float(label["width"]) / 2.0, 1)
        label["y"] = round(center[1] - float(label["height"]) / 2.0, 1)
        bump_element(label)

    def recalc_arrow(
        self,
        arrow: dict[str, Any],
        old_bounds: dict[str, Bounds] | None = None,
    ) -> bool:
        """Make *arrow* follow its bound elements; True when the arrow changed.

        With *old_bounds* (element id -> bounds before the move; an id left out did not
        move) the route is kept: see `board.scene.reroute`. When the route cannot be
        kept, or *old_bounds* is not given, a bound arrow is redrawn straight between the
        two edge anchors. A self loop has no straight form and is left alone then.
        """
        source_id = (arrow.get("startBinding") or {}).get("elementId")
        target_id = (arrow.get("endBinding") or {}).get("elementId")
        if not source_id or not target_id:
            return False
        source = self.by_id.get(str(source_id))
        target = self.by_id.get(str(target_id))
        if (
            not source
            or not target
            or source.get("isDeleted")
            or target.get("isDeleted")
        ):
            return False
        loop = str(source_id) == str(target_id)
        if old_bounds is not None:
            source_now, target_now = measure_bounds(source), measure_bounds(target)
            points = reroute(
                arrow_points(arrow),
                old_bounds.get(str(source_id), source_now),
                source_now,
                old_bounds.get(str(target_id), target_now),
                target_now,
                loop=loop,
            )
            if points is not None:
                return self._set_route(arrow, points, keep_label_offset=True)
        if loop:
            return False
        (start_x, start_y), (end_x, end_y) = compute_edge_anchors(source, target)
        return self._set_route(
            arrow,
            [(start_x, start_y), (end_x, end_y)],
            keep_label_offset=False,
        )

    def _set_route(
        self,
        arrow: dict[str, Any],
        points: list[Point],
        *,
        keep_label_offset: bool,
    ) -> bool:
        """Write *points* (absolute) into *arrow* and bring its label along."""
        before = arrow_points(arrow)
        points = [(round(x, 1), round(y, 1)) for x, y in points]
        if points == [(round(x, 1), round(y, 1)) for x, y in before]:
            return False
        start_x, start_y = points[0]
        relative = [[round(x - start_x, 1), round(y - start_y, 1)] for x, y in points]
        arrow["x"] = start_x
        arrow["y"] = start_y
        arrow["width"] = round(
            max(p[0] for p in relative) - min(p[0] for p in relative), 1
        )
        arrow["height"] = round(
            max(p[1] for p in relative) - min(p[1] for p in relative), 1
        )
        arrow["points"] = relative
        bump_element(arrow)
        label = self.find_bound_text(arrow)
        if label:
            anchor_x, anchor_y = label_anchor(points)
            offset_x = offset_y = 0.0
            if keep_label_offset and before:
                old_x, old_y = label_anchor(before)
                offset_x = float(label["x"]) + float(label["width"]) / 2.0 - old_x
                offset_y = float(label["y"]) + float(label["height"]) / 2.0 - old_y
            label["x"] = round(
                anchor_x + offset_x - float(label["width"]) / 2.0, 1
            )
            label["y"] = round(
                anchor_y + offset_y - float(label["height"]) / 2.0, 1
            )
            bump_element(label)
        return True

    def defer_arrows(self, element_id: str, old_bounds: Bounds) -> None:
        """Note that *element_id* changed bounds; `flush_arrows` moves its arrows."""
        self.pending_bounds.setdefault(element_id, old_bounds)

    def flush_arrows(self) -> None:
        """Move the arrows bound to every element noted by `defer_arrows`."""
        if not self.pending_bounds:
            return
        old_bounds, self.pending_bounds = self.pending_bounds, {}
        changed: list[str] = []
        for arrow in self.elements:
            if arrow.get("isDeleted") or arrow.get("type") != "arrow":
                continue
            ends = {
                (arrow.get("startBinding") or {}).get("elementId"),
                (arrow.get("endBinding") or {}).get("elementId"),
            }
            if ends & old_bounds.keys() and self.recalc_arrow(arrow, old_bounds):
                changed.append(str(arrow["id"]))
        if changed:
            self.summary.append(f"~ arrows followed: {', '.join(changed)}")

    def recalc_arrows_touching(
        self,
        element_id: str,
        old_bounds: dict[str, Bounds] | None = None,
    ) -> list[str]:
        """Update the arrows bound to *element_id*; the ids of those that changed."""
        changed: list[str] = []
        for element in self.elements:
            if element.get("isDeleted") or element.get("type") != "arrow":
                continue
            source_id = (element.get("startBinding") or {}).get("elementId")
            target_id = (element.get("endBinding") or {}).get("elementId")
            if source_id == element_id or target_id == element_id:
                if self.recalc_arrow(element, old_bounds):
                    changed.append(str(element["id"]))
        return changed
