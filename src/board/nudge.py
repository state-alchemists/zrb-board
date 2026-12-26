"""A canvas nudge becomes an agent turn, and the answer lands right on the board.

`board/zrb_side.py` registers `board_nudge` on zrb's chat task so a selection, sketch,
or sticky note nudged in the browser wakes the agent without typing in chat.

Six invariants this module preserves:
- Off unless `ZRB_BOARD_NUDGE` is set.
- Waits until no new mark has arrived for `ZRB_BOARD_NUDGE_SETTLE` seconds (default 10s).
- Claims one mark at a time in `.board/nudge.json`, right before yielding its turn.
- Claims are leases (10-minute TTL), never tombstones.
- Claim read-modify-write runs under `daemon.only_one` file lock across multiple chats.
- Reads `.board/inbox.md` directly from disk so marks survive a stopped server.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from board import config, daemon, store

INBOX_NAME = "inbox.md"
LEDGER_NAME = "nudge.json"
LEDGER_LOCK_NAME = "nudge.lock"
CLAIM_TTL_SECONDS = 600.0

_TARGETS_RE = re.compile(r"\[targets:\s*([^\]]+)\]")
_SNAPSHOT_RE = re.compile(r"\[snapshot:\s*([^\]]+)\]")


def format_canvas_mark(
    board_name: str,
    *,
    targets: list[str] | None = None,
    snapshot_path: str = "",
    message: str = "",
) -> str:
    """Format a structured, human-readable inbox mark string."""
    parts = [f"board: {board_name.strip()}"]
    clean_targets = [t.strip() for t in (targets or []) if t.strip()]
    if clean_targets:
        parts.append(f"[targets: {','.join(clean_targets)}]")
    if snapshot_path.strip():
        parts.append(f"[snapshot: {snapshot_path.strip()}]")
    head = " ".join(parts)
    clean_msg = " ".join(message.splitlines()).strip()
    return f"{head} — {clean_msg}" if clean_msg else head


@dataclass(frozen=True)
class Mark:
    """One inbox entry: identity, timestamp, board name, optional targets/snapshot/message."""

    id: str
    stamp: str
    name: str
    message: str = ""
    targets: tuple[str, ...] = ()
    snapshot: str = ""

    def prompt(self) -> str:
        """Turn prompt handed to the agent: concise, scoped, and actionable."""
        retire = f"BoardRetireMarks(id={json.dumps(self.id)})"
        bname = json.dumps(self.name)
        lines: list[str] = [f"board: {self.name} was nudged by the user."]

        if self.targets:
            target_arg = ",".join(self.targets)
            lines.append(f"Selected targets: {target_arg}")
        if self.message:
            lines.append(f"\n> {self.message}")
        if self.snapshot:
            lines.append(
                f"\nComposited visual snapshot (includes pasted images and sketches): {self.snapshot}"
            )

        if self.targets:
            target_arg = json.dumps(",".join(self.targets))
            read_hint = f"Inspect with BoardZoom({bname}, {target_arg}) (and BoardMap({bname}) if you need wider context)."
        else:
            read_hint = f"Inspect with BoardMap({bname})."

        lines.append(
            f"\n{read_hint} Before drawing or restructuring, activate the `board-authoring` skill. "
            f"Reply directly on the canvas with BoardPatch({bname}, [...]) "
            f"(e.g. add_note beside the target, add_markdown for tables/checklists/mermaid, "
            f"add_node, connect, or layout), keep your chat message brief, and then retire this mark: {retire}."
        )
        return "\n".join(lines)


def read_inbox_marks(meta: Path) -> list[Mark]:
    """Every mark in the inbox, oldest first."""
    path = meta / INBOX_NAME
    if not path.is_file():
        return []
    marks = []
    for line in path.read_text(encoding="utf-8").splitlines():
        mark = _read_mark_line(line)
        if mark is not None:
            marks.append(mark)
    return marks


def _read_mark_line(line: str) -> Mark | None:
    """Parse `- <stamp> — board: <name> [targets: ...] [snapshot: ...] — <message>`."""
    stamp, _, text = line.strip().removeprefix("- ").partition(" — ")
    if not stamp or not text.startswith("board:"):
        return None
    said = text.removeprefix("board:").strip()
    head, _, message = said.partition(" — ")

    targets: tuple[str, ...] = ()
    tmatch = _TARGETS_RE.search(head)
    if tmatch:
        targets = tuple(t.strip() for t in tmatch.group(1).split(",") if t.strip())
        head = _TARGETS_RE.sub("", head)

    snapshot = ""
    smatch = _SNAPSHOT_RE.search(head)
    if smatch:
        snapshot = smatch.group(1).strip()
        head = _SNAPSHOT_RE.sub("", head)

    name = head.strip() or "the board"
    return Mark(
        id=store.mark_id(line),
        stamp=stamp.strip(),
        name=name,
        message=message.strip(),
        targets=targets,
        snapshot=snapshot,
    )


def _now() -> datetime:
    return datetime.now().astimezone()


def _made_at(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        made = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return made if made.tzinfo else made.astimezone()


def quiet_for(meta: Path) -> float:
    """Seconds since the newest mark was made — infinite when the inbox holds none."""
    newest = None
    for mark in read_inbox_marks(meta):
        made = _made_at(mark.stamp)
        if made is not None and (newest is None or made > newest):
            newest = made
    if newest is None:
        return float("inf")
    return (_now() - newest).total_seconds()


def _ledger(meta: Path) -> dict[str, datetime]:
    path = meta / LEDGER_NAME
    if not path.is_file():
        return {}
    try:
        claims = json.loads(path.read_text(encoding="utf-8")).get("claimed", {})
    except (ValueError, OSError, AttributeError):
        return {}
    if isinstance(claims, list):
        claims = dict.fromkeys(claims)
    return {identity: _made_at(when) or _now() for identity, when in claims.items()}


def _live_claims(meta: Path) -> dict[str, datetime]:
    inbox = {mark.id for mark in read_inbox_marks(meta)}
    now = _now()
    lease = timedelta(seconds=CLAIM_TTL_SECONDS)
    return {
        identity: when
        for identity, when in _ledger(meta).items()
        if identity in inbox and now - when < lease
    }


def claimed_ids(meta: Path) -> set[str]:
    return set(_live_claims(meta))


def next_unread_mark(meta: Path, settle: float | None = None) -> Mark | None:
    """The oldest unclaimed mark once marking has settled, claimed atomically under lock."""
    settle = config.nudge_settle() if settle is None else settle
    if quiet_for(meta) < settle:
        return None
    with daemon.only_one(meta / LEDGER_LOCK_NAME) as mine:
        if not mine:
            return None
        claims = _live_claims(meta)
        for mark in read_inbox_marks(meta):
            if mark.id in claims:
                continue
            claims[mark.id] = _now()
            write_ledger(meta, claims)
            return mark
    return None


def _temporary(path: Path) -> Path:
    return path.with_name(f"{path.name}.{os.getpid()}.tmp")


def write_ledger(meta: Path, claims: dict[str, datetime]) -> None:
    meta.mkdir(parents=True, exist_ok=True)
    path = meta / LEDGER_NAME
    temporary = _temporary(path)
    payload = {"claimed": {identity: when.isoformat() for identity, when in sorted(claims.items())}}
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(temporary, path)


async def board_nudge():
    """Yield one turn per unclaimed mark, polling every `NUDGE_EVERY` seconds."""
    while True:
        if config.nudge_enabled():
            for mark in _claim_in_order(config.meta_dir()):
                yield mark.prompt()
        await asyncio.sleep(config.nudge_every())


def _claim_in_order(meta: Path, enabled=config.nudge_enabled, settle: float | None = None):
    while enabled():
        try:
            mark = next_unread_mark(meta, settle)
        except OSError:
            return
        if mark is None:
            return
        if mark.id not in {other.id for other in read_inbox_marks(meta)}:
            return
        yield mark
