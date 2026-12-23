"""Plan a copy of elements from one board's scene into another's.

`plan_transfer` is pure: it reads the two scenes and returns the elements to append to the
target, the image files they need, the id mapping, and the arrows it had to leave behind.
`Store.transfer` does the writing, so a failed plan never touches either board.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any

from board.scene.constants import DEFAULT_GAP
from board.scene.elements import bump_element
from board.scene.geometry import bounds_overlap, measure_bounds

TRANSFER_MODES = ("copy", "move")

_XY_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
_FIRST_SPOT = (80.0, 80.0)


class TransferError(ValueError):
    """The selection or placement cannot be carried out; nothing was written."""


@dataclass
class TransferPlan:
    elements: list[dict[str, Any]]
    files: dict[str, dict[str, Any]]
    mapping: dict[str, str]
    selected: list[str]
    roots: list[str]
    dropped: list[str]
    x: float
    y: float
    notes: list[str] = field(default_factory=list)


def parse_ids(raw: Any) -> list[str]:
    """Element ids from a list, a JSON list, or a comma/space separated string."""
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("["):
            try:
                raw = json.loads(text)
            except ValueError:
                raise TransferError("ids must be a list of element ids") from None
        else:
            raw = [part for part in re.split(r"[,\s]+", text) if part]
    if not isinstance(raw, list):
        raise TransferError("ids must be a list of element ids")
    seen: dict[str, None] = {}
    for item in raw:
        cleaned = str(item).strip()
        if cleaned:
            seen.setdefault(cleaned)
    if not seen:
        raise TransferError("ids must name at least one element or frame to transfer")
    return list(seen)


def _label_of(arrow_id: str, texts_in: dict[str, list[dict[str, Any]]]) -> str:
    for text in texts_in.get(arrow_id, []):
        label = " ".join(str(text.get("text") or "").split())
        if label:
            return f' "{label[:30]}"'
    return ""


def _binding_ids(arrow: dict[str, Any]) -> list[str]:
    found = []
    for key in ("startBinding", "endBinding"):
        binding = arrow.get(key)
        if isinstance(binding, dict) and binding.get("elementId"):
            found.append(str(binding["elementId"]))
    return found


def select_elements(
    elements: list[dict[str, Any]], ids: list[str]
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Expand *ids* to everything that must travel; return (elements, roots, dropped)."""
    active = {str(el["id"]): el for el in elements if "id" in el and not el.get("isDeleted")}
    missing = [i for i in ids if i not in active]
    if missing:
        raise TransferError(
            "no such element on the source board: " + ", ".join(missing)
        )

    children: dict[str, list[str]] = {}
    texts_in: dict[str, list[dict[str, Any]]] = {}
    groups: dict[str, list[str]] = {}
    arrows: list[dict[str, Any]] = []
    for eid, el in active.items():
        if el.get("frameId"):
            children.setdefault(str(el["frameId"]), []).append(eid)
        if el.get("type") == "text" and el.get("containerId"):
            texts_in.setdefault(str(el["containerId"]), []).append(el)
        for gid in el.get("groupIds") or []:
            groups.setdefault(str(gid), []).append(eid)
        if el.get("type") == "arrow":
            arrows.append(el)

    selected: set[str] = set()
    work = list(ids)

    def grow() -> None:
        while work:
            eid = work.pop()
            if eid in selected or eid not in active:
                continue
            selected.add(eid)
            el = active[eid]
            work.extend(children.get(eid, []))
            work.extend(str(t["id"]) for t in texts_in.get(eid, []))
            for gid in el.get("groupIds") or []:
                work.extend(groups.get(str(gid), []))
            container = el.get("containerId")
            if el.get("type") == "text" and container:
                work.append(str(container))

    grow()
    changed = True
    while changed:
        changed = False
        for arrow in arrows:
            aid = str(arrow["id"])
            ends = [i for i in _binding_ids(arrow) if i in active]
            if aid not in selected and len(ends) == 2 and all(i in selected for i in ends):
                work.append(aid)
                grow()
                changed = True

    dropped: list[str] = []
    for arrow in arrows:
        aid = str(arrow["id"])
        if aid not in selected:
            continue
        outside = [i for i in _binding_ids(arrow) if i in active and i not in selected]
        if not outside:
            continue
        selected.discard(aid)
        for text in texts_in.get(aid, []):
            selected.discard(str(text["id"]))
        dropped.append(
            f"arrow {aid}{_label_of(aid, texts_in)} is bound to "
            f"{', '.join(outside)}, which was not selected"
        )

    for arrow in arrows:
        aid = str(arrow["id"])
        if aid in selected:
            continue
        ends = [i for i in _binding_ids(arrow) if i in active]
        if any(i in selected for i in ends):
            others = [i for i in ends if i not in selected]
            reason = f"is bound to {', '.join(others)}, which was not selected" if others else (
                "has only one end on the selection"
            )
            dropped.append(f"arrow {aid}{_label_of(aid, texts_in)} {reason}")

    ordered = [el for el in elements if str(el.get("id", "")) in selected and not el.get("isDeleted")]
    if not ordered:
        raise TransferError("nothing left to transfer after dropping arrows with a missing end")
    roots = [
        str(el["id"])
        for el in ordered
        if not (el.get("type") == "text" and el.get("containerId") in selected)
    ]
    return ordered, roots, dropped


def _fresh(base: str, taken: set[str]) -> str:
    index = 2
    while f"{base}-{index}" in taken:
        index += 1
    chosen = f"{base}-{index}"
    taken.add(chosen)
    return chosen


def _bundle_bounds(elements: list[dict[str, Any]]) -> tuple[float, float, float, float]:
    boxes = [measure_bounds(el) for el in elements]
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def choose_spot(
    target_elements: list[dict[str, Any]], width: float, height: float, place: str
) -> tuple[float, float]:
    """Top-left of the bundle in the target scene for a `place` directive."""
    active = [el for el in target_elements if not el.get("isDeleted")]
    solid = [
        measure_bounds(el)
        for el in active
        if el.get("type") not in ("arrow", "line")
        and not (el.get("type") == "text" and el.get("containerId"))
    ]

    def auto() -> tuple[float, float]:
        if not solid:
            return _FIRST_SPOT
        return round(max(b[2] for b in solid) + DEFAULT_GAP, 1), round(min(b[1] for b in solid), 1)

    directive = (place or "auto").strip()
    if not directive or directive.lower() == "auto":
        return auto()
    match = _XY_RE.match(directive)
    if match:
        return float(match.group(1)), float(match.group(2))
    direction, _, reference = directive.partition(":")
    direction = direction.strip().lower()
    if direction not in ("right_of", "below") or not reference.strip():
        raise TransferError(
            f"unknown place {place!r}; use auto, 'x,y', right_of:<id>, or below:<id>"
        )
    ref_id = reference.strip()
    anchor = next((el for el in active if str(el.get("id")) == ref_id), None)
    if anchor is None:
        raise TransferError(f"place {place!r} names {ref_id!r}, which is not on the target board")
    x1, y1, x2, y2 = measure_bounds(anchor)
    x, y = (x2 + DEFAULT_GAP, y1) if direction == "right_of" else (x1, y2 + DEFAULT_GAP)
    for _ in range(60):
        candidate = (x, y, x + width, y + height)
        if not any(bounds_overlap(candidate, box, padding=16.0) for box in solid):
            return round(x, 1), round(y, 1)
        if direction == "right_of":
            y += height + 32.0
        else:
            x += width + 32.0
    return auto()


def plan_transfer(
    source_elements: list[dict[str, Any]],
    source_files: dict[str, dict[str, Any]],
    target_elements: list[dict[str, Any]],
    target_files: dict[str, dict[str, Any]],
    ids: list[str],
    place: str = "auto",
) -> TransferPlan:
    chosen, roots, dropped = select_elements(source_elements, ids)

    taken = {str(el["id"]) for el in target_elements if "id" in el}
    chosen_ids = [str(el["id"]) for el in chosen]
    mapping = {eid: eid for eid in chosen_ids if eid not in taken}
    taken.update(mapping)
    for eid in chosen_ids:
        if eid not in mapping:
            mapping[eid] = _fresh(eid, taken)

    target_groups = {str(g) for el in target_elements for g in el.get("groupIds") or []}
    group_taken = set(target_groups)
    group_map: dict[str, str] = {}
    for el in chosen:
        for gid in map(str, el.get("groupIds") or []):
            if gid in group_map:
                continue
            group_map[gid] = _fresh(gid, group_taken) if gid in target_groups else gid
            group_taken.add(group_map[gid])

    min_x, min_y, max_x, max_y = _bundle_bounds(chosen)
    x, y = choose_spot(target_elements, max_x - min_x, max_y - min_y, place)
    dx, dy = x - min_x, y - min_y

    files: dict[str, dict[str, Any]] = {}
    notes: list[str] = []
    copies: list[dict[str, Any]] = []
    for original in chosen:
        el = copy.deepcopy(original)
        el["id"] = mapping[str(original["id"])]
        el["x"] = round(float(el.get("x", 0)) + dx, 1)
        el["y"] = round(float(el.get("y", 0)) + dy, 1)
        el["frameId"] = mapping.get(str(el["frameId"])) if el.get("frameId") else None
        if el.get("containerId"):
            el["containerId"] = mapping.get(str(el["containerId"]))
        el["boundElements"] = [
            {**bound, "id": mapping[str(bound["id"])]}
            for bound in el.get("boundElements") or []
            if str(bound.get("id")) in mapping
        ]
        for key in ("startBinding", "endBinding"):
            binding = el.get(key)
            if isinstance(binding, dict):
                new_target = mapping.get(str(binding.get("elementId")))
                el[key] = {**binding, "elementId": new_target} if new_target else None
        el["groupIds"] = [group_map[str(g)] for g in el.get("groupIds") or []]
        # A diagram node (and a group title) names its group region by element id.
        custom = el.get("customData")
        if isinstance(custom, dict) and custom.get("group"):
            region = mapping.get(str(custom["group"]))
            el["customData"] = {**custom, "group": region} if region else {
                key: value for key, value in custom.items() if key != "group"
            }
        file_id = str(el.get("fileId") or "")
        if el.get("type") == "image" and file_id:
            meta = source_files.get(file_id)
            if meta and meta.get("assetId"):
                existing = target_files.get(file_id)
                if existing and existing.get("assetId") != meta.get("assetId"):
                    file_id = _fresh(file_id, set(target_files) | set(files))
                    el["fileId"] = file_id
                files[file_id] = {**meta, "id": file_id}
            else:
                notes.append(f"image {original['id']} has no stored file, so it may render empty")
        bump_element(el)
        copies.append(el)

    return TransferPlan(
        elements=copies,
        files=files,
        mapping=mapping,
        selected=chosen_ids,
        roots=roots,
        dropped=dropped,
        x=x,
        y=y,
        notes=notes,
    )
