"""The board's tools for an LLM agent: spatial overview, zoom, incremental canvas patching,
geometry validation, visual inspection paths, and nudge retirement.

These speak the board's HTTP API so `board.app` runs without zrb installed.
Every tool accepts `purpose: str = ""` so zrb's narrator argument is never rejected.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from board import config


def _default_url() -> str:
    return config.url()


BOARD_URL = (os.environ.get("BOARD_URL") or _default_url()).rstrip("/")
REQUEST_TIMEOUT = 15
BOARD_AUTHOR = os.environ.get("BOARD_AUTHOR") or config.agent_name()


class BoardConflict(RuntimeError):
    """The board moved between the read and a strict-revision patch."""

    def __init__(self, payload: dict[str, Any]) -> None:
        super().__init__("the board changed since it was read")
        self.rev = payload.get("rev", "")


def _request(method: str, path: str, payload: dict[str, Any] | None = None) -> tuple[str, str]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(f"{BOARD_URL}{path}", data=body, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as reply:
            return reply.headers.get_content_type(), reply.read().decode("utf-8")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as failure:
        if isinstance(failure, urllib.error.HTTPError):
            detail = failure.read().decode("utf-8", "replace")
            parsed = None
            try:
                parsed = json.loads(detail)
            except json.JSONDecodeError:
                pass
            if failure.code == 409 and isinstance(parsed, dict) and "rev" in parsed:
                raise BoardConflict(parsed) from None
            if isinstance(parsed, dict) and isinstance(parsed.get("detail"), str):
                detail = parsed["detail"]
            raise RuntimeError(
                f"[SYSTEM SUGGESTION] the board answered {method} {path} with HTTP "
                f"{failure.code}: {detail[:2000]}"
            ) from None
        reason = getattr(failure, "reason", failure)
        raise RuntimeError(
            f"[SYSTEM SUGGESTION] the board is not answering at {BOARD_URL} within "
            f"{REQUEST_TIMEOUT}s ({reason}); start it with `zrb-board`."
        ) from None


def _json(method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
    return json.loads(_request(method, path, payload)[1])


def _board_path(name: str, suffix: str = "") -> str:
    return f"/api/boards/{urllib.parse.quote(name)}{suffix}"


def _mark_board_name(text: str) -> str:
    said = text.removeprefix("board:").strip()
    head = said.partition(" — ")[0].strip()
    # Strip optional `[targets: ...]` / `[snapshot: ...]` tags when folding by board name.
    name = head.split("[", 1)[0].strip()
    return name or "the board"


def _marks_waiting(inbox: list[str]) -> list[str]:
    waiting: dict[str, dict[str, Any]] = {}
    for line in inbox:
        stamp, _, text = line.strip().removeprefix("- ").partition(" — ")
        name = _mark_board_name(text)
        entry = waiting.setdefault(name, {"count": 0, "newest": stamp, "last": text})
        entry["count"] += 1
        entry["newest"] = stamp
        entry["last"] = text
    lines = []
    for name, entry in sorted(
        waiting.items(), key=lambda item: item[1]["newest"], reverse=True
    ):
        count_part = f" ×{entry['count']}" if entry["count"] > 1 else ""
        lines.append(f"- {name}{count_part} — newest {entry['newest']} ({entry['last'][:120]})")
    return lines or ["(no marks waiting)"]


PATCH_FINDING_LINES = 10


def _findings_summary(findings: list[dict[str, Any]] | None) -> str:
    """The validation of what a patch touched: a few lines, then a pointer to the rest."""
    if not findings:
        return "validate: clean"
    shown = [
        f"validate: {f['severity']} [{', '.join(f.get('ids') or [])}] {f['message']}"
        for f in findings[:PATCH_FINDING_LINES]
    ]
    if len(findings) > PATCH_FINDING_LINES:
        shown.append(
            f"+{len(findings) - PATCH_FINDING_LINES} more — call BoardValidate"
        )
    return "\n".join(shown)


def BoardState(purpose: str = "") -> str:
    """Look at the board workspace: pending nudges and every canvas board with its frames.

    Call this first whenever the user mentions the board — the board names it prints
    are what BoardMap, BoardZoom, and BoardPatch take. Before drawing or restructuring a
    board, activate the `board-authoring` skill.

    Args:
      purpose: One short phrase saying what this call is for (ignored by the server).
    """
    inbox = [line for line in _request("GET", "/api/inbox")[1].splitlines() if line.strip()]
    boards = _json("GET", "/api/boards")["boards"]
    lines = ["## marks waiting", "", *_marks_waiting(inbox), "", "## boards", ""]
    if not boards:
        lines.append("(no canvas boards yet — create one with BoardCreate)")
    for b in boards:
        frames = b.get("frames") or []
        frame_note = f", frames: {', '.join(frames[:5])}" if frames else ""
        img_note = f", {b['images']} image(s)" if b.get("images") else ""
        lines.append(
            f"- {b['name']} — {b['title']} "
            f"(rev {b['rev']}, updated {b['updated']}, "
            f"{b['elements']} element(s){img_note}{frame_note})"
        )
    return "\n".join(lines)


def BoardMap(name: str, since_rev: str = "", purpose: str = "") -> str:
    """Read a token-efficient zoomed-out map of a canvas board.

    Returns frames, compact element summaries (id, type, short label, bounds), connections,
    clustered freehand sketches, visual snapshot paths, and recent change deltas.
    Pass `since_rev` from a previous read to see only what changed since then.

    Args:
      name: Board name as BoardState prints it.
      since_rev: Optional previous revision to show incremental changes since that point.
      purpose: One short phrase saying what this call is for.
    """
    query = f"?since_rev={urllib.parse.quote(since_rev)}" if since_rev else ""
    return _request("GET", _board_path(name, f"/map.md{query}"))[1]


def BoardZoom(name: str, target: str, purpose: str = "") -> str:
    """Zoom into a frame, element id(s), or bounding region on a board for full details.

    Returns untruncated text, exact geometry, colors, connected neighbors, arrows,
    overlapping sketches, and local file paths for any pasted images or snapshots in view.

    Args:
      name: Board name.
      target: A frame id (e.g. `f1`), an element id or comma-separated ids (`auth,redis`),
        or a bounding box `x,y,w,h`.
      purpose: One short phrase saying what this call is for.
    """
    query = f"?target={urllib.parse.quote(target)}"
    return _request("GET", _board_path(name, f"/zoom.md{query}"))[1]


def BoardCreate(name: str, title: str = "", purpose: str = "") -> str:
    """Create a new empty canvas board. Fails with 409 if the name already exists.

    Args:
      name: Short URL-safe name (e.g. `auth-architecture`). Letters, digits, dots,
        dashes, and underscores starting with a letter or digit.
      title: Optional human-friendly board title.
      purpose: One short phrase saying what this call is for.
    """
    created = _json("POST", "/api/boards", {"name": name, "title": title})
    return (
        f"Created board {name!r} ({created['title']}) at rev {created['rev']}. "
        f"Open at {BOARD_URL}/b/{urllib.parse.quote(name)}"
    )


def BoardPatch(
    name: str,
    ops: list[dict[str, Any]],
    rev: str = "",
    purpose: str = "",
) -> str:
    """Apply incremental semantic edits to a canvas board without rewriting the whole scene.

    Before drawing or restructuring a board, activate the `board-authoring` skill.

    Supported operations in `ops`:
      - {"op": "rename", "title": "What the board is about now"}
      - {"op": "add_frame", "id": "f1", "title": "Auth", "place": "auto"}
      - {"op": "add_node", "id": "n1", "shape": "rectangle|ellipse|diamond|sticky|text",
         "text": "API Gateway", "color": "blue|green|yellow|red|purple|orange|teal|gray",
         "frame": "f1", "place": "right_of:n0|below:n0|left_of:n0|above:n0|inside:f1|auto|x,y"}
      - {"op": "add_note", "target": "n1", "text": "Question or comment", "color": "yellow"}
      - {"op": "add_markdown", "id": "spec", "title": "API Latency",
         "markdown": "| Endpoint | P99 |\\n|---|---|\\n| /login | 45ms |",
         "frame": "f1", "place": "right_of:n1|below:n1|auto", "color": "white|blue|yellow|..."}
         (Renders rich GFM tables, interactive checklists, code blocks, and ```mermaid diagrams)
      - {"op": "add_board", "id": "b1", "board": "0004-goodbye-umg",
         "title": "Goodbye UMG", "frame": "f1", "place": "right_of:n1|auto", "color": "teal"}
         (A tile naming another board; the reader clicks it to open that board)
      - {"op": "connect", "from": "n1", "to": "n2", "label": "JWT", "style": "solid|dashed|dotted"}
      - {"op": "update", "id": "n1", "text": "...", "markdown": "...", "title": "...",
         "color": "...", "place": "auto|right_of:n2|\\"x,y\\"", "x": 352, "y": 1071, "width": 400,
         "height": 240, "frame": "..."}
      - {"op": "delete", "ids": ["n1", "e1"]}
      - {"op": "layout", "frame": "f1", "direction": "LR|TB"}
      - {"op": "add_diagram", "title": "Auth flow", "direction": "LR|TB", "place": "auto|right_of:f1|below:f1|x,y",
         "groups": [{"id": "g1", "title": "Storage"}],
         "nodes": [{"id": "api", "text": "API Gateway", "shape": "rectangle|ellipse|diamond|sticky|markdown",
                    "color": "blue", "group": "g1"}],
         "edges": [{"from": "api", "to": "db", "label": "SQL", "style": "solid|dashed|dotted"}]}
         (Describe the graph, never the coordinates: the server layers it, spaces labels clear of
         nodes, routes loops round the side, sizes the frame and pushes neighbours aside. Give
         "frame": "f1" instead of "title" to draw into an existing frame. Keep node text short;
         put detail in a separate card.)

    You can assign readable short `id`s inside `add_node` / `add_frame` / `add_markdown` and
    immediately reference them in `connect` or `place` within the same `ops` list. Use
    `add_markdown` for tables, specs, checklists, code snippets, or Mermaid diagrams, and
    `add_diagram` for box-and-arrow diagrams of three or more nodes (`add_node` + `connect` for one-offs). Use `add_board` when a
    board is a level of another board: the tile shows the target's title and size, and
    clicking it opens that board. `update` retargets one with `"board": "<name>"`.

    The reply ends with `validate:` lines: the geometry problems (FAIL / WARN) that involve
    what this call created or changed, or `validate: clean`. Fix FAIL lines before moving on;
    BoardValidate gives the whole board's picture.

    `rename` changes the board's own title rather than an element, so it is the one
    operation that names no id. Send it at most once per call; a rename and element
    edits in one call land in one revision.

    Args:
      name: Board name.
      ops: Non-empty list of patch operation dicts.
      rev: Optional revision check; leave empty to patch atomically onto latest state.
      purpose: One short phrase saying what this call is for.
    """
    if isinstance(ops, str):
        try:
            ops = json.loads(ops)
        except json.JSONDecodeError as err:
            raise RuntimeError(
                f"[SYSTEM SUGGESTION] ops must be a list of operation dicts, not invalid JSON: {err}"
            ) from None
    if not isinstance(ops, list) or not ops:
        raise RuntimeError(
            "[SYSTEM SUGGESTION] ops must be a non-empty list of patch operations."
        )
    try:
        res = _json(
            "POST",
            _board_path(name, "/patch"),
            {"ops": ops, "rev": rev, "actor": BOARD_AUTHOR},
        )
    except BoardConflict as conflict:
        return (
            f"Not patched: board moved since rev {rev} and is now at rev {conflict.rev}. "
            f"Call BoardMap({name!r}, since_rev={rev!r}) to see changes, then retry."
        )
    applied = "\n".join(res.get("applied") or [])
    return f"Patched {name} -> rev {res['rev']}:\n{applied}\n{_findings_summary(res.get('findings'))}"


def BoardValidate(name: str, scope: str = "", purpose: str = "") -> str:
    """Check a board's geometry, the way a person would by looking at it.

    You cannot see the rendered board, so patches can succeed while leaving overlapping
    elements, arrow labels on cards, arrows through unrelated cards, text taller than its
    card, or text too small to read at fit-to-screen. This lists them: FAIL (broken, fix
    it) and WARN (reads badly), with element ids. BoardPatch already summarises the
    findings that involve what it just touched; call this for the whole picture before
    you call a board done.

    Args:
      name: Board name.
      scope: Optional frame id, element id, or comma-separated ids to check only what
        involves them (a frame covers everything inside it); empty checks the whole board.
      purpose: One short phrase saying what this call is for.
    """
    query = f"?scope={urllib.parse.quote(scope)}" if scope else ""
    return _request("GET", _board_path(name, f"/validate.md{query}"))[1]


def BoardTransfer(
    source: str,
    target: str,
    ids: list[str] | str,
    mode: str = "copy",
    place: str = "auto",
    purpose: str = "",
) -> str:
    """Copy or move elements from one board to another, keeping their layout and links.

    Use this to split a big board into several or to gather cards onto one board; never
    rewrite the scene files by hand. A frame id takes all of its children, bound text and
    arrow labels travel with their shapes, and an arrow travels only when both of its ends
    do (an arrow with one end left behind is dropped and reported). Pasted images keep
    their stored file. Ids already taken on the target are replaced with fresh ones and the
    mapping is returned. `move` deletes from the source only after the target is written.

    Args:
      source: Board to take elements from.
      target: Board to put them on (it must already exist; see BoardCreate).
      ids: Element or frame ids, as a list or one comma-separated string.
      mode: `copy` leaves the source alone; `move` removes the elements from it.
      place: Where the group lands on the target: `auto` (free space right of its content),
        `x,y` (top-left, scene coordinates), `right_of:<id>`, or `below:<id>`.
      purpose: One short phrase saying what this call is for.
    """
    res = _json(
        "POST",
        _board_path(source, "/transfer"),
        {
            "target": target,
            "ids": ids,
            "mode": mode,
            "place": place,
            "actor": BOARD_AUTHOR,
        },
    )
    verb = "Moved" if res["mode"] == "move" else "Copied"
    changed = {old: new for old, new in res["mapping"].items() if old != new}
    roots = [
        f"{old} -> {changed[old]}" if old in changed else old for old in res["ids"]
    ]
    where = res["placed"]
    lines = [
        f"{verb} {len(res['ids'])} element(s) ({res['count']} counting labels) from "
        f"{res['source']} to {res['target']} at ({round(where['x'])},{round(where['y'])}):",
        ", ".join(roots),
    ]
    if changed:
        pairs = ", ".join(f"{old} -> {new}" for old, new in changed.items())
        lines.append(f"Ids changed on {res['target']} because they were taken: {pairs}")
    for line in res["dropped"]:
        lines.append(f"Dropped {line}")
    lines.extend(res.get("notes") or [])
    if res["mode"] == "move":
        lines.append(f"{res['source']} is now at rev {res['source_rev']}.")
    else:
        lines.append(f"{res['source']} is unchanged at rev {res['source_rev']}.")
    lines.append(f"{res['target']} is now at rev {res['target_rev']}.")
    return "\n".join(lines)


def BoardSnapshot(name: str, target: str = "", purpose: str = "") -> str:
    """List local PNG file paths for composited board snapshots and pasted images.

    Use this when the map mentions pasted images or freehand sketches and you want the
    exact local file paths to inspect visually with your image/file reader.

    Args:
      name: Board name.
      target: Optional element or frame id to filter snapshots/images.
      purpose: One short phrase saying what this call is for.
    """
    query = f"?target={urllib.parse.quote(target)}" if target else ""
    data = _json("GET", _board_path(name, f"/visuals{query}"))
    lines = [f"# Visuals on {name} (rev {data['rev']})"]
    snaps = data.get("snapshots") or []
    images = data.get("images") or []
    if snaps:
        lines.extend(["", "## composited snapshots (newest first)"])
        for s in snaps:
            tinfo = f" targets={','.join(s['targets'])}" if s.get("targets") else ""
            lines.append(f"- {s['id']} ({s['created']}{tinfo}): {s['path']}")
    if images:
        lines.extend(["", "## pasted images on canvas"])
        for img in images:
            lines.append(
                f"- [{img['element_id']}] {img['width']}x{img['height']} at "
                f"({img['x']},{img['y']}): {img['path']}"
            )
    if not snaps and not images:
        lines.append("\n(no snapshots or pasted images on this board yet)")
    return "\n".join(lines)


def BoardRetireMarks(upto: str = "", id: str = "", purpose: str = "") -> str:
    """Retire inbox nudge marks once you have answered them on the board.

    Args:
      upto: Timestamp watermark from BoardState; retires every mark at or before it.
      id: Single mark id from a nudge prompt (preferred when answering one mark).
      purpose: One short phrase saying what this call is for.
    """
    retired = _json("POST", "/api/inbox/retire", {"upto": upto, "id": id})["retired"]
    if not retired:
        if id:
            return "Nothing retired: no mark in the inbox has that id any more."
        return "Nothing retired: no mark in the inbox is at or before that time."
    return f"Retired {retired} mark{'' if retired == 1 else 's'}. BoardState lists only what is left."
