"""Geometry checks over a scene: what an agent cannot see on a rendered board.

Pure functions over the element list. `validate_scene` returns `Finding`s, each FAIL
(the board is broken: elements on top of each other, a child outside its frame, an arrow
bound to nothing, a card whose content does not fit) or WARN (it renders, but reads badly:
an arrow label on a card, an arrow through a stranger, crossing arrows, small text).
`render_report` turns them into the markdown `BoardValidate` returns.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from board.scene.elements import is_markdown_card
from board.scene.geometry import Bounds, measure_bounds
from board.scene.text import estimate_markdown_height

FAIL = "FAIL"
WARN = "WARN"

# Two boxes overlap only when the shared area is wider and taller than this (scene units).
OVERLAP_TOLERANCE = 2.0
# A child may poke out of its frame by this much before it counts as outside.
FRAME_TOLERANCE = 1.0
# An arrow has to run this far through a box (scene units) to count as passing through it.
ARROW_THROUGH_MIN_LENGTH = 6.0
# Arrow crossings are a proper intersection away from both ends by this fraction.
CROSSING_END_MARGIN = 0.02
# How many crossing pairs one finding names.
CROSSING_LISTED = 3
# A measured card body may exceed the card by this much (scene units) before it overflows.
CONTENT_HEIGHT_TOLERANCE = 1.0
# An estimate is a guess, so it has to exceed the card by this factor before it warns.
CONTENT_ESTIMATE_SLACK = 1.1
# Readability: the window a board is read in, the text size worth reading at, and the
# smallest on-screen size of that text before it warns.
READ_WINDOW_WIDTH = 1440.0
READ_TEXT_UNITS = 16.0
MIN_READABLE_PX = 8.0
# How many findings a rendered report lists per severity before it folds the rest.
REPORT_LINES_PER_SECTION = 60

_NOT_NODES = ("arrow", "line", "frame", "magicframe", "freedraw", "selection")


@dataclass(frozen=True, slots=True)
class Finding:
    severity: str
    code: str
    ids: tuple[str, ...]
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "ids": list(self.ids),
            "message": self.message,
        }


class UnknownScope(ValueError):
    """A scope token names neither a frame nor an element on the board."""


def validate_scene(
    elements: list[dict[str, Any]], scope: str | list[str] | None = None
) -> list[Finding]:
    """Check the active elements; with a *scope*, keep findings that involve it.

    *scope* is a frame id, an element id, or a comma list of them (a list works too); a
    frame stands for itself and everything inside it. Empty means the whole board.
    """
    active = [el for el in elements if isinstance(el, dict) and not el.get("isDeleted")]
    by_id = {str(el["id"]): el for el in active if "id" in el}
    findings: list[Finding] = []
    findings += _check_overlaps(active, by_id)
    findings += _check_frames(active, by_id)
    findings += _check_bindings(active, by_id)
    findings += _check_arrow_labels(active, by_id)
    findings += _check_arrows_through_nodes(active, by_id)
    findings += _check_crossings(active)
    findings += _check_text_overflow(active, by_id)
    findings += _check_card_overflow(active, by_id)
    findings += _check_readability(active, by_id)
    findings.sort(key=lambda f: 0 if f.severity == FAIL else 1)
    wanted = _scope_ids(active, by_id, scope)
    if wanted is None:
        return findings
    return [f for f in findings if wanted.intersection(f.ids)]


def changed_ids(
    before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> set[str]:
    """Ids of active elements in *after* that are new or differ from *before*."""
    old = {str(el["id"]): el for el in before if "id" in el}
    return {
        str(el["id"])
        for el in after
        if "id" in el and not el.get("isDeleted") and old.get(str(el["id"])) != el
    }


def patch_findings(
    before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> list[Finding]:
    """The findings of *after* that involve an element this patch created or changed."""
    touched = changed_ids(before, after)
    if not touched:
        return []
    return [f for f in validate_scene(after) if touched.intersection(f.ids)]


def scene_counts(elements: list[dict[str, Any]]) -> dict[str, int]:
    active = [el for el in elements if not el.get("isDeleted")]
    return {
        "elements": len(active),
        "frames": sum(1 for el in active if el.get("type") == "frame"),
        "arrows": sum(1 for el in active if el.get("type") == "arrow"),
    }


def render_report(
    name: str, rev: str, elements: list[dict[str, Any]], scope: str = ""
) -> str:
    """The markdown `BoardValidate` returns: FAIL section, WARN section, a count line."""
    findings = validate_scene(elements, scope)
    counts = scene_counts(elements)
    fails = [f for f in findings if f.severity == FAIL]
    warns = [f for f in findings if f.severity == WARN]
    scope_note = f", scope {scope.strip()}" if scope.strip() else ""
    lines = [f"# Validation of {name} (rev {rev}{scope_note})"]
    for title, group in (("FAIL", fails), ("WARN", warns)):
        if not group:
            continue
        lines += ["", f"## {title} ({len(group)})", ""]
        lines += [_finding_line(f) for f in group[:REPORT_LINES_PER_SECTION]]
        if len(group) > REPORT_LINES_PER_SECTION:
            lines.append(f"- … and {len(group) - REPORT_LINES_PER_SECTION} more")
    verdict = "PASS" if not fails else "NOT PASSING"
    lines += [
        "",
        f"{verdict}: {counts['elements']} elements, {counts['frames']} frames, "
        f"{counts['arrows']} arrows checked — {len(fails)} FAIL, {len(warns)} WARN",
    ]
    return "\n".join(lines)


def _finding_line(finding: Finding) -> str:
    return f"- [{', '.join(finding.ids)}] {finding.message}" if finding.ids else (
        f"- {finding.message}"
    )


def _scope_ids(
    active: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
    scope: str | list[str] | None,
) -> set[str] | None:
    if isinstance(scope, str):
        tokens = [t.strip() for t in scope.split(",") if t.strip()]
    else:
        tokens = [str(t).strip() for t in (scope or []) if str(t).strip()]
    if not tokens:
        return None
    unknown = [t for t in tokens if t not in by_id]
    if unknown:
        raise UnknownScope(
            f"scope names no frame or element on the board: {', '.join(unknown)}"
        )
    wanted: set[str] = set(tokens)
    for el in active:
        if el.get("frameId") in wanted and by_id.get(str(el.get("frameId")), {}).get(
            "type"
        ) == "frame":
            wanted.add(str(el["id"]))
    return wanted


# --- element classes -------------------------------------------------------------


def _is_node(el: dict[str, Any]) -> bool:
    if el.get("type") in _NOT_NODES:
        return False
    # A diagram group region is drawn behind its members on purpose, like a frame:
    # its members, their labels and the arrows between them sit on it by design.
    if (el.get("customData") or {}).get("role") == "group":
        return False
    return not (el.get("type") == "text" and el.get("containerId"))


def _box(el: dict[str, Any]) -> Bounds:
    return measure_bounds(el)


def _overlap_size(a: Bounds, b: Bounds) -> tuple[float, float]:
    return min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])


def _overlaps(a: Bounds, b: Bounds) -> bool:
    width, height = _overlap_size(a, b)
    return width > OVERLAP_TOLERANCE and height > OVERLAP_TOLERANCE


def _label(el: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> str:
    text = ""
    if el.get("type") == "text":
        text = str(el.get("text") or "")
    elif el.get("type") == "frame":
        text = str(el.get("name") or "")
    elif is_markdown_card(el):
        custom = el.get("customData") or {}
        text = str(custom.get("title") or custom.get("markdown") or "")
    else:
        for bound in el.get("boundElements") or []:
            child = by_id.get(str(bound.get("id", "")))
            if bound.get("type") == "text" and child and not child.get("isDeleted"):
                text = str(child.get("text") or "")
                break
    text = " ".join(text.split())
    short = text if len(text) <= 28 else text[:27] + "…"
    return f"{el.get('id')} \"{short}\"" if short else str(el.get("id"))


def _share_group(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return bool(set(a.get("groupIds") or []) & set(b.get("groupIds") or []))


# --- FAIL checks -----------------------------------------------------------------


def _check_overlaps(
    active: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> list[Finding]:
    findings: list[Finding] = []
    nodes = [el for el in active if _is_node(el)]
    boxes = [_box(el) for el in nodes]
    for i, first in enumerate(nodes):
        for j in range(i + 1, len(nodes)):
            second = nodes[j]
            if _share_group(first, second) or not _overlaps(boxes[i], boxes[j]):
                continue
            width, height = _overlap_size(boxes[i], boxes[j])
            findings.append(
                Finding(
                    FAIL,
                    "overlap",
                    (str(first["id"]), str(second["id"])),
                    f"{_label(first, by_id)} overlaps {_label(second, by_id)} "
                    f"({round(width)}x{round(height)} units)",
                )
            )
    frames = [el for el in active if el.get("type") == "frame"]
    for i, first in enumerate(frames):
        for second in frames[i + 1 :]:
            if _overlaps(_box(first), _box(second)):
                findings.append(
                    Finding(
                        FAIL,
                        "frame_overlap",
                        (str(first["id"]), str(second["id"])),
                        f"frame {_label(first, by_id)} overlaps frame "
                        f"{_label(second, by_id)}",
                    )
                )
    return findings


def _check_frames(
    active: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> list[Finding]:
    findings: list[Finding] = []
    for el in active:
        frame_id = el.get("frameId")
        if not frame_id or el.get("type") == "frame":
            continue
        frame = by_id.get(str(frame_id))
        if frame is None or frame.get("type") != "frame":
            findings.append(
                Finding(
                    FAIL,
                    "frame_missing",
                    (str(el["id"]),),
                    f"{_label(el, by_id)} belongs to frame {frame_id}, which does not exist",
                )
            )
            continue
        x1, y1, x2, y2 = _box(el)
        fx1, fy1, fx2, fy2 = _box(frame)
        pad = FRAME_TOLERANCE
        if x1 < fx1 - pad or y1 < fy1 - pad or x2 > fx2 + pad or y2 > fy2 + pad:
            findings.append(
                Finding(
                    FAIL,
                    "outside_frame",
                    (str(el["id"]), str(frame["id"])),
                    f"{_label(el, by_id)} lies outside its frame {_label(frame, by_id)}",
                )
            )
    return findings


def _check_bindings(
    active: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> list[Finding]:
    findings: list[Finding] = []
    for el in active:
        if el.get("type") != "arrow":
            continue
        for end, key in (("start", "startBinding"), ("end", "endBinding")):
            binding = el.get(key)
            if not isinstance(binding, dict) or not binding.get("elementId"):
                continue
            target = str(binding["elementId"])
            if target not in by_id:
                findings.append(
                    Finding(
                        FAIL,
                        "binding_missing",
                        (str(el["id"]),),
                        f"arrow {el['id']} {end} is bound to {target}, which is missing "
                        "or deleted",
                    )
                )
    return findings


def _check_card_overflow(
    active: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> list[Finding]:
    findings: list[Finding] = []
    for el in active:
        if not is_markdown_card(el):
            continue
        height = float(el.get("height") or 0)
        custom = el.get("customData") or {}
        measured = custom.get("contentHeight")
        if isinstance(measured, (int, float)) and not isinstance(measured, bool):
            if measured > height + CONTENT_HEIGHT_TOLERANCE:
                findings.append(
                    Finding(
                        FAIL,
                        "card_overflow",
                        (str(el["id"]),),
                        f"card {_label(el, by_id)}: content {round(measured)} taller "
                        f"than card {round(height)}",
                    )
                )
            continue
        estimate = estimate_markdown_height(
            str(custom.get("title") or ""),
            str(custom.get("markdown") or ""),
            float(el.get("width") or 0),
        )
        if estimate > height * CONTENT_ESTIMATE_SLACK:
            findings.append(
                Finding(
                    WARN,
                    "card_overflow_estimated",
                    (str(el["id"]),),
                    f"card {_label(el, by_id)}: content looks taller than the card "
                    f"(estimated {round(estimate)} vs {round(height)})",
                )
            )
    return findings


# --- WARN checks -----------------------------------------------------------------


def _check_text_overflow(
    active: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> list[Finding]:
    findings: list[Finding] = []
    for el in active:
        container = by_id.get(str(el.get("containerId") or ""))
        if el.get("type") != "text" or container is None:
            continue
        if container.get("type") == "arrow":
            continue
        tx1, ty1, tx2, ty2 = _box(el)
        cx1, cy1, cx2, cy2 = _box(container)
        pad = OVERLAP_TOLERANCE
        if tx1 < cx1 - pad or ty1 < cy1 - pad or tx2 > cx2 + pad or ty2 > cy2 + pad:
            findings.append(
                Finding(
                    WARN,
                    "text_overflow",
                    (str(container["id"]), str(el["id"])),
                    f"text of {_label(container, by_id)} overflows its shape",
                )
            )
    return findings


def _check_arrow_labels(
    active: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> list[Finding]:
    findings: list[Finding] = []
    nodes = [el for el in active if _is_node(el)]
    for el in active:
        container = by_id.get(str(el.get("containerId") or ""))
        if el.get("type") != "text" or container is None or container.get("type") != "arrow":
            continue
        box = _box(el)
        for node in nodes:
            if _overlaps(box, _box(node)):
                findings.append(
                    Finding(
                        WARN,
                        "label_on_node",
                        (str(el["id"]), str(container["id"]), str(node["id"])),
                        f"label {_label(el, by_id)} of arrow {container['id']} sits on "
                        f"{_label(node, by_id)}",
                    )
                )
    return findings


def _path(arrow: dict[str, Any]) -> list[tuple[float, float]]:
    x = float(arrow.get("x", 0))
    y = float(arrow.get("y", 0))
    points = [
        (x + float(p[0]), y + float(p[1]))
        for p in (arrow.get("points") or [])
        if isinstance(p, (list, tuple)) and len(p) >= 2
    ]
    if len(points) >= 2:
        return points
    x1, y1, x2, y2 = _box(arrow)
    return [(x1, y1), (x2, y2)]


def _clipped_length(
    start: tuple[float, float], end: tuple[float, float], box: Bounds
) -> float:
    """Length of the part of segment start-end inside *box* (Liang-Barsky)."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, start[0] - box[0]),
        (dx, box[2] - start[0]),
        (-dy, start[1] - box[1]),
        (dy, box[3] - start[1]),
    ):
        if p == 0:
            if q < 0:
                return 0.0
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 >= t1:
            return 0.0
    return (t1 - t0) * math.hypot(dx, dy)


def _check_arrows_through_nodes(
    active: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> list[Finding]:
    findings: list[Finding] = []
    nodes = [el for el in active if _is_node(el)]
    for arrow in active:
        if arrow.get("type") != "arrow":
            continue
        bound = {
            str((arrow.get(key) or {}).get("elementId") or "")
            for key in ("startBinding", "endBinding")
        }
        path = _path(arrow)
        for node in nodes:
            if str(node["id"]) in bound:
                continue
            box = _box(node)
            length = sum(
                _clipped_length(a, b, box) for a, b in zip(path, path[1:])
            )
            if length > ARROW_THROUGH_MIN_LENGTH:
                findings.append(
                    Finding(
                        WARN,
                        "arrow_through_node",
                        (str(arrow["id"]), str(node["id"])),
                        f"arrow {arrow['id']} passes through {_label(node, by_id)}, "
                        "which it is not bound to",
                    )
                )
    return findings


def _segments_cross(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> bool:
    rx, ry = a2[0] - a1[0], a2[1] - a1[1]
    sx, sy = b2[0] - b1[0], b2[1] - b1[1]
    denom = rx * sy - ry * sx
    if abs(denom) < 1e-9:
        return False
    qx, qy = b1[0] - a1[0], b1[1] - a1[1]
    t = (qx * sy - qy * sx) / denom
    u = (qx * ry - qy * rx) / denom
    lo, hi = CROSSING_END_MARGIN, 1.0 - CROSSING_END_MARGIN
    return lo < t < hi and lo < u < hi


def _check_crossings(active: list[dict[str, Any]]) -> list[Finding]:
    arrows = [el for el in active if el.get("type") == "arrow"]
    paths = [_path(a) for a in arrows]
    per_frame: dict[str, list[tuple[str, str]]] = {}
    for i, first in enumerate(arrows):
        for j in range(i + 1, len(arrows)):
            second = arrows[j]
            if not any(
                _segments_cross(a1, a2, b1, b2)
                for a1, a2 in zip(paths[i], paths[i][1:])
                for b1, b2 in zip(paths[j], paths[j][1:])
            ):
                continue
            same = first.get("frameId") == second.get("frameId")
            key = str(first.get("frameId") or "") if same else ""
            per_frame.setdefault(key, []).append((str(first["id"]), str(second["id"])))
    findings: list[Finding] = []
    for frame_id, pairs in per_frame.items():
        ids = tuple(dict.fromkeys(i for pair in pairs for i in pair))
        listed = ", ".join(f"{a}×{b}" for a, b in pairs[:CROSSING_LISTED])
        more = f", +{len(pairs) - CROSSING_LISTED} more" if len(pairs) > CROSSING_LISTED else ""
        where = f"in frame {frame_id}" if frame_id else "outside any one frame"
        findings.append(
            Finding(
                WARN,
                "arrow_crossings",
                ids,
                f"{len(pairs)} arrow crossing{'s' if len(pairs) != 1 else ''} {where} "
                f"({listed}{more})",
            )
        )
    return findings


def _readability(width: float) -> tuple[float, float]:
    scale = READ_WINDOW_WIDTH / width if width > 0 else 1.0
    return scale, READ_TEXT_UNITS * scale


def _check_readability(
    active: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> list[Finding]:
    findings: list[Finding] = []
    for frame in (el for el in active if el.get("type") == "frame"):
        x1, _, x2, _ = _box(frame)
        scale, px = _readability(x2 - x1)
        if px < MIN_READABLE_PX:
            findings.append(
                Finding(
                    WARN,
                    "unreadable_frame",
                    (str(frame["id"]),),
                    f"frame {_label(frame, by_id)} is {round(x2 - x1)} wide: fitting it "
                    f"to a {round(READ_WINDOW_WIDTH)} px window scales to {scale:.0%}, "
                    f"so {round(READ_TEXT_UNITS)}-unit text is {px:.1f} px "
                    f"(below {round(MIN_READABLE_PX)} px)",
                )
            )
    drawn = [el for el in active if el.get("type") != "selection"]
    if drawn:
        boxes = [_box(el) for el in drawn]
        width = max(b[2] for b in boxes) - min(b[0] for b in boxes)
        scale, px = _readability(width)
        if px < MIN_READABLE_PX:
            findings.append(
                Finding(
                    WARN,
                    "unreadable_board",
                    (),
                    f"the whole board is {round(width)} wide: fit-to-screen in a "
                    f"{round(READ_WINDOW_WIDTH)} px window scales to {scale:.0%}, so "
                    f"{round(READ_TEXT_UNITS)}-unit text is {px:.1f} px "
                    f"(below {round(MIN_READABLE_PX)} px)",
                )
            )
    return findings
