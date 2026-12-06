"""Mutable working copy of a scene during one atomic patch."""

from __future__ import annotations

import copy
from typing import Any

from board.scene.constants import (
    DEFAULT_GAP,
    FRAME_HEADER_PAD,
    FRAME_PAD,
)
from board.scene.elements import bump_element
from board.scene.errors import PatchError
from board.scene.geometry import (
    bounds_overlap,
    compute_edge_anchors,
    measure_bounds,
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
            return float(x), float(y)

        placement = (place or "").strip()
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
                raise PatchError(
                    f"unknown place directive {placement!r}; use right_of:<id>, left_of:<id>, "
                    "below:<id>, above:<id>, inside:<frame_id>, or auto"
                )
            return self.nudge_to_free_spot(
                center_x,
                center_y,
                width,
                height,
                frame_id=frame_id,
                step_y=height + 32.0,
            )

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
        existing = self.collect_active_boxes(exclude_frames=True, frame_id=frame_id)
        for _ in range(25):
            candidate = (center_x, center_y, center_x + width, center_y + height)
            if not any(bounds_overlap(candidate, box, padding=16.0) for box in existing):
                return round(center_x, 1), round(center_y, 1)
            center_y += step_y
        return round(center_x, 1), round(center_y, 1)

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

    def recalc_arrow(self, arrow: dict[str, Any]) -> None:
        source_id = (arrow.get("startBinding") or {}).get("elementId")
        target_id = (arrow.get("endBinding") or {}).get("elementId")
        if not source_id or not target_id:
            return
        source = self.by_id.get(str(source_id))
        target = self.by_id.get(str(target_id))
        if (
            not source
            or not target
            or source.get("isDeleted")
            or target.get("isDeleted")
        ):
            return
        (start_x, start_y), (end_x, end_y) = compute_edge_anchors(source, target)
        delta_x = round(end_x - start_x, 1)
        delta_y = round(end_y - start_y, 1)
        arrow["x"] = round(start_x, 1)
        arrow["y"] = round(start_y, 1)
        arrow["width"] = abs(delta_x)
        arrow["height"] = abs(delta_y)
        arrow["points"] = [[0, 0], [delta_x, delta_y]]
        bump_element(arrow)
        label = self.find_bound_text(arrow)
        if label:
            label["x"] = round(
                start_x + delta_x / 2.0 - float(label["width"]) / 2.0, 1
            )
            label["y"] = round(
                start_y + delta_y / 2.0 - float(label["height"]) / 2.0, 1
            )
            bump_element(label)

    def recalc_arrows_touching(self, element_id: str) -> None:
        for element in self.elements:
            if element.get("isDeleted") or element.get("type") != "arrow":
                continue
            source_id = (element.get("startBinding") or {}).get("elementId")
            target_id = (element.get("endBinding") or {}).get("elementId")
            if source_id == element_id or target_id == element_id:
                self.recalc_arrow(element)
