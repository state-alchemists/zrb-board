"""Excalidraw scene builder, semantic patch engine, and relative/layered layout.

Instead of asking an LLM to emit 40-field Excalidraw JSON or do pixel arithmetic by hand,
`apply_patch` accepts concise semantic operations:

  - add_frame:    create a named region/frame for zooming and grouping
  - add_node:     create a box/ellipse/diamond/sticky/text with auto-sizing & bound text
  - add_note:     drop a sticky note beside a target node (with an optional dashed pointer)
  - add_markdown: create a rich Markdown card (tables, checklists, code, Mermaid diagrams)
  - connect:      create a bound arrow (with optional label) between two elements
  - update:       edit text, markdown, title, color, shape, frame membership, or position
  - delete:       soft-delete elements and clean up bound text/arrows
  - layout:       layered topological auto-layout (LR or TB) for a frame or list of nodes

Every generated element conforms to Excalidraw v2 so the browser renders, drags, binds,
and edits it natively.
"""

from __future__ import annotations

import copy
import hashlib
import random
import textwrap
import time
from collections import defaultdict
from typing import Any

PALETTE: dict[str, tuple[str, str]] = {
    # name -> (strokeColor, backgroundColor)
    "blue": ("#1971c2", "#d0ebff"),
    "green": ("#2f9e44", "#d3f9d8"),
    "yellow": ("#e67700", "#fff3bf"),
    "sticky": ("#e67700", "#fff3bf"),
    "red": ("#e03131", "#ffe3e3"),
    "pink": ("#c2255c", "#ffdeeb"),
    "purple": ("#6741d9", "#e5dbff"),
    "orange": ("#e8590c", "#ffe8cc"),
    "teal": ("#0c8599", "#c5f6fa"),
    "gray": ("#495057", "#f1f3f5"),
    "white": ("#1e1e1e", "#ffffff"),
    "transparent": ("#1e1e1e", "transparent"),
    "none": ("#1e1e1e", "transparent"),
}

DEFAULT_GAP = 72
FRAME_PAD = 40
FRAME_HEADER_PAD = 48
DEFAULT_FONT_SIZE = 18
LABEL_FONT_SIZE = 15
LINE_HEIGHT = 1.25
# FontFamily 5 is Excalifont in Excalidraw 0.18 (hand-drawn default).
DEFAULT_FONT_FAMILY = 5
MARKDOWN_EMBED_LINK = "https://zrb-board.local/markdown"


def is_markdown_card(el: dict[str, Any]) -> bool:
    """True when *el* is an Excalidraw embeddable storing a rich Markdown card."""
    if el.get("type") != "embeddable":
        return False
    custom = el.get("customData")
    return isinstance(custom, dict) and custom.get("kind") == "markdown"


def _estimate_markdown_size(title: str, markdown: str) -> tuple[float, float]:
    """Estimate a comfortable initial (width, height) for a Markdown card."""
    lines = markdown.splitlines() or [""]
    has_mermaid = "```mermaid" in markdown.lower()
    has_table = any("|" in line and "---" in line for line in lines)
    longest = max((len(line) for line in lines), default=20)
    if title:
        longest = max(longest, len(title) + 6)

    width = min(640.0, max(360.0, longest * 7.6 + 56.0))
    if has_table:
        width = max(width, 460.0)
    if has_mermaid:
        width = max(width, 500.0)

    mermaid_count = markdown.lower().count("```mermaid")
    height = 84.0 + len(lines) * 23.0 + mermaid_count * 210.0
    if has_table:
        height += 32.0
    height = min(560.0, max(200.0, height))
    return round(width, 1), round(height, 1)


class PatchError(ValueError):
    """A patch operation that could not be applied cleanly."""


def _now_ms() -> int:
    return int(time.time() * 1000)


def _seed_for(seed_key: str) -> int:
    return int(hashlib.sha256(seed_key.encode("utf-8")).hexdigest()[:8], 16) % 2_000_000_000


def _nonce() -> int:
    return random.randint(1, 2_000_000_000)


def _wrap_text(text: str, max_chars: int = 34) -> str:
    """Wrap long prose cleanly into lines while preserving intentional newlines."""
    out: list[str] = []
    for para in text.splitlines() or [""]:
        if not para.strip():
            out.append("")
            continue
        wrapped = textwrap.wrap(
            para,
            width=max_chars,
            break_long_words=False,
            break_on_hyphens=False,
        )
        out.extend(wrapped or [""])
    return "\n".join(out)


def _measure_text(text: str, font_size: int = DEFAULT_FONT_SIZE) -> tuple[float, float]:
    """Conservative bounding-box estimate so Excalidraw never clips generated text."""
    lines = text.splitlines() or [""]
    longest = max((len(line) for line in lines), default=1)
    char_w = font_size * 0.58
    width = max(48.0, longest * char_w + 12.0)
    height = max(font_size * LINE_HEIGHT, len(lines) * font_size * LINE_HEIGHT + 4.0)
    return round(width, 1), round(height, 1)


def _colors(name: str | None, default: str = "blue") -> tuple[str, str]:
    key = (name or default).strip().lower()
    if key in PALETTE:
        return PALETTE[key]
    if key.startswith("#"):
        return (key, "transparent")
    return PALETTE[default]


def _base_element(
    eid: str,
    etype: str,
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    stroke: str = "#1e1e1e",
    background: str = "transparent",
    fill_style: str = "solid",
    stroke_width: int = 2,
    stroke_style: str = "solid",
    roughness: int = 1,
    roundness: dict[str, Any] | None = None,
    frame_id: str | None = None,
) -> dict[str, Any]:
    return {
        "id": eid,
        "type": etype,
        "x": round(float(x), 1),
        "y": round(float(y), 1),
        "width": round(float(width), 1),
        "height": round(float(height), 1),
        "angle": 0,
        "strokeColor": stroke,
        "backgroundColor": background,
        "fillStyle": fill_style,
        "strokeWidth": stroke_width,
        "strokeStyle": stroke_style,
        "roughness": roughness,
        "opacity": 100,
        "groupIds": [],
        "frameId": frame_id,
        "roundness": roundness,
        "seed": _seed_for(eid),
        "version": 1,
        "versionNonce": _nonce(),
        "isDeleted": False,
        "boundElements": [],
        "updated": _now_ms(),
        "link": None,
        "locked": False,
    }


def _bump(el: dict[str, Any]) -> None:
    el["version"] = int(el.get("version", 1)) + 1
    el["versionNonce"] = _nonce()
    el["updated"] = _now_ms()


def _make_text(
    eid: str,
    text: str,
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    stroke: str = "#1e1e1e",
    font_size: int = DEFAULT_FONT_SIZE,
    align: str = "center",
    valign: str = "middle",
    container_id: str | None = None,
    frame_id: str | None = None,
) -> dict[str, Any]:
    el = _base_element(
        eid,
        "text",
        x,
        y,
        width,
        height,
        stroke=stroke,
        background="transparent",
        stroke_width=1,
        roughness=0,
        roundness=None,
        frame_id=frame_id,
    )
    el.update(
        {
            "text": text,
            "originalText": text,
            "fontSize": font_size,
            "fontFamily": DEFAULT_FONT_FAMILY,
            "textAlign": align,
            "verticalAlign": valign,
            "containerId": container_id,
            "autoResize": True,
            "lineHeight": LINE_HEIGHT,
        }
    )
    return el


def _bbox(el: dict[str, Any]) -> tuple[float, float, float, float]:
    """Axis-aligned (x1, y1, x2, y2) for any element (including negative-delta arrows)."""
    x = float(el.get("x", 0))
    y = float(el.get("y", 0))
    points = el.get("points")
    if isinstance(points, list) and points:
        xs = [x + float(p[0]) for p in points if isinstance(p, (list, tuple)) and len(p) >= 2]
        ys = [y + float(p[1]) for p in points if isinstance(p, (list, tuple)) and len(p) >= 2]
        if xs and ys:
            return min(xs), min(ys), max(xs), max(ys)
    w = float(el.get("width", 0))
    h = float(el.get("height", 0))
    return min(x, x + w), min(y, y + h), max(x, x + w), max(y, y + h)


def _overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float], pad: float = 16.0) -> bool:
    return not (
        a[2] + pad <= b[0]
        or b[2] + pad <= a[0]
        or a[3] + pad <= b[1]
        or b[3] + pad <= a[1]
    )


def _anchor_edge(src: dict[str, Any], dst: dict[str, Any]) -> tuple[tuple[float, float], tuple[float, float]]:
    """Compute clean edge-to-edge endpoints between two elements."""
    sx1, sy1, sx2, sy2 = _bbox(src)
    dx1, dy1, dx2, dy2 = _bbox(dst)
    scx, scy = (sx1 + sx2) / 2.0, (sy1 + sy2) / 2.0
    dcx, dcy = (dx1 + dx2) / 2.0, (dy1 + dy2) / 2.0
    vx, vy = dcx - scx, dcy - scy
    gap = 6.0

    if abs(vx) >= abs(vy):
        if vx >= 0:
            return (sx2 + gap, scy), (dx1 - gap, dcy)
        return (sx1 - gap, scy), (dx2 + gap, dcy)
    if vy >= 0:
        return (scx, sy2 + gap), (dcx, dy1 - gap)
    return (scx, sy1 - gap), (dcx, dy2 + gap)


def _unique_id(preferred: str | None, prefix: str, taken: set[str]) -> str:
    if preferred:
        clean = "".join(c if c.isalnum() or c in "_-" else "_" for c in preferred.strip())[:40]
        if clean and clean not in taken:
            taken.add(clean)
            return clean
        if clean:
            idx = 2
            while f"{clean}_{idx}" in taken:
                idx += 1
            chosen = f"{clean}_{idx}"
            taken.add(chosen)
            return chosen
    idx = 1
    while f"{prefix}{idx}" in taken:
        idx += 1
    chosen = f"{prefix}{idx}"
    taken.add(chosen)
    return chosen


class _SceneEditor:
    """Mutable working copy of a board's elements during one atomic patch."""

    def __init__(self, elements: list[dict[str, Any]]) -> None:
        self.elements: list[dict[str, Any]] = copy.deepcopy(elements)
        self.by_id: dict[str, dict[str, Any]] = {
            str(el["id"]): el for el in self.elements if "id" in el
        }
        self.taken: set[str] = set(self.by_id.keys())
        self.aliases: dict[str, str] = {}
        self.summary: list[str] = []

    def _resolve_id(self, ref: str | None) -> str | None:
        if not ref:
            return None
        key = str(ref).strip()
        return self.aliases.get(key, key)

    def _get_active(self, ref: str) -> dict[str, Any]:
        eid = self._resolve_id(ref)
        el = self.by_id.get(eid or "")
        if el is None or el.get("isDeleted"):
            raise PatchError(f"element {ref!r} not found")
        return el

    def _add(self, el: dict[str, Any]) -> None:
        self.elements.append(el)
        self.by_id[str(el["id"])] = el

    def _active_boxes(self, exclude_frames: bool = True, frame_id: str | None = None) -> list[tuple[float, float, float, float]]:
        boxes: list[tuple[float, float, float, float]] = []
        for el in self.elements:
            if el.get("isDeleted"):
                continue
            if el.get("type") in ("arrow", "line"):
                continue
            if el.get("type") == "text" and el.get("containerId"):
                continue
            if exclude_frames and el.get("type") == "frame":
                continue
            if frame_id is not None and el.get("frameId") != frame_id:
                continue
            boxes.append(_bbox(el))
        return boxes

    def _place_rect(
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

        place_str = (place or "").strip()
        if ":" in place_str:
            verb, _, target_ref = place_str.partition(":")
            verb = verb.strip().lower()
            target = self._get_active(target_ref.strip())
            tx1, ty1, tx2, ty2 = _bbox(target)
            tcx, tcy = (tx1 + tx2) / 2.0, (ty1 + ty2) / 2.0

            if verb == "inside":
                frame_id = str(target["id"])
                return self._place_inside_frame(target, width, height, gap=36.0)
            if verb == "right_of":
                cx, cy = tx2 + gap, tcy - height / 2.0
            elif verb == "left_of":
                cx, cy = tx1 - gap - width, tcy - height / 2.0
            elif verb == "below":
                cx, cy = tcx - width / 2.0, ty2 + gap
            elif verb == "above":
                cx, cy = tcx - width / 2.0, ty1 - gap - height
            else:
                raise PatchError(
                    f"unknown place directive {place_str!r}; use right_of:<id>, left_of:<id>, "
                    "below:<id>, above:<id>, inside:<frame_id>, or auto"
                )
            return self._nudge_free(cx, cy, width, height, frame_id=frame_id, step_y=height + 32.0)

        if frame_id:
            frame = self._get_active(frame_id)
            return self._place_inside_frame(frame, width, height, gap=36.0)

        # Auto-place cleanly without overlapping existing elements.
        boxes = self._active_boxes(exclude_frames=False)
        if not boxes:
            return 80.0, 80.0
        max_x = max(b[2] for b in boxes)
        min_y = min(b[1] for b in boxes)
        return self._nudge_free(max_x + gap, min_y, width, height, frame_id=None, step_y=height + 36.0)

    def _place_inside_frame(
        self, frame: dict[str, Any], width: float, height: float, gap: float = 36.0
    ) -> tuple[float, float]:
        fx, fy = float(frame["x"]), float(frame["y"])
        fw = float(frame["width"])
        fid = str(frame["id"])
        children = self._active_boxes(exclude_frames=True, frame_id=fid)
        if not children:
            return fx + FRAME_PAD, fy + FRAME_HEADER_PAD

        # Try placing to the right of the rightmost child on the last row, else start a new row.
        last_y = max(b[1] for b in children)
        row_boxes = [b for b in children if abs(b[1] - last_y) < 80]
        next_x = max(b[2] for b in row_boxes) + gap
        if next_x + width <= fx + max(fw, 720.0) - FRAME_PAD:
            return self._nudge_free(next_x, last_y, width, height, frame_id=fid, step_y=height + gap)
        max_y = max(b[3] for b in children)
        return self._nudge_free(fx + FRAME_PAD, max_y + gap, width, height, frame_id=fid, step_y=height + gap)

    def _nudge_free(
        self,
        cx: float,
        cy: float,
        width: float,
        height: float,
        *,
        frame_id: str | None,
        step_y: float,
    ) -> tuple[float, float]:
        existing = self._active_boxes(exclude_frames=True, frame_id=frame_id)
        for _ in range(25):
            cand = (cx, cy, cx + width, cy + height)
            if not any(_overlaps(cand, box, pad=16.0) for box in existing):
                return round(cx, 1), round(cy, 1)
            cy += step_y
        return round(cx, 1), round(cy, 1)

    def _expand_frame_for(self, frame_id: str | None, el: dict[str, Any]) -> None:
        if not frame_id:
            return
        frame = self.by_id.get(frame_id)
        if not frame or frame.get("isDeleted") or frame.get("type") != "frame":
            return
        ex1, ey1, ex2, ey2 = _bbox(el)
        fx1, fy1, fx2, fy2 = _bbox(frame)
        nx1 = min(fx1, ex1 - FRAME_PAD)
        ny1 = min(fy1, ey1 - FRAME_HEADER_PAD)
        nx2 = max(fx2, ex2 + FRAME_PAD)
        ny2 = max(fy2, ey2 + FRAME_PAD)
        if (nx1, ny1, nx2, ny2) != (fx1, fy1, fx2, fy2):
            frame["x"] = round(nx1, 1)
            frame["y"] = round(ny1, 1)
            frame["width"] = round(nx2 - nx1, 1)
            frame["height"] = round(ny2 - ny1, 1)
            _bump(frame)

    def _bound_text_of(self, container: dict[str, Any]) -> dict[str, Any] | None:
        for bound in container.get("boundElements") or []:
            if bound.get("type") == "text":
                child = self.by_id.get(str(bound.get("id", "")))
                if child and not child.get("isDeleted"):
                    return child
        return None

    def _center_text_in(self, container: dict[str, Any], text_el: dict[str, Any]) -> None:
        text_el["x"] = round(float(container["x"]) + (float(container["width"]) - float(text_el["width"])) / 2.0, 1)
        text_el["y"] = round(float(container["y"]) + (float(container["height"]) - float(text_el["height"])) / 2.0, 1)
        text_el["frameId"] = container.get("frameId")
        _bump(text_el)

    def _recompute_arrow(self, arrow: dict[str, Any]) -> None:
        src_id = (arrow.get("startBinding") or {}).get("elementId")
        dst_id = (arrow.get("endBinding") or {}).get("elementId")
        if not src_id or not dst_id:
            return
        src = self.by_id.get(str(src_id))
        dst = self.by_id.get(str(dst_id))
        if not src or not dst or src.get("isDeleted") or dst.get("isDeleted"):
            return
        (sx, sy), (dx, dy) = _anchor_edge(src, dst)
        vx, vy = round(dx - sx, 1), round(dy - sy, 1)
        arrow["x"] = round(sx, 1)
        arrow["y"] = round(sy, 1)
        arrow["width"] = abs(vx)
        arrow["height"] = abs(vy)
        arrow["points"] = [[0, 0], [vx, vy]]
        _bump(arrow)
        label = self._bound_text_of(arrow)
        if label:
            label["x"] = round(sx + vx / 2.0 - float(label["width"]) / 2.0, 1)
            label["y"] = round(sy + vy / 2.0 - float(label["height"]) / 2.0, 1)
            _bump(label)

    def _recompute_arrows_touching(self, eid: str) -> None:
        for el in self.elements:
            if el.get("isDeleted") or el.get("type") != "arrow":
                continue
            s = (el.get("startBinding") or {}).get("elementId")
            e = (el.get("endBinding") or {}).get("elementId")
            if s == eid or e == eid:
                self._recompute_arrow(el)

    # ------------------------------------------------------------------
    # Patch Operations
    # ------------------------------------------------------------------

    def op_add_frame(self, op: dict[str, Any]) -> None:
        requested_id = op.get("id")
        eid = _unique_id(requested_id, "f", self.taken)
        if requested_id:
            self.aliases[str(requested_id)] = eid
        title = str(op.get("title") or op.get("name") or eid).strip()
        width = float(op.get("width") or 640)
        height = float(op.get("height") or 420)
        x, y = self._place_rect(
            width,
            height,
            x=op.get("x"),
            y=op.get("y"),
            place=op.get("place"),
            gap=96.0,
        )
        frame = _base_element(
            eid,
            "frame",
            x,
            y,
            width,
            height,
            stroke="#868e96",
            background="transparent",
            stroke_width=2,
            roughness=0,
            roundness=None,
        )
        frame["name"] = title
        self._add(frame)
        self.summary.append(f'+ frame [{eid}] "{title}" at ({round(x)},{round(y)} {round(width)}x{round(height)})')

    def op_add_node(self, op: dict[str, Any]) -> None:
        requested_id = op.get("id")
        shape_raw = str(op.get("shape") or "rectangle").strip().lower()
        is_sticky = shape_raw == "sticky"
        etype = "rectangle" if is_sticky else shape_raw
        if etype not in ("rectangle", "ellipse", "diamond", "text"):
            raise PatchError(
                f"unsupported shape {shape_raw!r}; use rectangle, ellipse, diamond, sticky, or text"
            )
        prefix = "s" if is_sticky else ("t" if etype == "text" else "n")
        eid = _unique_id(requested_id, prefix, self.taken)
        if requested_id:
            self.aliases[str(requested_id)] = eid

        raw_text = str(op.get("text") or "").strip()
        font_size = int(op.get("font_size") or (16 if is_sticky else DEFAULT_FONT_SIZE))
        wrapped = _wrap_text(raw_text, max_chars=28 if is_sticky else 34) if raw_text else ""
        tw, th = _measure_text(wrapped, font_size) if wrapped else (80.0, 28.0)

        frame_ref = op.get("frame")
        frame_id = self._resolve_id(frame_ref) if frame_ref else None
        place = op.get("place")
        if not frame_id and isinstance(place, str) and place.strip().lower().startswith("inside:"):
            frame_id = self._resolve_id(place.split(":", 1)[1].strip())
        if frame_id:
            frame_el = self._get_active(frame_id)
            if frame_el.get("type") != "frame":
                raise PatchError(f"{frame_ref!r} is not a frame")

        if etype == "text":
            stroke, _ = _colors(op.get("color"), default="transparent")
            width = float(op.get("width") or tw)
            height = float(op.get("height") or th)
            x, y = self._place_rect(width, height, x=op.get("x"), y=op.get("y"), place=place, frame_id=frame_id)
            text_el = _make_text(
                eid,
                wrapped or "text",
                x,
                y,
                width,
                height,
                stroke=stroke,
                font_size=font_size,
                align="left",
                valign="top",
                container_id=None,
                frame_id=frame_id,
            )
            self._add(text_el)
            self._expand_frame_for(frame_id, text_el)
            self.summary.append(f'+ text [{eid}] "{wrapped[:36]}" at ({round(x)},{round(y)})')
            return

        default_color = "sticky" if is_sticky else "blue"
        stroke, bg = _colors(op.get("color"), default=default_color)
        pad_x = 44.0 if etype in ("diamond", "ellipse") else 32.0
        pad_y = 36.0 if etype == "diamond" else 24.0
        min_w = 180.0 if is_sticky else 140.0
        min_h = 84.0 if is_sticky else 60.0
        width = float(op.get("width") or max(min_w, tw + pad_x))
        height = float(op.get("height") or max(min_h, th + pad_y))
        x, y = self._place_rect(width, height, x=op.get("x"), y=op.get("y"), place=place, frame_id=frame_id)

        roundness = {"type": 3} if etype == "rectangle" else ({"type": 2} if etype == "diamond" else None)
        container = _base_element(
            eid,
            etype,
            x,
            y,
            width,
            height,
            stroke=stroke,
            background=bg,
            fill_style="solid",
            stroke_width=1 if is_sticky else 2,
            roughness=1,
            roundness=roundness,
            frame_id=frame_id,
        )
        if is_sticky:
            container["customData"] = {"role": "sticky"}
        self._add(container)

        if wrapped:
            tid = _unique_id(f"{eid}_text", "t", self.taken)
            tx = x + (width - tw) / 2.0
            ty = y + (height - th) / 2.0
            text_el = _make_text(
                tid,
                wrapped,
                tx,
                ty,
                tw,
                th,
                stroke="#1e1e1e",
                font_size=font_size,
                align="left" if is_sticky else "center",
                valign="middle",
                container_id=eid,
                frame_id=frame_id,
            )
            container["boundElements"].append({"id": tid, "type": "text"})
            self._add(text_el)

        self._expand_frame_for(frame_id, container)
        kind_label = "sticky" if is_sticky else etype
        short = " ".join(raw_text.split())[:36]
        self.summary.append(
            f'+ {kind_label} [{eid}] "{short}" at ({round(x)},{round(y)} {round(width)}x{round(height)})'
        )

    def op_add_note(self, op: dict[str, Any]) -> None:
        """Drop a sticky note beside a target element (with an optional dashed pointer)."""
        target_ref = op.get("target")
        note_op = {
            "id": op.get("id"),
            "shape": "sticky",
            "text": op.get("text") or op.get("note") or "",
            "color": op.get("color") or "yellow",
            "frame": op.get("frame"),
            "x": op.get("x"),
            "y": op.get("y"),
            "place": op.get("place") or (f"right_of:{target_ref}" if target_ref else "auto"),
        }
        if target_ref and not note_op["frame"]:
            target = self._get_active(str(target_ref))
            if target.get("frameId"):
                note_op["frame"] = target["frameId"]
        before = len(self.elements)
        self.op_add_node(note_op)
        if target_ref and op.get("pointer", True):
            # Find the sticky container we just created.
            sticky = self.elements[before]
            self.op_connect(
                {
                    "from": str(sticky["id"]),
                    "to": str(target_ref),
                    "style": "dashed",
                    "color": "orange",
                }
            )

    def op_add_markdown(self, op: dict[str, Any]) -> None:
        """Create a rich Markdown card (tables, checklists, code blocks, Mermaid diagrams)."""
        requested_id = op.get("id")
        eid = _unique_id(requested_id, "md", self.taken)
        if requested_id:
            self.aliases[str(requested_id)] = eid

        raw_md = op.get("markdown")
        if raw_md is None:
            raw_md = op.get("content") if "content" in op else op.get("text", "")
        markdown = str(raw_md or "").strip("\n")
        title = str(op.get("title") or "").strip()
        if not title and not markdown:
            raise PatchError("add_markdown requires 'markdown' (or 'title')")

        frame_ref = op.get("frame")
        frame_id = self._resolve_id(str(frame_ref)) if frame_ref else None
        if frame_id and frame_id not in self.by_id:
            raise PatchError(f"frame {frame_ref!r} not found")

        est_w, est_h = _estimate_markdown_size(title, markdown)
        width = round(max(180.0, float(op.get("width") or est_w)), 1)
        height = round(max(120.0, float(op.get("height") or est_h)), 1)

        color_name = str(op.get("color") or "white").strip().lower()
        stroke, bg = _colors(color_name, default="white")
        if color_name == "white":
            stroke = "#ced4da"

        x, y = self._place_rect(
            width,
            height,
            x=op.get("x"),
            y=op.get("y"),
            place=op.get("place"),
            frame_id=frame_id,
        )

        card = _base_element(
            eid,
            "embeddable",
            x,
            y,
            width,
            height,
            stroke=stroke,
            background=bg,
            fill_style="solid",
            stroke_width=1,
            roughness=0,
            roundness={"type": 3},
            frame_id=frame_id,
        )
        card["link"] = MARKDOWN_EMBED_LINK
        card["customData"] = {
            "kind": "markdown",
            "title": title,
            "markdown": markdown,
        }
        self._add(card)
        self._expand_frame_for(frame_id, card)

        label = title or (markdown.splitlines()[0].lstrip("# ").strip() if markdown else eid)
        short = " ".join(label.split())[:36]
        self.summary.append(
            f'+ markdown [{eid}] "{short}" at ({round(x)},{round(y)} {round(width)}x{round(height)})'
        )

    def op_connect(self, op: dict[str, Any]) -> None:
        src_ref = op.get("from") or op.get("source")
        dst_ref = op.get("to") or op.get("target")
        if not src_ref or not dst_ref:
            raise PatchError("connect requires 'from' and 'to' element ids")
        src = self._get_active(str(src_ref))
        dst = self._get_active(str(dst_ref))
        requested_id = op.get("id")
        eid = _unique_id(requested_id, "e", self.taken)
        if requested_id:
            self.aliases[str(requested_id)] = eid

        (sx, sy), (dx, dy) = _anchor_edge(src, dst)
        vx, vy = round(dx - sx, 1), round(dy - sy, 1)
        stroke, _ = _colors(op.get("color"), default="transparent")
        style = str(op.get("style") or "solid").strip().lower()
        if style not in ("solid", "dashed", "dotted"):
            style = "solid"

        frame_id = src.get("frameId") if src.get("frameId") == dst.get("frameId") else None
        arrow = _base_element(
            eid,
            "arrow",
            sx,
            sy,
            abs(vx),
            abs(vy),
            stroke=stroke,
            background="transparent",
            stroke_width=2,
            stroke_style=style,
            roughness=1,
            roundness={"type": 2},
            frame_id=frame_id,
        )
        arrow.update(
            {
                "points": [[0, 0], [vx, vy]],
                "lastCommittedPoint": None,
                "startBinding": {"elementId": str(src["id"]), "focus": 0, "gap": 4},
                "endBinding": {"elementId": str(dst["id"]), "focus": 0, "gap": 4},
                "startArrowhead": None,
                "endArrowhead": "arrow",
                "elbowed": False,
            }
        )
        self._add(arrow)

        for endpoint in (src, dst):
            bound = list(endpoint.get("boundElements") or [])
            bound.append({"id": eid, "type": "arrow"})
            endpoint["boundElements"] = bound
            _bump(endpoint)

        label_text = str(op.get("label") or "").strip()
        if label_text:
            lid = _unique_id(f"{eid}_label", "t", self.taken)
            lw, lh = _measure_text(label_text, LABEL_FONT_SIZE)
            label_el = _make_text(
                lid,
                label_text,
                sx + vx / 2.0 - lw / 2.0,
                sy + vy / 2.0 - lh / 2.0,
                lw,
                lh,
                stroke=stroke,
                font_size=LABEL_FONT_SIZE,
                align="center",
                valign="middle",
                container_id=eid,
                frame_id=frame_id,
            )
            arrow["boundElements"].append({"id": lid, "type": "text"})
            self._add(label_el)

        quoted = f' "{label_text}"' if label_text else ""
        self.summary.append(f"+ arrow [{eid}] {src['id']} -> {dst['id']}{quoted}")

    def op_update(self, op: dict[str, Any]) -> None:
        ref = op.get("id")
        if not ref:
            raise PatchError("update requires 'id'")
        el = self._get_active(str(ref))
        eid = str(el["id"])

        if is_markdown_card(el):
            custom = dict(el.get("customData") or {})
            custom["kind"] = "markdown"
            if "title" in op and op["title"] is not None:
                custom["title"] = str(op["title"]).strip()
            if "markdown" in op and op["markdown"] is not None:
                custom["markdown"] = str(op["markdown"])
            elif "content" in op and op["content"] is not None:
                custom["markdown"] = str(op["content"])
            elif "text" in op and op["text"] is not None:
                custom["markdown"] = str(op["text"])
            el["customData"] = custom
            if not el.get("link"):
                el["link"] = MARKDOWN_EMBED_LINK
        elif "title" in op and el.get("type") == "frame":
            el["name"] = str(op["title"]).strip()

        if "color" in op and op["color"]:
            stroke, bg = _colors(str(op["color"]))
            el["strokeColor"] = stroke
            if el.get("type") not in ("arrow", "line", "text", "frame"):
                el["backgroundColor"] = bg

        if "shape" in op and op["shape"] and not is_markdown_card(el):
            new_shape = str(op["shape"]).strip().lower()
            if new_shape in ("rectangle", "ellipse", "diamond"):
                el["type"] = new_shape
                el["roundness"] = (
                    {"type": 3} if new_shape == "rectangle" else ({"type": 2} if new_shape == "diamond" else None)
                )

        if "frame" in op:
            new_frame = op["frame"]
            if new_frame in (None, "", "none"):
                el["frameId"] = None
            else:
                target_frame = self._get_active(str(new_frame))
                el["frameId"] = str(target_frame["id"])

        if "text" in op and op["text"] is not None and not is_markdown_card(el):
            new_text = str(op["text"]).strip()
            if el.get("type") == "frame":
                el["name"] = new_text
            elif el.get("type") == "text":
                wrapped = _wrap_text(new_text)
                tw, th = _measure_text(wrapped, int(el.get("fontSize") or DEFAULT_FONT_SIZE))
                el["text"] = wrapped
                el["originalText"] = wrapped
                el["width"] = tw
                el["height"] = th
            else:
                wrapped = _wrap_text(new_text)
                child = self._bound_text_of(el)
                fs = int((child or {}).get("fontSize") or DEFAULT_FONT_SIZE)
                tw, th = _measure_text(wrapped, fs)
                if child is None:
                    tid = _unique_id(f"{eid}_text", "t", self.taken)
                    child = _make_text(
                        tid,
                        wrapped,
                        float(el["x"]),
                        float(el["y"]),
                        tw,
                        th,
                        container_id=eid,
                        frame_id=el.get("frameId"),
                    )
                    el["boundElements"] = [*(el.get("boundElements") or []), {"id": tid, "type": "text"}]
                    self._add(child)
                else:
                    child["text"] = wrapped
                    child["originalText"] = wrapped
                    child["width"] = tw
                    child["height"] = th
                if el.get("type") != "arrow":
                    el["width"] = round(max(float(el["width"]), tw + 32.0), 1)
                    el["height"] = round(max(float(el["height"]), th + 24.0), 1)
                    self._center_text_in(el, child)
                else:
                    self._recompute_arrow(el)

        if "width" in op and op["width"] is not None:
            el["width"] = round(float(op["width"]), 1)
        if "height" in op and op["height"] is not None:
            el["height"] = round(float(op["height"]), 1)

        if "place" in op or "x" in op or "y" in op:
            old_x, old_y = float(el["x"]), float(el["y"])
            nx, ny = self._place_rect(
                float(el["width"]),
                float(el["height"]),
                x=op.get("x") if "x" in op else (None if "place" in op else old_x),
                y=op.get("y") if "y" in op else (None if "place" in op else old_y),
                place=op.get("place"),
                frame_id=el.get("frameId"),
            )
            el["x"], el["y"] = nx, ny

        _bump(el)
        child = self._bound_text_of(el)
        if child and el.get("type") != "arrow":
            self._center_text_in(el, child)
        self._recompute_arrows_touching(eid)
        self._expand_frame_for(el.get("frameId"), el)
        self.summary.append(f"~ updated [{eid}]")

    def op_delete(self, op: dict[str, Any]) -> None:
        raw_ids = op.get("ids") if "ids" in op else ([op["id"]] if "id" in op else [])
        if not raw_ids:
            raise PatchError("delete requires 'ids' (list of element ids)")
        targets = {self._resolve_id(str(i)) or str(i) for i in raw_ids}
        removed: list[str] = []

        for eid in list(targets):
            el = self.by_id.get(eid)
            if not el or el.get("isDeleted"):
                continue
            el["isDeleted"] = True
            _bump(el)
            removed.append(eid)
            # Also soft-delete bound text and arrows attached to this element.
            for bound in el.get("boundElements") or []:
                bid = str(bound.get("id", ""))
                other = self.by_id.get(bid)
                if other and not other.get("isDeleted"):
                    if bound.get("type") == "text":
                        other["isDeleted"] = True
                        _bump(other)
                    elif bound.get("type") == "arrow":
                        other["isDeleted"] = True
                        _bump(other)
                        arrow_label = self._bound_text_of(other)
                        if arrow_label:
                            arrow_label["isDeleted"] = True
                            _bump(arrow_label)

        if removed:
            self.summary.append(f"- deleted {', '.join(f'[{i}]' for i in removed)}")

    def op_layout(self, op: dict[str, Any]) -> None:
        """Layered topological auto-layout (LR or TB) for a frame or selected node ids."""
        frame_ref = op.get("frame")
        frame_id = self._resolve_id(str(frame_ref)) if frame_ref else None
        direction = str(op.get("direction") or "LR").strip().upper()
        gap = float(op.get("gap") or DEFAULT_GAP)

        if op.get("ids"):
            nodes = [self._get_active(str(i)) for i in op["ids"]]
        elif frame_id:
            frame_el = self._get_active(frame_id)
            if frame_el.get("type") != "frame":
                raise PatchError(f"{frame_ref!r} is not a frame")
            nodes = [
                el
                for el in self.elements
                if not el.get("isDeleted")
                and el.get("frameId") == frame_id
                and el.get("type") not in ("arrow", "line", "frame")
                and not (el.get("type") == "text" and el.get("containerId"))
            ]
        else:
            nodes = [
                el
                for el in self.elements
                if not el.get("isDeleted")
                and el.get("type") not in ("arrow", "line", "frame")
                and not (el.get("type") == "text" and el.get("containerId"))
            ]

        if not nodes:
            return

        node_ids = {str(n["id"]) for n in nodes}
        adj: dict[str, list[str]] = defaultdict(list)
        indeg: dict[str, int] = {nid: 0 for nid in node_ids}
        for el in self.elements:
            if el.get("isDeleted") or el.get("type") != "arrow":
                continue
            s = (el.get("startBinding") or {}).get("elementId")
            e = (el.get("endBinding") or {}).get("elementId")
            if s in node_ids and e in node_ids and s != e:
                adj[s].append(e)
                indeg[e] += 1

        # Kahn topological layering; cycles fall back gracefully into subsequent layers.
        layers: list[list[str]] = []
        remaining = set(node_ids)
        while remaining:
            ready = sorted([nid for nid in remaining if indeg[nid] <= 0])
            if not ready:
                ready = [min(remaining)]
            layers.append(ready)
            for nid in ready:
                remaining.remove(nid)
                for nxt in adj.get(nid, []):
                    if nxt in remaining:
                        indeg[nxt] -= 1

        if frame_id:
            frame = self.by_id[frame_id]
            origin_x = float(frame["x"]) + FRAME_PAD
            origin_y = float(frame["y"]) + FRAME_HEADER_PAD
        else:
            origin_x = min(float(n["x"]) for n in nodes)
            origin_y = min(float(n["y"]) for n in nodes)

        cursor_major = origin_x if direction == "LR" else origin_y
        for layer in layers:
            layer_els = [self.by_id[nid] for nid in layer]
            cursor_minor = origin_y if direction == "LR" else origin_x
            max_span = 0.0
            for el in layer_els:
                w, h = float(el["width"]), float(el["height"])
                if direction == "LR":
                    el["x"], el["y"] = round(cursor_major, 1), round(cursor_minor, 1)
                    cursor_minor += h + gap * 0.75
                    max_span = max(max_span, w)
                else:
                    el["x"], el["y"] = round(cursor_minor, 1), round(cursor_major, 1)
                    cursor_minor += w + gap * 0.75
                    max_span = max(max_span, h)
                _bump(el)
                child = self._bound_text_of(el)
                if child:
                    self._center_text_in(el, child)
            cursor_major += max_span + gap

        for nid in node_ids:
            self._recompute_arrows_touching(nid)

        if frame_id:
            frame = self.by_id[frame_id]
            xs1 = [float(self.by_id[nid]["x"]) for nid in node_ids]
            ys1 = [float(self.by_id[nid]["y"]) for nid in node_ids]
            xs2 = [float(self.by_id[nid]["x"]) + float(self.by_id[nid]["width"]) for nid in node_ids]
            ys2 = [float(self.by_id[nid]["y"]) + float(self.by_id[nid]["height"]) for nid in node_ids]
            frame["x"] = round(min(xs1) - FRAME_PAD, 1)
            frame["y"] = round(min(ys1) - FRAME_HEADER_PAD, 1)
            frame["width"] = round(max(xs2) - frame["x"] + FRAME_PAD, 1)
            frame["height"] = round(max(ys2) - frame["y"] + FRAME_PAD, 1)
            _bump(frame)

        scope = f"frame [{frame_id}]" if frame_id else f"{len(nodes)} nodes"
        self.summary.append(f"~ laid out {scope} ({direction})")


def apply_patch(
    elements: list[dict[str, Any]], ops: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Apply a list of semantic patch operations to *elements* atomically."""
    if not isinstance(ops, list) or not ops:
        raise PatchError("ops must be a non-empty list of operations")
    editor = _SceneEditor(elements)
    dispatch = {
        "add_frame": editor.op_add_frame,
        "add_node": editor.op_add_node,
        "add_note": editor.op_add_note,
        "add_markdown": editor.op_add_markdown,
        "connect": editor.op_connect,
        "update": editor.op_update,
        "delete": editor.op_delete,
        "layout": editor.op_layout,
    }
    for idx, op in enumerate(ops):
        if not isinstance(op, dict):
            raise PatchError(f"op[{idx}] must be an object")
        kind = str(op.get("op") or "").strip().lower()
        handler = dispatch.get(kind)
        if handler is None:
            allowed = ", ".join(sorted(dispatch))
            raise PatchError(f"op[{idx}] has unknown op {kind!r}; expected one of: {allowed}")
        handler(op)
    return editor.elements, editor.summary
