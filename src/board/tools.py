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
    """List waiting nudges and every canvas board with its frames.

    Call this first whenever the user mentions the board: the names it prints are what the
    other tools take. Before drawing or restructuring, activate the `board-authoring` skill.

    Args:
      purpose: Always fill: a short phrase saying what this call is FOR (the intent,
        not the arguments); it is read aloud to the user.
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
    """Read a compact map of a board: frames, element summaries (id, type, label, bounds),
    connections, sketches, snapshot paths, recent changes.

    Args:
      name: Board name as BoardState prints it.
      since_rev: Optional earlier revision; shows only what changed since.
      purpose: Always fill: a short phrase saying what this call is FOR (the intent,
        not the arguments); it is read aloud to the user.
    """
    query = f"?since_rev={urllib.parse.quote(since_rev)}" if since_rev else ""
    return _request("GET", _board_path(name, f"/map.md{query}"))[1]


def BoardZoom(name: str, target: str, purpose: str = "") -> str:
    """Show full detail for a frame, element id(s), or region: untruncated text, exact
    geometry, neighbors, arrows, and image/snapshot file paths.

    Args:
      name: Board name.
      target: Frame id, element id(s) (`auth,redis`), or a box `x,y,w,h`.
      purpose: Always fill: a short phrase saying what this call is FOR (the intent,
        not the arguments); it is read aloud to the user.
    """
    query = f"?target={urllib.parse.quote(target)}"
    return _request("GET", _board_path(name, f"/zoom.md{query}"))[1]


def BoardCreate(name: str, title: str = "", purpose: str = "") -> str:
    """Create an empty canvas board. Fails with 409 if the name exists.

    Args:
      name: URL-safe name (e.g. `auth-architecture`): letters, digits, `.`, `-`, `_`,
        starting with a letter or digit.
      title: Optional human-friendly board title.
      purpose: Always fill: a short phrase saying what this call is FOR (the intent,
        not the arguments); it is read aloud to the user.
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
    """Apply incremental semantic edits to a board by id, without rewriting the scene.

    `ops` is a list of {"op": ...} dicts: rename, add_frame, add_node, add_note,
    add_markdown, add_board, add_diagram, connect, update, delete, layout. Ids you assign
    can be used by later ops in the same call. The reply ends with `validate:` lines
    (FAIL = fix, WARN = judge) or `validate: clean`.

    Before drawing or restructuring, activate the `board-authoring` skill: it has every
    op's fields, placement and layout rules.

    Args:
      name: Board name.
      ops: Non-empty list of patch operation dicts.
      rev: Optional revision check; empty patches onto the latest state.
      purpose: Always fill: a short phrase saying what this call is FOR (the intent,
        not the arguments); it is read aloud to the user.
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
    """List a board's geometry problems (FAIL = broken, WARN = reads badly) with element ids.

    You cannot see the board; call this for the whole picture before calling it done.
    BoardPatch already reports what it touched. See the `board-authoring` skill.

    Args:
      name: Board name.
      scope: Optional frame or element id(s), comma-separated; empty checks the whole board.
      purpose: Always fill: a short phrase saying what this call is FOR (the intent,
        not the arguments); it is read aloud to the user.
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
    """Copy or move elements between boards, keeping layout and links. Never edit scene files.

    A frame id takes its children; an arrow travels only when both ends do. Taken ids are
    renamed and the mapping returned. See the `board-authoring` skill.

    Args:
      source: Board to take elements from.
      target: Existing board to put them on (see BoardCreate).
      ids: Element or frame ids, as a list or one comma-separated string.
      mode: `copy` keeps the source; `move` removes the elements from it.
      place: Landing spot: `auto`, `x,y`, `right_of:<id>`, or `below:<id>`.
      purpose: Always fill: a short phrase saying what this call is FOR (the intent,
        not the arguments); it is read aloud to the user.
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
    """List local PNG paths of board snapshots and pasted images, to inspect with an image
    reader when the map mentions images or sketches.

    Args:
      name: Board name.
      target: Optional element or frame id to filter by.
      purpose: Always fill: a short phrase saying what this call is FOR (the intent,
        not the arguments); it is read aloud to the user.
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
      upto: Watermark from BoardState; retires every mark at or before it.
      id: One mark id from a nudge prompt (preferred for a single mark).
      purpose: Always fill: a short phrase saying what this call is FOR (the intent,
        not the arguments); it is read aloud to the user.
    """
    retired = _json("POST", "/api/inbox/retire", {"upto": upto, "id": id})["retired"]
    if not retired:
        if id:
            return "Nothing retired: no mark in the inbox has that id any more."
        return "Nothing retired: no mark in the inbox is at or before that time."
    return f"Retired {retired} mark{'' if retired == 1 else 's'}. BoardState lists only what is left."
