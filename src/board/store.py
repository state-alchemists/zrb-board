"""Canvas board storage: Excalidraw scenes under boards/, pasted images under assets/,
and inbox / event logs / visual snapshots under .board/.

Each board is stored as a standard `.excalidraw` JSON file, except pasted images are
externalized by content hash into `assets/` so scene files stay small, diffable, and
token-safe. Every write is atomic (temp file + rename) and serialized under an RLock.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import re
import secrets
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from board.scene.anchors import reanchor_stranded_arrows
from board.scene.patch import apply_patch
from board.transfer import TRANSFER_MODES, TransferError, parse_ids, plan_transfer

NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
ASSET_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
REV_LENGTH = 12
REPEAT_SECONDS = 2.0
MAX_EVENTS = 250
MAX_ASSET_BYTES = 20 * 1024 * 1024  # 20 MB guard per pasted image
ORPHAN_ASSET_TTL_SECONDS = 3600.0

_MARK_TARGETS_RE = re.compile(r"\[targets:\s*([^\]]+)\]")
_MARK_SNAPSHOT_RE = re.compile(r"\[snapshot:\s*([^\]]+)\]")

MIME_TO_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
EXT_TO_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

DATA_URL_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)

# Volatile UI fields in Excalidraw appState that should not churn revisions or disk writes.
PERSISTED_APP_STATE_KEYS = (
    "viewBackgroundColor",
    "gridSize",
    "gridStep",
    "gridModeEnabled",
)


class BoardError(Exception):
    """Base for everything the board refuses to do."""


class InvalidName(BoardError):
    """A board or asset name that could escape its directory."""


class BoardNotFound(BoardError):
    """No such board on disk."""


class BoardExists(BoardError):
    """A board by that name already exists."""


class AssetNotFound(BoardError):
    """No such image asset or snapshot."""


class InvalidAsset(BoardError):
    """Uploaded image bytes or data URL could not be accepted."""


class UnknownStamp(BoardError):
    """A timestamp the board cannot read, so it cannot retire marks up to it."""

    def __init__(self, stamp: str) -> None:
        super().__init__(f"{stamp!r}")
        self.stamp = stamp


class RevConflict(BoardError):
    """The caller wrote from a stale revision; here is the current board."""

    def __init__(self, board: Board) -> None:
        super().__init__(f"stale revision, current is {board.rev}")
        self.board = board
        self.rev = board.rev


@dataclass(frozen=True, slots=True)
class Board:
    name: str
    title: str
    elements: list[dict[str, Any]]
    app_state: dict[str, Any]
    files: dict[str, dict[str, Any]]
    rev: str
    updated: datetime

    def active_elements(self) -> list[dict[str, Any]]:
        return [el for el in self.elements if not el.get("isDeleted")]


def _now_dt() -> datetime:
    return datetime.now().astimezone()


def _now_iso() -> str:
    return _now_dt().isoformat(timespec="seconds")


def _stamp(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text).astimezone()
    except ValueError:
        return None


def _mark_stamp(line: str) -> datetime | None:
    return _stamp(line.strip().removeprefix("- ").partition(" — ")[0])


def mark_id(line: str) -> str:
    """A short identity for one inbox entry, derived from the line itself."""
    return hashlib.sha256(line.strip().encode("utf-8")).hexdigest()[:16]


def mark_board_name(line: str) -> str | None:
    """Extract the board name referenced by an inbox mark line, if any."""
    stamp, _, text = line.strip().removeprefix("- ").partition(" — ")
    if not stamp or not text.startswith("board:"):
        return None
    head, _, _ = text.removeprefix("board:").strip().partition(" — ")
    head = _MARK_TARGETS_RE.sub("", head)
    head = _MARK_SNAPSHOT_RE.sub("", head)
    return head.strip() or None


def _repeats_newest(inbox: str, said: str, stamp: str) -> bool:
    lines = [line for line in inbox.splitlines() if line.strip()]
    if not lines:
        return False
    newest = lines[-1].strip().removeprefix("- ").partition(" — ")[2]
    if newest != said:
        return False
    made, now = _mark_stamp(lines[-1]), _stamp(stamp)
    if made is None or now is None:
        return False
    return (now - made).total_seconds() <= REPEAT_SECONDS


def _canonical_element(el: dict[str, Any]) -> dict[str, Any]:
    """Strip ephemeral runtime keys when hashing so rev reflects real content changes."""
    skip = {"updated", "versionNonce"}
    return {k: v for k, v in el.items() if k not in skip}


def scene_rev(elements: list[dict[str, Any]], title: str = "") -> str:
    """Deterministic 12-hex revision of the scene's active content and title."""
    active = sorted(
        (_canonical_element(el) for el in elements if not el.get("isDeleted")),
        key=lambda e: str(e.get("id", "")),
    )
    blob = json.dumps({"title": title, "elements": active}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:REV_LENGTH]


def reconcile_elements(
    base: list[dict[str, Any]], incoming: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Merge two Excalidraw element lists per-element by (version, versionNonce).

    Follows Excalidraw's own CRDT-like rule: higher `version` wins; on equal version,
    higher `versionNonce` wins; incoming order is preserved for known elements while
    elements that only exist in `base` (e.g. just added by the agent) are retained.
    """
    base_by_id = {str(el["id"]): el for el in base if "id" in el}
    result: list[dict[str, Any]] = []
    seen: set[str] = set()

    for inc in incoming:
        eid = str(inc.get("id", ""))
        if not eid:
            continue
        seen.add(eid)
        prev = base_by_id.get(eid)
        if prev is None:
            result.append(inc)
            continue
        inc_ver = int(inc.get("version", 0))
        prev_ver = int(prev.get("version", 0))
        if inc_ver > prev_ver:
            result.append(inc)
        elif prev_ver > inc_ver:
            result.append(prev)
        else:
            inc_nonce = int(inc.get("versionNonce", 0))
            prev_nonce = int(prev.get("versionNonce", 0))
            result.append(inc if inc_nonce >= prev_nonce else prev)

    for el in base:
        eid = str(el.get("id", ""))
        if eid and eid not in seen:
            result.append(el)

    return result


def _is_markdown_card(el: dict[str, Any]) -> bool:
    if el.get("type") != "embeddable":
        return False
    custom = el.get("customData")
    return isinstance(custom, dict) and custom.get("kind") == "markdown"


def _text_of(el: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> str:
    """Human-readable label of an element (including bound text, markdown card title, or frame name)."""
    if _is_markdown_card(el):
        custom = el.get("customData") or {}
        title = str(custom.get("title") or "").strip()
        if title:
            return title
        for line in str(custom.get("markdown") or "").splitlines():
            clean = line.strip().lstrip("#").strip()
            if clean:
                return clean
        return ""
    if el.get("type") == "frame":
        return str(el.get("name") or "").strip()
    if el.get("type") == "text":
        return str(el.get("text") or "").strip()
    for bound in el.get("boundElements") or []:
        if bound.get("type") == "text":
            child = by_id.get(str(bound.get("id", "")))
            if child and not child.get("isDeleted"):
                return str(child.get("text") or "").strip()
    return ""


def _short(text: str, limit: int = 40) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1] + "…"


def diff_elements(
    old_elements: list[dict[str, Any]], new_elements: list[dict[str, Any]]
) -> list[str]:
    """Produce concise semantic delta lines between two scene states."""
    old_active = {str(e["id"]): e for e in old_elements if not e.get("isDeleted") and "id" in e}
    new_active = {str(e["id"]): e for e in new_elements if not e.get("isDeleted") and "id" in e}

    changes: list[str] = []
    added_strokes = 0
    removed_strokes = 0

    for eid, el in new_active.items():
        etype = str(el.get("type", "shape"))
        # Skip bound text children here; they are summarized via their container.
        if etype == "text" and el.get("containerId"):
            continue
        prev = old_active.get(eid)
        if prev is None:
            if etype == "freedraw":
                added_strokes += 1
                continue
            label = _short(_text_of(el, new_active))
            quoted = f' "{label}"' if label else ""
            if etype == "image":
                w, h = round(el.get("width", 0)), round(el.get("height", 0))
                changes.append(f"+ pasted image [{eid}] {w}x{h}")
            elif _is_markdown_card(el):
                changes.append(f"+ markdown [{eid}]{quoted}")
            elif etype == "arrow":
                src = (el.get("startBinding") or {}).get("elementId", "?")
                dst = (el.get("endBinding") or {}).get("elementId", "?")
                changes.append(f"+ arrow [{eid}] {src}->{dst}{quoted}")
            else:
                changes.append(f"+ {etype} [{eid}]{quoted}")
            continue

        if etype == "freedraw":
            continue

        old_label = _short(_text_of(prev, old_active))
        new_label = _short(_text_of(el, new_active))
        if _is_markdown_card(el):
            old_md = str((prev.get("customData") or {}).get("markdown") or "")
            new_md = str((el.get("customData") or {}).get("markdown") or "")
            if new_label != old_label or new_md != old_md:
                quoted = f' "{new_label}"' if new_label else ""
                changes.append(f"~ edited markdown [{eid}]{quoted}")
        elif new_label != old_label:
            changes.append(f'~ edited [{eid}] "{new_label}"')

        dx = abs(float(el.get("x", 0)) - float(prev.get("x", 0)))
        dy = abs(float(el.get("y", 0)) - float(prev.get("y", 0)))
        if dx > 4 or dy > 4:
            changes.append(f"~ moved [{eid}] to ({round(el.get('x', 0))},{round(el.get('y', 0))})")

        if el.get("frameId") != prev.get("frameId"):
            target = el.get("frameId") or "unframed"
            changes.append(f"~ moved [{eid}] into frame [{target}]")

    for eid, prev in old_active.items():
        if eid in new_active:
            continue
        etype = str(prev.get("type", "shape"))
        if etype == "text" and prev.get("containerId"):
            continue
        if etype == "freedraw":
            removed_strokes += 1
            continue
        label = _short(_text_of(prev, old_active))
        quoted = f' "{label}"' if label else ""
        kind = "markdown" if _is_markdown_card(prev) else etype
        changes.append(f"- removed {kind} [{eid}]{quoted}")

    if added_strokes:
        changes.append(f"+ drew {added_strokes} freehand stroke(s)")
    if removed_strokes:
        changes.append(f"- erased {removed_strokes} freehand stroke(s)")

    return changes[:30]


class Store:
    """Excalidraw boards, externalized image assets, snapshots, event logs, and inbox."""

    def __init__(
        self,
        root: Path,
        boards_dir: Path | None = None,
        assets_dir: Path | None = None,
        meta_dir: Path | None = None,
    ) -> None:
        self.root = root
        self.boards_dir = boards_dir or root / "boards"
        self.assets_dir = assets_dir or root / "assets"
        self.meta_dir = meta_dir or root / ".board"
        self.events_dir = self.meta_dir / "events"
        self.snapshots_dir = self.meta_dir / "snapshots"
        self.inbox_path = self.meta_dir / "inbox.md"
        self._lock = threading.RLock()
        self._subscribers: dict[str, list[queue.Queue[dict[str, Any]]]] = {}

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            yield

    def ensure_layout(self) -> None:
        self.boards_dir.mkdir(parents=True, exist_ok=True)
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        self.events_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Live update pub/sub (for browser SSE sync)
    # ------------------------------------------------------------------

    def subscribe(self, name: str) -> queue.Queue[dict[str, Any] | None]:
        q: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=32)
        with self._lock:
            self._subscribers.setdefault(name, []).append(q)
        return q

    def unsubscribe(self, name: str, q: queue.Queue[dict[str, Any] | None]) -> None:
        with self._lock:
            listeners = self._subscribers.get(name, [])
            if q in listeners:
                listeners.remove(q)

    def close_streams(self) -> None:
        """Wake all active SSE subscribers so uvicorn shuts down immediately on SIGTERM."""
        with self._lock:
            all_queues = [q for qs in self._subscribers.values() for q in qs]
        for q in all_queues:
            try:
                q.put_nowait(None)
            except queue.Full:
                pass

    def _publish(self, name: str, event: dict[str, Any]) -> None:
        listeners = list(self._subscribers.get(name, []))
        for q in listeners:
            try:
                q.put_nowait(event)
            except queue.Full:
                pass

    # ------------------------------------------------------------------
    # Board CRUD
    # ------------------------------------------------------------------

    def list_boards(self) -> list[Board]:
        if not self.boards_dir.is_dir():
            return []
        boards = [
            self.read(path.stem)
            for path in sorted(self.boards_dir.glob("*.excalidraw"))
            if NAME_PATTERN.match(path.stem)
        ]
        boards.sort(key=lambda b: b.updated, reverse=True)
        return boards

    def read(self, name: str) -> Board:
        path = self._board_path(name)
        if not path.is_file():
            raise BoardNotFound(name)
        raw = json.loads(path.read_text(encoding="utf-8"))
        elements = list(raw.get("elements") or [])
        app_state = dict(raw.get("appState") or {})
        files = dict(raw.get("files") or {})
        title = str(raw.get("title") or name)
        rev = scene_rev(elements, title)
        stamp = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
        return Board(
            name=name,
            title=title,
            elements=elements,
            app_state=app_state,
            files=files,
            rev=rev,
            updated=stamp,
        )

    def create(
        self,
        name: str,
        title: str = "",
        elements: list[dict[str, Any]] | None = None,
        app_state: dict[str, Any] | None = None,
        files: dict[str, dict[str, Any]] | None = None,
    ) -> Board:
        with self._lock:
            path = self._board_path(name)
            if path.exists():
                raise BoardExists(name)
            clean_title = (title or "").strip() or name
            clean_elements = list(elements or [])
            clean_state = self._filter_app_state(app_state or {})
            clean_files = self._externalize_files(files or {})
            self._write_board_file(path, clean_title, clean_elements, clean_state, clean_files)
            board = self.read(name)
            self._append_event(
                name,
                {"ts": _now_iso(), "rev": board.rev, "prev_rev": "", "actor": "system", "changes": ["+ created board"]},
            )
            return board

    def save(
        self,
        name: str,
        elements: list[dict[str, Any]],
        app_state: dict[str, Any] | None = None,
        files: dict[str, dict[str, Any]] | None = None,
        rev: str | None = None,
        title: str | None = None,
        actor: str = "user",
        merge: bool = True,
        extra_changes: list[str] | None = None,
    ) -> tuple[Board, list[str]]:
        with self._lock:
            current = self.read(name)
            if rev and rev != current.rev:
                if not merge:
                    raise RevConflict(current)
                merged_elements = reconcile_elements(current.elements, elements)
            else:
                merged_elements = list(elements)

            # A frame drag moves its cards without redrawing the arrows bound to
            # them, so every save re-anchors the ones left behind, keeping their routes.
            merged_elements = reanchor_stranded_arrows(merged_elements, current.elements)

            new_title = (title.strip() or current.title) if title is not None else current.title
            merged_state = {**current.app_state, **self._filter_app_state(app_state or {})}
            merged_files = {**current.files, **self._externalize_files(files or {})}
            # Prune files no longer referenced by any active element.
            referenced = {
                str(el["fileId"])
                for el in merged_elements
                if not el.get("isDeleted") and el.get("fileId")
            }
            merged_files = {fid: meta for fid, meta in merged_files.items() if fid in referenced}
            old_assets = {
                str(meta["assetId"])
                for meta in current.files.values()
                if meta.get("assetId")
            }
            new_assets = {
                str(meta["assetId"])
                for meta in merged_files.values()
                if meta.get("assetId")
            }
            dropped_assets = old_assets - new_assets

            changes = [*(extra_changes or []), *diff_elements(current.elements, merged_elements)]
            if new_title != current.title:
                changes = [f'~ renamed the board to "{new_title}"', *changes]
            new_rev = scene_rev(merged_elements, new_title)

            if new_rev == current.rev and merged_state == current.app_state and merged_files == current.files:
                return current, []

            self._write_board_file(
                self._board_path(name), new_title, merged_elements, merged_state, merged_files
            )
            if dropped_assets:
                self._gc_unreferenced_assets(candidate_ids=dropped_assets)
            board = self.read(name)
            if changes:
                self._append_event(
                    name,
                    {
                        "ts": _now_iso(),
                        "rev": board.rev,
                        "prev_rev": current.rev,
                        "actor": actor,
                        "changes": changes,
                    },
                )
            self._publish(
                name,
                {
                    "type": "update",
                    "name": name,
                    "rev": board.rev,
                    "actor": actor,
                    "changes": changes,
                },
            )
            return board, changes

    def transfer(
        self,
        source: str,
        target: str,
        ids: Any,
        mode: str = "copy",
        place: str = "auto",
        actor: str = "agent",
    ) -> dict[str, Any]:
        """Copy or move elements from board *source* into board *target*.

        The target is written first; a move deletes from the source only after that write
        succeeded, so a failure leaves the source as it was. Both writes happen under the
        store lock, as new revisions with change-log events and live-sync publications.
        """
        mode = (mode or "copy").strip().lower()
        if mode not in TRANSFER_MODES:
            raise TransferError(f"mode must be one of: {', '.join(TRANSFER_MODES)}")
        if source == target:
            raise TransferError(
                "source and target are the same board; use BoardPatch to rearrange one board"
            )
        wanted = parse_ids(ids)
        with self._lock:
            src = self.read(source)
            tgt = self.read(target)
            plan = plan_transfer(
                src.elements, src.files, tgt.elements, tgt.files, wanted, place
            )
            verb = "copied" if mode == "copy" else "moved"
            count = len(plan.roots)
            # Both resulting scenes are computed before anything is written, so a
            # selection or patch problem never leaves a half-done transfer behind.
            remaining: list[dict[str, Any]] = []
            if mode == "move":
                remaining, _ = apply_patch(
                    src.elements, [{"op": "delete", "ids": plan.selected}]
                )
            new_target, _ = self.save(
                target,
                elements=[*tgt.elements, *plan.elements],
                files=plan.files,
                actor=actor,
                merge=False,
                extra_changes=[f"+ {verb} {count} element(s) here from board {source}"],
            )
            source_rev = src.rev
            if mode == "move":
                try:
                    new_source, _ = self.save(
                        source,
                        elements=remaining,
                        actor=actor,
                        merge=False,
                        extra_changes=[f"- {verb} {count} element(s) to board {target}"],
                    )
                except Exception:
                    # Without the source delete a move would silently be a copy, and a
                    # retry would duplicate the content: put the target back as it was.
                    try:
                        self.save(
                            target,
                            elements=tgt.elements,
                            files=tgt.files,
                            actor=actor,
                            merge=False,
                            extra_changes=[
                                f"~ rolled back the move of {count} element(s) from "
                                f"board {source}, which failed"
                            ],
                        )
                    except Exception:
                        pass  # the original failure is the one worth raising
                    raise
                source_rev = new_source.rev
            return {
                "mode": mode,
                "source": source,
                "target": target,
                "ids": plan.roots,
                "count": len(plan.elements),
                "mapping": plan.mapping,
                "dropped": plan.dropped,
                "notes": plan.notes,
                "placed": {"x": plan.x, "y": plan.y},
                "source_rev": source_rev,
                "target_rev": new_target.rev,
            }

    def remove(self, name: str) -> dict[str, Any]:
        with self._lock:
            board = self.read(name)
            removed_assets = {
                str(meta["assetId"])
                for meta in board.files.values()
                if meta.get("assetId")
            }
            self._board_path(name).unlink()
            self._event_path(name).unlink(missing_ok=True)
            self._legacy_annotation_path(name).unlink(missing_ok=True)
            self._remove_board_snapshots(name)
            self._retire_board_marks(name)
            self._gc_unreferenced_assets(candidate_ids=removed_assets)
            return {"name": name, "removed": True}

    def _retire_board_marks(self, board_name: str) -> int:
        kept: list[str] = []
        retired = 0
        for line in self.inbox().splitlines(keepends=True):
            if mark_board_name(line) == board_name:
                retired += 1
                continue
            kept.append(line)
        if retired:
            self._atomic_write(self.inbox_path, "".join(kept))
        return retired

    def _remove_board_snapshots(self, board_name: str) -> None:
        if not self.snapshots_dir.is_dir():
            return
        prefix = f"{board_name}_"
        for meta_file in list(self.snapshots_dir.glob(f"{prefix}*.json")):
            try:
                data = json.loads(meta_file.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            if data.get("board") != board_name:
                continue
            png_file = meta_file.with_suffix(".png")
            png_file.unlink(missing_ok=True)
            meta_file.unlink(missing_ok=True)

    def _gc_unreferenced_assets(
        self,
        candidate_ids: set[str] | None = None,
        orphan_ttl_seconds: float | None = ORPHAN_ASSET_TTL_SECONDS,
    ) -> None:
        if not self.assets_dir.is_dir():
            return
        referenced: set[str] = set()
        for board in self.list_boards():
            for meta in board.files.values():
                aid = meta.get("assetId")
                if aid:
                    referenced.add(str(aid))
        now = time.time()
        for path in list(self.assets_dir.iterdir()):
            if not path.is_file() or path.stem in referenced:
                continue
            if candidate_ids is None or path.stem in candidate_ids:
                path.unlink(missing_ok=True)
                continue
            if orphan_ttl_seconds is not None:
                try:
                    age = now - path.stat().st_mtime
                except OSError:
                    continue
                if age >= orphan_ttl_seconds:
                    path.unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # Externalized Image Assets
    # ------------------------------------------------------------------

    def save_asset(self, data: bytes, mime_type: str) -> dict[str, Any]:
        mime = mime_type.split(";")[0].strip().lower()
        ext = MIME_TO_EXT.get(mime)
        if ext is None:
            raise InvalidAsset(f"unsupported image type {mime_type!r}")
        canonical_mime = EXT_TO_MIME[ext]
        if not data:
            raise InvalidAsset("empty image payload")
        if len(data) > MAX_ASSET_BYTES:
            raise InvalidAsset(f"image exceeds {MAX_ASSET_BYTES // (1024 * 1024)} MB limit")

        asset_id = hashlib.sha256(canonical_mime.encode("utf-8") + b"\x00" + data).hexdigest()[:16]
        with self._lock:
            self._gc_unreferenced_assets(candidate_ids=set())
            self.assets_dir.mkdir(parents=True, exist_ok=True)
            path = self.assets_dir / f"{asset_id}{ext}"
            if not path.is_file():
                self._atomic_write_bytes(path, data)
            else:
                os.utime(path, None)
        return {
            "assetId": asset_id,
            "mimeType": canonical_mime,
            "url": f"/api/assets/{asset_id}",
            "path": str(path),
            "size": len(data),
        }

    def save_asset_data_url(self, data_url: str) -> dict[str, Any]:
        match = DATA_URL_RE.match(data_url.strip())
        if not match:
            raise InvalidAsset("expected base64 image data URL")
        mime, encoded = match.group(1), match.group(2)
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception as err:
            raise InvalidAsset(f"invalid base64 image data: {err}") from err
        return self.save_asset(raw, mime)

    def asset_path(self, asset_id: str) -> Path | None:
        if not ASSET_ID_PATTERN.match(asset_id):
            return None
        if not self.assets_dir.is_dir():
            return None
        for ext in EXT_TO_MIME:
            candidate = self.assets_dir / f"{asset_id}{ext}"
            if candidate.is_file():
                return candidate
        return None

    def read_asset(self, asset_id: str) -> tuple[Path, str]:
        path = self.asset_path(asset_id)
        if path is None:
            raise AssetNotFound(asset_id)
        mime = EXT_TO_MIME.get(path.suffix.lower(), "application/octet-stream")
        return path, mime

    def _externalize_files(self, files: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Replace inline base64 dataURLs with externalized asset references."""
        cleaned: dict[str, dict[str, Any]] = {}
        for file_id, meta in files.items():
            if not isinstance(meta, dict):
                continue
            entry = dict(meta)
            data_url = entry.pop("dataURL", None)
            if isinstance(data_url, str) and data_url.startswith("data:image/"):
                saved = self.save_asset_data_url(data_url)
                entry["assetId"] = saved["assetId"]
                entry["mimeType"] = saved["mimeType"]
            if entry.get("assetId"):
                cleaned[str(file_id)] = {
                    "id": str(entry.get("id") or file_id),
                    "assetId": str(entry["assetId"]),
                    "mimeType": str(entry.get("mimeType") or "image/png"),
                    "created": int(entry.get("created") or int(_now_dt().timestamp() * 1000)),
                }
        return cleaned

    # ------------------------------------------------------------------
    # Composited Visual Snapshots (for agent vision when needed)
    # ------------------------------------------------------------------

    def save_snapshot(
        self,
        board_name: str,
        png_bytes: bytes,
        targets: list[str] | None = None,
        label: str = "",
    ) -> dict[str, Any]:
        if not png_bytes:
            raise InvalidAsset("empty snapshot")
        if len(png_bytes) > MAX_ASSET_BYTES:
            raise InvalidAsset("snapshot exceeds size limit")
        with self._lock:
            # Ensure the board actually exists so snapshots are never orphaned.
            self.read(board_name)
            self.snapshots_dir.mkdir(parents=True, exist_ok=True)
            stamp = _now_dt().strftime("%Y%m%d-%H%M%S-%f")
            nonce = secrets.token_hex(4)
            digest = hashlib.sha256(png_bytes).hexdigest()[:8]
            snap_id = f"{board_name}_{stamp}_{nonce}_{digest}"
            path = self.snapshots_dir / f"{snap_id}.png"
            self._atomic_write_bytes(path, png_bytes)
            meta = {
                "id": snap_id,
                "board": board_name,
                "targets": list(targets or []),
                "label": label.strip(),
                "created": _now_iso(),
                "path": str(path),
                "url": f"/api/snapshots/{snap_id}",
            }
            meta_path = self.snapshots_dir / f"{snap_id}.json"
            self._atomic_write(meta_path, json.dumps(meta, indent=2) + "\n")
            return meta

    def snapshot_path(self, snap_id: str) -> Path | None:
        if not NAME_PATTERN.match(snap_id):
            return None
        path = self.snapshots_dir / f"{snap_id}.png"
        return path if path.is_file() else None

    def list_snapshots(self, board_name: str, limit: int = 10) -> list[dict[str, Any]]:
        if not self.snapshots_dir.is_dir():
            return []
        found: list[dict[str, Any]] = []
        prefix = f"{board_name}_"
        for meta_file in sorted(self.snapshots_dir.glob(f"{prefix}*.json"), reverse=True):
            try:
                data = json.loads(meta_file.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            if data.get("board") != board_name:
                continue
            if Path(data.get("path", "")).is_file():
                found.append(data)
            if len(found) >= limit:
                break
        return found

    # ------------------------------------------------------------------
    # Event log (for token-efficient deltas)
    # ------------------------------------------------------------------

    def events(self, name: str, since_rev: str = "", limit: int = 20) -> list[dict[str, Any]]:
        path = self._event_path(name)
        if not path.is_file():
            return []
        entries: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
        if since_rev:
            for idx in range(len(entries) - 1, -1, -1):
                if entries[idx].get("rev") == since_rev:
                    return entries[idx + 1 :][-limit:]
        return entries[-limit:]

    def _append_event(self, name: str, entry: dict[str, Any]) -> None:
        self.events_dir.mkdir(parents=True, exist_ok=True)
        path = self._event_path(name)
        existing = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        existing.append(json.dumps(entry, ensure_ascii=False))
        trimmed = existing[-MAX_EVENTS:]
        self._atomic_write(path, "\n".join(trimmed) + "\n")

    # ------------------------------------------------------------------
    # Nudge Inbox (shared with nudge.py)
    # ------------------------------------------------------------------

    def inbox(self) -> str:
        if not self.inbox_path.is_file():
            return ""
        return self.inbox_path.read_text(encoding="utf-8")

    def notify(self, text: str) -> None:
        said = " ".join(text.splitlines()).strip() or "read the board"
        stamp = _now_iso()
        entry = f"- {stamp} — {said}\n"
        with self._lock:
            existing = self.inbox()
            if _repeats_newest(existing, said, stamp):
                return
            self._atomic_write(self.inbox_path, existing + entry)

    def retire_marks(self, upto: str = "", identity: str = "") -> int:
        cutoff = None
        if upto:
            cutoff = _stamp(upto)
            if cutoff is None:
                raise UnknownStamp(upto)
        wanted = identity.strip().lower()
        with self._lock:
            kept: list[str] = []
            retired = 0
            for line in self.inbox().splitlines(keepends=True):
                stamp = _mark_stamp(line)
                if stamp is None:
                    kept.append(line)
                    continue
                take = (
                    mark_id(line) == wanted
                    if wanted
                    else cutoff is None or stamp <= cutoff
                )
                if take:
                    retired += 1
                    continue
                kept.append(line)
            if retired:
                self._atomic_write(self.inbox_path, "".join(kept))
            return retired

    # ------------------------------------------------------------------
    # Internal file helpers
    # ------------------------------------------------------------------

    def _board_path(self, name: str) -> Path:
        if not NAME_PATTERN.match(name) or name.endswith(".excalidraw"):
            raise InvalidName(name)
        return self.boards_dir / f"{name}.excalidraw"

    def _event_path(self, name: str) -> Path:
        return self.events_dir / f"{name}.jsonl"

    def _legacy_annotation_path(self, name: str) -> Path:
        """Where a board older than the canvas rewrite kept its margin notes.

        Nothing reads or writes this file any more -- the rewrite moved notes onto the
        canvas -- but a board that predates it still has one, and nothing deleted it
        when its board went. So the folder collected notes no page could reach.
        """
        return self.meta_dir / f"{name}.annotations.json"

    def _filter_app_state(self, state: dict[str, Any]) -> dict[str, Any]:
        filtered = {k: state[k] for k in PERSISTED_APP_STATE_KEYS if k in state}
        filtered.setdefault("viewBackgroundColor", "#ffffff")
        return filtered

    def _write_board_file(
        self,
        path: Path,
        title: str,
        elements: list[dict[str, Any]],
        app_state: dict[str, Any],
        files: dict[str, dict[str, Any]],
    ) -> None:
        payload = {
            "type": "excalidraw",
            "version": 2,
            "source": "zrb-board",
            "title": title,
            "elements": elements,
            "appState": app_state,
            "files": files,
        }
        self._atomic_write(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")

    def _atomic_write(self, path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            handle.write(content)
            temporary = Path(handle.name)
        os.replace(temporary, path)

    def _atomic_write_bytes(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "wb", dir=path.parent, delete=False
        ) as handle:
            handle.write(data)
            temporary = Path(handle.name)
        os.replace(temporary, path)
