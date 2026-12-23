"""Token-efficient spatial digests for an LLM reading an Excalidraw board.

Two tiered views mirror how a person zooms in and out:

  - `build_map`:  macro overview — frames, BlurryShape lines (id, type, short label,
                  integer bounds), edges, spatially clustered freehand sketches, and
                  recent change deltas. Typically 50-80x smaller than raw Excalidraw JSON.
  - `build_zoom`: focused inspection of one frame, element (plus its neighborhood),
                  list of ids, or bounding box `x,y,w,h` — full untruncated text,
                  geometry, bindings, and local file paths for pasted images / snapshots.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

from board.store import Board

NEARBY_PADDING = 64.0
SKETCH_CLUSTER_GAP = 80.0
_CHECKBOX_DONE_RE = re.compile(r"^\s*[-*+]\s+\[[xX]\]", re.MULTILINE)
_CHECKBOX_OPEN_RE = re.compile(r"^\s*[-*+]\s+\[ \]", re.MULTILINE)
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*\|", re.MULTILINE)


def _is_markdown_card(el: dict[str, Any]) -> bool:
    if el.get("type") != "embeddable":
        return False
    custom = el.get("customData")
    return isinstance(custom, dict) and custom.get("kind") == "markdown"


def _is_board_card(el: dict[str, Any]) -> bool:
    if el.get("type") != "embeddable":
        return False
    custom = el.get("customData")
    return isinstance(custom, dict) and custom.get("kind") == "board"


def _board_target(el: dict[str, Any]) -> str:
    custom = el.get("customData") or {}
    return str(custom.get("board") or "").strip()


def _markdown_title(el: dict[str, Any]) -> str:
    custom = el.get("customData") or {}
    title = str(custom.get("title") or "").strip()
    if title:
        return title
    md = str(custom.get("markdown") or "")
    for line in md.splitlines():
        clean = line.strip().lstrip("#").strip()
        if clean:
            return clean
    return ""


def _markdown_summary(md: str) -> str:
    """Compact feature descriptor for BoardMap (tables, mermaid, checklists, lines)."""
    tags: list[str] = []
    if _TABLE_SEP_RE.search(md):
        tags.append("table")
    if "```mermaid" in md.lower():
        tags.append("mermaid")
    done = len(_CHECKBOX_DONE_RE.findall(md))
    todo = len(_CHECKBOX_OPEN_RE.findall(md))
    if done + todo > 0:
        tags.append(f"checklist {done}/{done + todo}")
    non_mermaid_fences = md.count("```") // 2 - md.lower().count("```mermaid")
    if non_mermaid_fences > 0:
        tags.append("code")
    line_count = len([ln for ln in md.splitlines() if ln.strip()])
    tags.append(f"{line_count} line(s)")
    return ", ".join(tags)


# Same tolerance the browser uses before it re-records a measurement
# (frontend/src/helpers.js CONTENT_HEIGHT_TOLERANCE): below it, sub-pixel
# rounding is not overflow.
_OVERFLOW_TOLERANCE = 2.0


def _content_height(el: dict[str, Any]) -> float | None:
    """The browser-measured content height of a markdown card, if recorded."""
    value = (el.get("customData") or {}).get("contentHeight")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value > 0 else None


def _fit_note(el: dict[str, Any], *, full: bool) -> str:
    """` [fits]` / ` [overflows: content 940 > card 560]` from the browser's real
    rendered height. Nothing when unmeasured, except ` [unmeasured]` in a zoom."""
    content = _content_height(el)
    if content is None:
        return " [unmeasured]" if full else ""
    card = float(el.get("height", 0))
    if content - card > _OVERFLOW_TOLERANCE:
        return f" [overflows: content {round(content)} > card {round(card)}]"
    return " [fits]"


def _markdown_fence(md: str) -> str:
    fence = "~~~~"
    while fence in md:
        fence += "~"
    return fence


def _bbox(el: dict[str, Any]) -> tuple[float, float, float, float]:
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


def _intersects(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    pad: float = 0.0,
) -> bool:
    return not (
        a[2] + pad < b[0]
        or b[2] + pad < a[0]
        or a[3] + pad < b[1]
        or b[3] + pad < a[1]
    )


def _fmt_box(box: tuple[float, float, float, float]) -> str:
    x1, y1, x2, y2 = box
    return f"({round(x1)},{round(y1)} {round(x2 - x1)}x{round(y2 - y1)})"


def _label_of(el: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> str:
    if _is_markdown_card(el):
        return _markdown_title(el)
    if _is_board_card(el):
        custom = el.get("customData") or {}
        return str(custom.get("title") or _board_target(el)).strip()
    etype = el.get("type")
    if (el.get("customData") or {}).get("role") == "group":
        return str((el.get("customData") or {}).get("title") or "").strip()
    if etype == "frame":
        return str(el.get("name") or "").strip()
    if etype == "text":
        return str(el.get("text") or "").strip()
    for bound in el.get("boundElements") or []:
        if bound.get("type") == "text":
            child = by_id.get(str(bound.get("id", "")))
            if child and not child.get("isDeleted"):
                return str(child.get("text") or "").strip()
    return ""


def _short(text: str, limit: int = 64) -> str:
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1] + "…"


def _shape_kind(el: dict[str, Any]) -> str:
    if _is_markdown_card(el):
        return "markdown"
    if _is_board_card(el):
        return "board"
    etype = str(el.get("type", "shape"))
    custom = el.get("customData") or {}
    if custom.get("role") == "sticky":
        return "sticky"
    if custom.get("role") == "group":
        return "group"
    if etype == "rectangle" and str(el.get("backgroundColor", "")).lower() in ("#fff3bf", "#ffec99", "#ffe066"):
        return "sticky"
    if etype == "rectangle":
        return "rect"
    if etype == "embeddable":
        return "embed"
    return etype


def _cluster_sketches(
    strokes: list[dict[str, Any]],
    shapes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group spatially close freedraw strokes into compact clusters."""
    if not strokes:
        return []
    boxes = [_bbox(s) for s in strokes]
    visited = [False] * len(strokes)
    clusters: list[dict[str, Any]] = []

    for i in range(len(strokes)):
        if visited[i]:
            continue
        stack = [i]
        visited[i] = True
        members: list[int] = []
        while stack:
            cur = stack.pop()
            members.append(cur)
            for j in range(len(strokes)):
                if not visited[j] and _intersects(boxes[cur], boxes[j], pad=SKETCH_CLUSTER_GAP):
                    visited[j] = True
                    stack.append(j)
        cbox = (
            min(boxes[m][0] for m in members),
            min(boxes[m][1] for m in members),
            max(boxes[m][2] for m in members),
            max(boxes[m][3] for m in members),
        )
        near_ids = [
            str(sh["id"])
            for sh in shapes
            if _intersects(cbox, _bbox(sh), pad=NEARBY_PADDING)
        ]
        clusters.append(
            {
                "id": f"sketch_{len(clusters) + 1}",
                "count": len(members),
                "ids": [str(strokes[m]["id"]) for m in members],
                "box": cbox,
                "near": near_ids[:8],
            }
        )
    return clusters


def _nearest_shape(
    point: tuple[float, float], shapes: list[dict[str, Any]], max_dist: float = 64.0
) -> str | None:
    px, py = point
    best_id: str | None = None
    best_d = max_dist
    for sh in shapes:
        x1, y1, x2, y2 = _bbox(sh)
        dx = max(x1 - px, 0.0, px - x2)
        dy = max(y1 - py, 0.0, py - y2)
        d = (dx * dx + dy * dy) ** 0.5
        if d <= best_d:
            best_d = d
            best_id = str(sh["id"])
    return best_id


def _format_connection(
    arrow: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
    shapes: list[dict[str, Any]],
) -> str:
    eid = str(arrow["id"])
    label = _short(_label_of(arrow, by_id), 40)
    src = (arrow.get("startBinding") or {}).get("elementId")
    dst = (arrow.get("endBinding") or {}).get("elementId")
    approx = False
    points = arrow.get("points") or []
    ax, ay = float(arrow.get("x", 0)), float(arrow.get("y", 0))
    if not src and points:
        src = _nearest_shape((ax + float(points[0][0]), ay + float(points[0][1])), shapes)
        if src:
            approx = True
    if not dst and len(points) >= 2:
        dst = _nearest_shape((ax + float(points[-1][0]), ay + float(points[-1][1])), shapes)
        if dst:
            approx = True

    src_str = f"[{src}]" if src else f"({round(ax)},{round(ay)})"
    if dst:
        dst_str = f"[{dst}]"
    elif len(points) >= 2:
        dst_str = f"({round(ax + float(points[-1][0]))},{round(ay + float(points[-1][1]))})"
    else:
        dst_str = "(?)"

    if approx:
        mid = f'~"{label}"~>' if label else "~~>"
    else:
        mid = f'--"{label}"-->' if label else "-->"
    return f"- [{eid}] {src_str} {mid} {dst_str}"


def _format_node_line(
    el: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
    files: dict[str, dict[str, Any]],
    sketch_clusters: list[dict[str, Any]],
    *,
    full: bool = False,
) -> str:
    eid = str(el["id"])
    kind = _shape_kind(el)
    box = _bbox(el)
    if kind == "image":
        file_id = str(el.get("fileId") or "")
        asset_id = (files.get(file_id) or {}).get("assetId", file_id or "?")
        overlaid = [
            f"{c['count']} stroke(s)"
            for c in sketch_clusters
            if eid in c["near"]
        ]
        overlay_note = f", overlaid: {', '.join(overlaid)}" if overlaid else ""
        return f"- [{eid}] image {_fmt_box(box)} [asset: {asset_id}{overlay_note}]"

    if kind == "markdown":
        custom = el.get("customData") or {}
        title = _short(_markdown_title(el), 64)
        md = str(custom.get("markdown") or "")
        quoted = f' "{title}"' if title else ""
        if not full:
            return (
                f"- [{eid}] markdown{quoted} {_fmt_box(box)} "
                f"[{_markdown_summary(md)}]{_fit_note(el, full=False)}"
            )
        if not md.strip():
            return (
                f"- [{eid}] markdown{quoted} {_fmt_box(box)}"
                f"{_fit_note(el, full=True)} (empty)"
            )
        fence = _markdown_fence(md)
        body = "\n    ".join(md.splitlines())
        return (
            f"- [{eid}] markdown{quoted} {_fmt_box(box)}{_fit_note(el, full=True)}:"
            f"\n    {fence}markdown\n    {body}\n    {fence}"
        )

    if kind == "board":
        custom = el.get("customData") or {}
        title = _short(str(custom.get("title") or "").strip(), 64)
        target = _board_target(el) or "(no board named)"
        quoted = f' "{title}"' if title else ""
        return f"- [{eid}] board{quoted} -> {target} {_fmt_box(box)}"

    raw_label = _label_of(el, by_id)
    label = raw_label if full else _short(raw_label, 64)
    if full and "\n" in label:
        indented = "\n    ".join(label.splitlines())
        return f"- [{eid}] {kind} {_fmt_box(box)}:\n    {indented}"
    quoted = f' "{label}"' if label else ""
    return f"- [{eid}] {kind}{quoted} {_fmt_box(box)}"


def build_map(
    board: Board,
    events: list[dict[str, Any]] | None = None,
    snapshots: list[dict[str, Any]] | None = None,
) -> str:
    """Compact macro overview of the board (BlurryShape + frames + edges + sketch clusters)."""
    active = board.active_elements()
    by_id = {str(e["id"]): e for e in active if "id" in e}

    frames = [e for e in active if e.get("type") == "frame"]
    arrows = [e for e in active if e.get("type") in ("arrow", "line")]
    strokes = [e for e in active if e.get("type") == "freedraw"]
    images = [e for e in active if e.get("type") == "image"]
    markdown_cards = [e for e in active if _is_markdown_card(e)]
    board_cards = [e for e in active if _is_board_card(e)]
    nodes = [
        e
        for e in active
        if e.get("type") not in ("frame", "arrow", "line", "freedraw")
        and not (e.get("type") == "text" and e.get("containerId"))
    ]

    sketches = _cluster_sketches(strokes, nodes)
    shape_count = len(nodes) - len(images) - len(markdown_cards) - len(board_cards)
    count_parts = [
        f"{shape_count} shape(s)",
        f"{len(arrows)} arrow(s)",
        f"{len(frames)} frame(s)",
    ]
    if markdown_cards:
        count_parts.append(f"{len(markdown_cards)} markdown card(s)")
    if board_cards:
        count_parts.append(f"{len(board_cards)} board card(s)")
    count_parts.extend([f"{len(images)} image(s)", f"{len(strokes)} sketch stroke(s)"])
    counts = ", ".join(count_parts)

    lines: list[str] = [
        f"# {board.title} (board: {board.name})",
        f"rev {board.rev} · updated {board.updated.isoformat(timespec='minutes')} · {counts}",
    ]

    if events:
        recent_lines: list[str] = []
        for ev in events[-6:]:
            ch = ev.get("changes") or []
            if ch:
                actor = ev.get("actor", "?")
                recent_lines.append(f"- {actor} ({ev.get('rev', '')}): {'; '.join(ch[:6])}")
        if recent_lines:
            lines.extend(["", "## recent changes", *recent_lines])

    if not active:
        lines.extend(["", "(empty board — use BoardPatch to add frames, nodes, stickies, or arrows)"])
        return "\n".join(lines) + "\n"

    frame_ids = {str(f["id"]) for f in frames}
    if frames:
        lines.extend(["", "## frames"])
        for frame in frames:
            fid = str(frame["id"])
            ftitle = _label_of(frame, by_id) or fid
            children = [n for n in nodes if n.get("frameId") == fid]
            lines.append(f"\n### [{fid}] \"{ftitle}\" {_fmt_box(_bbox(frame))} ({len(children)} item(s))")
            if not children:
                lines.append("- (empty frame)")
            for child in children[:25]:
                lines.append(_format_node_line(child, by_id, board.files, sketches))
            if len(children) > 25:
                lines.append(f"- … (+{len(children) - 25} more; use BoardZoom({board.name!r}, {fid!r}))")

    unframed = [n for n in nodes if n.get("frameId") not in frame_ids]
    if unframed:
        lines.extend(["", "## unframed" if frames else "## elements"])
        for node in unframed[:40]:
            lines.append(_format_node_line(node, by_id, board.files, sketches))
        if len(unframed) > 40:
            lines.append(f"- … (+{len(unframed) - 40} more; use BoardZoom to inspect a region)")

    if arrows:
        lines.extend(["", "## connections"])
        for arrow in arrows[:50]:
            lines.append(_format_connection(arrow, by_id, nodes))
        if len(arrows) > 50:
            lines.append(f"- … (+{len(arrows) - 50} more)")

    if sketches:
        lines.extend(["", "## freehand sketches"])
        for cluster in sketches:
            near = f" near {', '.join(f'[{nid}]' for nid in cluster['near'])}" if cluster["near"] else ""
            lines.append(
                f"- [{cluster['id']}] {cluster['count']} stroke(s) {_fmt_box(cluster['box'])}{near}"
            )

    if snapshots:
        lines.extend(["", "## visual snapshots"])
        for snap in snapshots[:3]:
            targets = f" targets={','.join(snap['targets'])}" if snap.get("targets") else ""
            lines.append(f"- {snap['id']}{targets} -> {snap['path']}")

    return "\n".join(lines) + "\n"


def _parse_bbox(target: str) -> tuple[float, float, float, float] | None:
    parts = [p.strip() for p in target.split(",")]
    if len(parts) != 4:
        return None
    try:
        x, y, w, h = (float(p) for p in parts)
    except ValueError:
        return None
    return (x, y, x + abs(w), y + abs(h))


def build_zoom(
    board: Board,
    target: str,
    asset_path_of: Callable[[str], Path | None] | None = None,
    snapshots: list[dict[str, Any]] | None = None,
) -> str:
    """Detailed view of a frame, element id(s) + neighbors, or bounding box `x,y,w,h`."""
    active = board.active_elements()
    by_id = {str(e["id"]): e for e in active if "id" in e}
    arrows = [e for e in active if e.get("type") in ("arrow", "line")]
    strokes = [e for e in active if e.get("type") == "freedraw"]
    nodes = [
        e
        for e in active
        if e.get("type") not in ("frame", "arrow", "line", "freedraw")
        and not (e.get("type") == "text" and e.get("containerId"))
    ]
    sketches = _cluster_sketches(strokes, nodes)

    target_clean = target.strip()
    box = _parse_bbox(target_clean)
    focused_ids: set[str] = set()
    heading = f"# Zoom on {target_clean} (board: {board.name}, rev {board.rev})"

    if box is not None:
        heading = f"# Zoom on region {_fmt_box(box)} (board: {board.name}, rev {board.rev})"
        for n in nodes:
            if _intersects(_bbox(n), box):
                focused_ids.add(str(n["id"]))
    else:
        requested = [t.strip() for t in target_clean.split(",") if t.strip()]
        matched_any = False
        for req in requested:
            el = by_id.get(req)
            if el is None:
                continue
            matched_any = True
            if el.get("type") == "frame":
                fid = str(el["id"])
                ftitle = _label_of(el, by_id) or fid
                heading = f'# Zoom on frame [{fid}] "{ftitle}" {_fmt_box(_bbox(el))} (board: {board.name}, rev {board.rev})'
                for n in nodes:
                    if n.get("frameId") == fid or _intersects(_bbox(n), _bbox(el)):
                        focused_ids.add(str(n["id"]))
            else:
                focused_ids.add(str(el["id"]))
        if not matched_any:
            available = ", ".join(
                f"[{e['id']}]" for e in active if e.get("type") == "frame"
            ) or ", ".join(f"[{n['id']}]" for n in nodes[:12])
            return (
                f"Target {target!r} not found on board {board.name!r} (rev {board.rev}).\n"
                f"Available targets: {available or '(board is empty)'}\n"
            )

    # Include 1-hop connected neighbors when zooming on specific element ids.
    neighbor_ids: set[str] = set()
    relevant_arrows: list[dict[str, Any]] = []
    for arrow in arrows:
        s = (arrow.get("startBinding") or {}).get("elementId")
        e = (arrow.get("endBinding") or {}).get("elementId")
        if s in focused_ids or e in focused_ids:
            relevant_arrows.append(arrow)
            if s and s not in focused_ids:
                neighbor_ids.add(str(s))
            if e and e not in focused_ids:
                neighbor_ids.add(str(e))

    lines: list[str] = [heading, ""]

    focused_nodes = [by_id[eid] for eid in sorted(focused_ids) if eid in by_id]
    if not focused_nodes:
        lines.append("(no elements in this frame or region)")
    else:
        lines.append("## elements")
        for el in focused_nodes:
            lines.append(_format_node_line(el, by_id, board.files, sketches, full=True))
            details: list[str] = []
            if el.get("frameId"):
                details.append(f"frame={el['frameId']}")
            if el.get("backgroundColor") and el.get("backgroundColor") != "transparent":
                details.append(f"bg={el['backgroundColor']}")
            if el.get("strokeColor"):
                details.append(f"stroke={el['strokeColor']}")
            if el.get("type") == "image":
                fid = str(el.get("fileId") or "")
                asset_id = (board.files.get(fid) or {}).get("assetId", "")
                if asset_id and asset_path_of:
                    apath = asset_path_of(asset_id)
                    if apath:
                        details.append(f"file={apath}")
            if details:
                lines.append(f"    ({', '.join(details)})")

    if neighbor_ids:
        lines.extend(["", "## connected neighbors"])
        for nid in sorted(neighbor_ids):
            nel = by_id.get(nid)
            if nel:
                lines.append(_format_node_line(nel, by_id, board.files, sketches, full=False))

    if relevant_arrows:
        lines.extend(["", "## connections"])
        for arrow in relevant_arrows:
            lines.append(_format_connection(arrow, by_id, nodes))

    nearby_sketches = [
        c for c in sketches if any(nid in focused_ids for nid in c["near"])
        or (box is not None and _intersects(c["box"], box))
    ]
    if nearby_sketches:
        lines.extend(["", "## freehand sketches in view"])
        for cluster in nearby_sketches:
            lines.append(
                f"- [{cluster['id']}] {cluster['count']} stroke(s) {_fmt_box(cluster['box'])} "
                f"near {', '.join(f'[{i}]' for i in cluster['near'])}"
            )

    if snapshots:
        matched_snaps = [
            s for s in snapshots
            if not s.get("targets") or any(t in focused_ids or t == target_clean for t in s["targets"])
        ][:3]
        if matched_snaps:
            lines.extend(["", "## visual snapshots"])
            for snap in matched_snaps:
                lines.append(f"- {snap['id']} -> {snap['path']}")

    return "\n".join(lines) + "\n"
