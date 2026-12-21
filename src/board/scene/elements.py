"""Factories for the Excalidraw element shapes the patch engine generates."""

from __future__ import annotations

import hashlib
import random
import time
from typing import Any

from board.scene.constants import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    LINE_HEIGHT,
    PALETTE,
)


def is_markdown_card(element: dict[str, Any]) -> bool:
    """True when *element* is an Excalidraw embeddable storing a rich Markdown card."""
    if element.get("type") != "embeddable":
        return False
    custom_data = element.get("customData")
    return isinstance(custom_data, dict) and custom_data.get("kind") == "markdown"


def is_board_card(element: dict[str, Any]) -> bool:
    """True when *element* is an Excalidraw embeddable naming another board."""
    if element.get("type") != "embeddable":
        return False
    custom_data = element.get("customData")
    return isinstance(custom_data, dict) and custom_data.get("kind") == "board"


def create_base_element(
    element_id: str,
    element_type: str,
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
        "id": element_id,
        "type": element_type,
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
        "seed": derive_seed(element_id),
        "version": 1,
        "versionNonce": create_nonce(),
        "isDeleted": False,
        "boundElements": [],
        "updated": get_now_ms(),
        "link": None,
        "locked": False,
    }


def create_text_element(
    element_id: str,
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
    element = create_base_element(
        element_id,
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
    element.update(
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
    return element


def bump_element(element: dict[str, Any]) -> None:
    """Advance an element's revision so every collaborator sees the change."""
    element["version"] = int(element.get("version", 1)) + 1
    element["versionNonce"] = create_nonce()
    element["updated"] = get_now_ms()


def resolve_colors(name: str | None, default: str = "blue") -> tuple[str, str]:
    key = (name or default).strip().lower()
    if key in PALETTE:
        return PALETTE[key]
    if key.startswith("#"):
        return (key, "transparent")
    return PALETTE[default]


def get_now_ms() -> int:
    return int(time.time() * 1000)


def derive_seed(seed_key: str) -> int:
    digest = hashlib.sha256(seed_key.encode("utf-8")).hexdigest()[:8]
    return int(digest, 16) % 2_000_000_000


def create_nonce() -> int:
    return random.randint(1, 2_000_000_000)
