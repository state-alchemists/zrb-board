/**
 * Pure, dependency-free canvas helpers (unit-tested directly with `node --test`).
 */

/**
 * Compute a lightweight signature of scene elements so pure pan/zoom/selection
 * changes never trigger unnecessary saves.
 */
export function elementsSignature(elements) {
  if (!Array.isArray(elements) || elements.length === 0) return "";
  return elements
    .map((el) => `${el.id}:${el.version ?? 0}:${el.versionNonce ?? 0}:${el.isDeleted ? 1 : 0}`)
    .join("|");
}

/**
 * Persisted canvas-level settings (excludes volatile camera/selection state).
 */
export function appStateSignature(appState) {
  const s = appState || {};
  return JSON.stringify([
    s.viewBackgroundColor ?? "#ffffff",
    s.gridSize ?? null,
    s.gridStep ?? null,
    Boolean(s.gridModeEnabled),
  ]);
}

/**
 * Combined signature of persisted elements and persisted canvas settings.
 */
export function sceneSignature(elements, appState) {
  return `${elementsSignature(elements)}::${appStateSignature(appState)}`;
}

/**
 * Decide how to reconcile the live canvas after a PUT /api/boards/{name} save.
 *
 * The backend may transform elements on save (for example re-anchoring arrows
 * stranded by a frame drag, or merging concurrent updates). When no local edits
 * happened while the request was in flight, apply the server's elements and
 * derive the saved signature from them. When local edits occurred during the
 * request, preserve them and run a follow-up save without advancing the
 * revision past unapplied server changes.
 */
export function planPostSaveSync({
  sentElements,
  sentAppState,
  savedElements,
  currentElements,
  currentAppState,
}) {
  const sentSig = sceneSignature(sentElements, sentAppState);
  const currentSig = sceneSignature(currentElements, currentAppState);
  const hasServerElements = Array.isArray(savedElements);
  const savedSig = hasServerElements
    ? sceneSignature(savedElements, sentAppState)
    : sentSig;
  const serverChangedElements =
    hasServerElements &&
    elementsSignature(savedElements) !== elementsSignature(sentElements);

  if (hasServerElements && currentSig === savedSig) {
    return {
      applyElements: null,
      adoptRev: true,
      nextSig: savedSig,
      needsFollowUpSave: false,
    };
  }

  const hasLocalEdits = currentSig !== sentSig;
  if (hasLocalEdits) {
    return {
      applyElements: null,
      adoptRev: !serverChangedElements,
      nextSig: serverChangedElements ? savedSig : sentSig,
      needsFollowUpSave: true,
    };
  }

  if (serverChangedElements) {
    return {
      applyElements: savedElements,
      adoptRev: true,
      nextSig: savedSig,
      needsFollowUpSave: false,
    };
  }

  return {
    applyElements: null,
    adoptRev: true,
    nextSig: sentSig,
    needsFollowUpSave: false,
  };
}

/**
 * Reconcile local and remote Excalidraw element arrays per-element using
 * Excalidraw's (version, versionNonce) ordering.
 */
export function reconcileElements(local, remote) {
  const localById = new Map();
  for (const el of local || []) {
    if (el && el.id) localById.set(el.id, el);
  }
  const merged = [];
  const seen = new Set();

  for (const rem of remote || []) {
    if (!rem || !rem.id) continue;
    seen.add(rem.id);
    const loc = localById.get(rem.id);
    if (!loc) {
      merged.push(rem);
      continue;
    }
    const remVer = Number(rem.version ?? 0);
    const locVer = Number(loc.version ?? 0);
    if (remVer > locVer) {
      merged.push(rem);
    } else if (locVer > remVer) {
      merged.push(loc);
    } else {
      const remNonce = Number(rem.versionNonce ?? 0);
      const locNonce = Number(loc.versionNonce ?? 0);
      merged.push(remNonce >= locNonce ? rem : loc);
    }
  }

  for (const loc of local || []) {
    if (loc && loc.id && !seen.has(loc.id)) {
      merged.push(loc);
    }
  }
  return merged;
}

/**
 * Given Excalidraw's `files` map and a cache of already-uploaded `fileId -> assetMeta`,
 * return which files still need uploading and the lightweight `files` payload to save
 * (never embedding base64 dataURLs when an assetId is already known).
 * When `elements` is provided, only files referenced by active (non-deleted) elements
 * are included so deleted images are never re-uploaded.
 */
export function partitionFiles(files, uploadedCache, elements = null) {
  const toUpload = [];
  const manifest = {};
  let activeFileIds = null;
  if (Array.isArray(elements)) {
    activeFileIds = new Set();
    for (const el of elements) {
      if (el && !el.isDeleted && el.fileId) {
        activeFileIds.add(String(el.fileId));
      }
    }
  }

  for (const [fileId, file] of Object.entries(files || {})) {
    if (!file || typeof file !== "object") continue;
    if (activeFileIds && !activeFileIds.has(fileId)) continue;
    const cached = uploadedCache?.[fileId];
    if (cached && cached.assetId) {
      manifest[fileId] = {
        id: fileId,
        assetId: cached.assetId,
        mimeType: cached.mimeType || file.mimeType || "image/png",
        created: file.created || Date.now(),
      };
      continue;
    }
    if (file.assetId) {
      manifest[fileId] = {
        id: fileId,
        assetId: file.assetId,
        mimeType: file.mimeType || "image/png",
        created: file.created || Date.now(),
      };
      continue;
    }
    if (typeof file.dataURL === "string" && file.dataURL.startsWith("data:image/")) {
      toUpload.push({
        fileId,
        dataURL: file.dataURL,
        mimeType: file.mimeType || "image/png",
        created: file.created || Date.now(),
      });
    }
  }
  return { toUpload, manifest };
}

/**
 * Inspect the current selection (or whole scene if nothing is selected) to pick
 * clean target IDs for a nudge and decide whether a visual snapshot should be
 * auto-enabled (true whenever images or freehand strokes are in scope).
 */
export function selectionContext(elements, selectedElementIds) {
  const active = (elements || []).filter((el) => el && !el.isDeleted);
  const selectedKeys = Object.keys(selectedElementIds || {}).filter(
    (k) => selectedElementIds[k],
  );
  const selectedSet = new Set(selectedKeys);

  const chosen =
    selectedSet.size > 0
      ? active.filter((el) => selectedSet.has(el.id))
      : active;

  // Prefer container/frame/shape IDs over bound text child IDs.
  const targetIds = [];
  const seen = new Set();
  for (const el of selectedSet.size > 0 ? chosen : []) {
    const id = el.type === "text" && el.containerId ? el.containerId : el.id;
    if (!seen.has(id)) {
      seen.add(id);
      targetIds.push(id);
    }
  }

  const hasVisuals = chosen.some(
    (el) => el.type === "image" || el.type === "freedraw",
  );

  return {
    scope: selectedSet.size > 0 ? "selection" : "board",
    selectedCount: targetIds.length,
    targetIds,
    elementsToExport: chosen,
    suggestSnapshot: hasVisuals,
  };
}

/**
 * Turn a human board title into a URL- and filename-safe board slug.
 */
export function slugifyBoardName(input) {
  const cleaned = String(input || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/^[^a-z0-9]+/, "")
    .replace(/-+$/, "");
  return cleaned.slice(0, 64);
}

/**
 * The link Excalidraw stores on a zrb-board Markdown card embeddable.
 */
export const MARKDOWN_EMBED_LINK = "https://zrb-board.local/markdown";

/**
 * The link Excalidraw stores on a zrb-board card that names another board.
 */
export const BOARD_EMBED_LINK = "https://zrb-board.local/board";

/**
 * True when an element is a zrb-board card naming another board.
 */
export function isBoardCardElement(el) {
  if (!el || el.type !== "embeddable") return false;
  if (el.customData && el.customData.kind === "board") return true;
  const link = typeof el.link === "string" ? el.link.trim() : "";
  return link === BOARD_EMBED_LINK;
}

/**
 * True when an embeddable link belongs to a zrb-board board card.
 */
export function isBoardEmbedLink(link) {
  if (typeof link !== "string") return false;
  const trimmed = link.trim();
  return trimmed === BOARD_EMBED_LINK || trimmed.startsWith(`${BOARD_EMBED_LINK}/`);
}

/**
 * True when an Excalidraw element represents a zrb-board rich Markdown card.
 */
export function isMarkdownCardElement(el) {
  if (!el || el.type !== "embeddable") return false;
  if (el.customData && el.customData.kind === "markdown") return true;
  const link = typeof el.link === "string" ? el.link.trim() : "";
  return link === MARKDOWN_EMBED_LINK || link === "zrb://markdown";
}

/**
 * True when an embeddable link belongs to a zrb-board internal Markdown card.
 */
export function isMarkdownEmbedLink(link) {
  if (typeof link !== "string") return false;
  const trimmed = link.trim();
  return (
    trimmed === MARKDOWN_EMBED_LINK ||
    trimmed.startsWith(`${MARKDOWN_EMBED_LINK}/`) ||
    trimmed === "zrb://markdown" ||
    trimmed.startsWith("zrb://markdown/")
  );
}

/**
 * Build a fresh Excalidraw embeddable element representing a rich Markdown card.
 */
export function createMarkdownCardElement({
  id,
  x = 120,
  y = 120,
  width = 460,
  height = 320,
  title = "Notes",
  markdown = "## Heading\n\n- [ ] First item\n- [ ] Second item\n\n| Column | Value |\n| --- | --- |\n| Example | Ready |",
} = {}) {
  const safeId = id || `md_${Math.random().toString(36).slice(2, 10)}`;
  const seed = Math.floor(Math.random() * 2_000_000_000);
  const nonce = Math.floor(Math.random() * 2_000_000_000);
  return {
    id: safeId,
    type: "embeddable",
    x: Math.round(x),
    y: Math.round(y),
    width: Math.round(width),
    height: Math.round(height),
    angle: 0,
    strokeColor: "#ced4da",
    backgroundColor: "#ffffff",
    fillStyle: "solid",
    strokeWidth: 1,
    strokeStyle: "solid",
    roughness: 0,
    opacity: 100,
    groupIds: [],
    frameId: null,
    roundness: { type: 3 },
    seed,
    version: 1,
    versionNonce: nonce,
    isDeleted: false,
    boundElements: [],
    updated: Date.now(),
    link: MARKDOWN_EMBED_LINK,
    locked: false,
    customData: {
      kind: "markdown",
      title,
      markdown,
    },
  };
}

/**
 * Build a fresh Excalidraw embeddable element naming another board.
 */
export function createBoardCardElement({
  id,
  board,
  x = 120,
  y = 120,
  width = 320,
  height = 140,
  title = "",
} = {}) {
  const safeId = id || `bd_${Math.random().toString(36).slice(2, 10)}`;
  const seed = Math.floor(Math.random() * 2_000_000_000);
  const nonce = Math.floor(Math.random() * 2_000_000_000);
  return {
    id: safeId,
    type: "embeddable",
    x: Math.round(x),
    y: Math.round(y),
    width: Math.round(width),
    height: Math.round(height),
    angle: 0,
    strokeColor: "#0c8599",
    backgroundColor: "#c5f6fa",
    fillStyle: "solid",
    strokeWidth: 1,
    strokeStyle: "solid",
    roughness: 0,
    opacity: 100,
    groupIds: [],
    frameId: null,
    roundness: { type: 3 },
    seed,
    version: 1,
    versionNonce: nonce,
    isDeleted: false,
    boundElements: [],
    updated: Date.now(),
    link: BOARD_EMBED_LINK,
    locked: false,
    customData: {
      kind: "board",
      board: String(board || ""),
      title: String(title || ""),
    },
  };
}

/**
 * Toggle the Nth GFM task-list checkbox (`- [ ]` <-> `- [x]`) in *markdown*,
 * skipping lines inside fenced code blocks.
 */
export function toggleMarkdownCheckbox(markdown, targetIndex) {
  if (typeof markdown !== "string" || targetIndex < 0) return markdown;
  const lines = markdown.split("\n");
  let fence = null;
  let seen = 0;

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const fenceMatch = line.match(/^\s*(`{3,}|~{3,})/);
    if (fenceMatch) {
      const marker = fenceMatch[1][0];
      if (!fence) {
        fence = marker;
      } else if (fence === marker) {
        fence = null;
      }
      continue;
    }
    if (fence) continue;

    const taskMatch = line.match(/^(\s*(?:[-*+]|\d+\.)\s+\[)([ xX])(\].*)$/);
    if (!taskMatch) continue;
    if (seen === targetIndex) {
      const nextMark = taskMatch[2] === " " ? "x" : " ";
      lines[i] = `${taskMatch[1]}${nextMark}${taskMatch[3]}`;
      return lines.join("\n");
    }
    seen += 1;
  }
  return markdown;
}

/**
 * Below this zoom the canvas keeps only card titles, unless
 * `<prefix>_BOARD_COLLAPSE_BELOW` says otherwise.
 *
 * At 60% a 520-unit card is 312 pixels wide: body text that fits there is about
 * as small as it can be read rather than guessed at. Further out the body is a
 * grey wash, and the title is the only part that earns its space.
 */
export const COLLAPSE_BELOW = 0.6;

/**
 * Read a `#rgb` or `#rrggbb` colour; anything else is not a colour we paint.
 */
function parseHexColor(value) {
  const text = String(value ?? "").trim();
  const match = text.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
  if (!match) return null;
  const hex = match[1];
  const full = hex.length === 3 ? hex.split("").map((c) => c + c).join("") : hex;
  return {
    r: parseInt(full.slice(0, 2), 16),
    g: parseInt(full.slice(2, 4), 16),
    b: parseInt(full.slice(4, 6), 16),
    hex: `#${full.toLowerCase()}`,
  };
}

/**
 * Perceived brightness of a colour, 0 (black) to 1 (white).
 *
 * Unknown colours read as white, which is what a canvas with no background set
 * effectively is.
 */
export function relativeLuminance(value) {
  const rgb = parseHexColor(value);
  if (!rgb) return 1;
  const channel = (v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(rgb.r) + 0.7152 * channel(rgb.g) + 0.0722 * channel(rgb.b);
}

/**
 * What a board-list tile is painted in: the board's own canvas colour.
 *
 * `dark` says the tile needs light text, so the caller flips its classes
 * instead of guessing at a second colour.
 */
export function tilePalette(background) {
  const rgb = parseHexColor(background);
  const hex = rgb ? rgb.hex : "#ffffff";
  return { background: hex, dark: relativeLuminance(hex) < 0.45 };
}

/**
 * Does a board match a typed query by name, title or frame title?
 */
export function matchesBoardQuery(board, query) {
  const needle = String(query ?? "").trim().toLowerCase();
  if (!needle) return true;
  const fields = [board?.title, board?.name, ...(board?.frames || [])];
  return fields.some((value) => String(value ?? "").toLowerCase().includes(needle));
}

/**
 * The zoom a card should re-render at, or null when the canvas is close enough
 * to draw card bodies.
 *
 * Zoom is bucketed to steps of 0.02 so a wheel gesture costs a handful of
 * re-renders rather than one per tick; the bucket is also the divisor that keeps
 * a collapsed title the same size on screen at any zoom.
 *
 * `below` is the threshold — `COLLAPSE_BELOW` unless the board's own config
 * (`<prefix>_BOARD_COLLAPSE_BELOW`) says otherwise. Anything that cannot be a
 * zoom falls back to the default rather than hiding every card body.
 */
export function collapseBucket(zoom, below = COLLAPSE_BELOW) {
  const value = Number(zoom);
  const wanted = Number(below);
  const threshold = Number.isFinite(wanted) && wanted > 0 ? wanted : COLLAPSE_BELOW;
  if (!Number.isFinite(value) || value <= 0) return null;
  if (value >= threshold) return null;
  return Math.max(0.02, Math.round(value * 50) / 50);
}

// Collapsed-title metrics: line height and card padding mirror
// `.md-card--collapsed` / `.board-card--collapsed` in styles.css, where the
// padding is in em so it follows the title's own size rather than the card's width.
const TITLE_LINE_HEIGHT = 1.16;
const TITLE_PAD_EM = 0.35;
const TITLE_MIN_READABLE_PX = 5;
const TITLE_MAX_LINES = 6;

/**
 * How a collapsed title should be drawn: `{ px, lines }`, the font size in
 * screen pixels and how many lines of it the card has room for.
 *
 * A card 640 units wide at 18% zoom is 115 pixels wide: a title set at 18 pixels
 * would hold four letters. So the size follows the card's width on screen, and
 * its height, so a short card never clips its last line. Between 9 and 18 pixels
 * — unless the card is too short even for one line of 9 plus its padding, in
 * which case the font shrinks to fit that line, and below 5 pixels (unreadable)
 * `px` is 0: draw no title, only the card's colour. `lines` is what the line
 * clamp should be, so a title that does not fit ends in an ellipsis instead of
 * being cut mid-line.
 */
export function collapsedTitleFit(cardWidth, bucket, cardHeight) {
  const width = Number(cardWidth) > 0 ? Number(cardWidth) : 640;
  const zoom = Number(bucket) > 0 ? Number(bucket) : COLLAPSE_BELOW;
  const height = Number(cardHeight);
  const hasHeight = Number.isFinite(height) && height > 0;
  const byWidth = (width * zoom) / 9;
  // Five lines of title share the card's height, padding included.
  const byHeight = hasHeight ? (height * zoom) / 5 : Infinity;
  const wanted = Math.min(18, Math.max(9, Math.min(byWidth, byHeight)));
  // One line and its padding (above and below, in em) must fit the card.
  const room = hasHeight ? height * zoom : Infinity;
  const px = Math.min(wanted, room / (TITLE_LINE_HEIGHT + 2 * TITLE_PAD_EM));
  if (px < TITLE_MIN_READABLE_PX) return { px: 0, lines: 0 };
  const fitting = Math.floor((room - 2 * TITLE_PAD_EM * px) / (px * TITLE_LINE_HEIGHT) + 1e-9);
  return { px, lines: Math.max(1, Math.min(TITLE_MAX_LINES, fitting)) };
}

/**
 * Parse the current browser path into either the board list or a specific board name.
 */
export function parseRoute(pathname) {
  const match = String(pathname || "").match(/^\/[bd]\/([^/]+)\/?$/);
  if (match) {
    try {
      return { view: "board", name: decodeURIComponent(match[1]) };
    } catch {
      return { view: "board", name: match[1] };
    }
  }
  return { view: "list", name: null };
}

/**
 * A measured content height is only worth recording when it moved by more than
 * this many scene units. Sub-pixel layout jitter must not bump the element's
 * version: that would save the board again, and again, for nothing.
 */
export const CONTENT_HEIGHT_TOLERANCE = 2;

/**
 * Turn a card's layout measurements into the scene-unit content height that is
 * stored as `customData.contentHeight`.
 *
 * `offsetHeight`/`offsetWidth` ignore CSS transforms, so they are normally
 * already scene units (Excalidraw sizes the embeddable in scene units and
 * scales it by the zoom). Should the host ever size the card in screen pixels
 * instead, `sceneWidth / renderedWidth` is exactly the factor that undoes the
 * canvas zoom, so the result does not depend on the camera either way.
 *
 * Returns null when there is nothing trustworthy to record.
 */
export function measureContentHeight({
  headerHeight,
  bodyPaddingY,
  proseHeight,
  renderedWidth,
  sceneWidth,
}) {
  const parts = [headerHeight, bodyPaddingY, proseHeight].map(Number);
  if (parts.some((n) => !Number.isFinite(n) || n < 0)) return null;
  const rendered = Number(renderedWidth);
  const scene = Number(sceneWidth);
  let scale = 1;
  if (Number.isFinite(rendered) && rendered > 0 && Number.isFinite(scene) && scene > 0) {
    scale = scene / rendered;
  }
  const total = (parts[0] + parts[1] + parts[2]) * scale;
  if (!(total > 0)) return null;
  return Math.round(total);
}

/**
 * Should `next` replace the content height already stored on the element?
 * True for a first measurement and for any change larger than the tolerance.
 */
export function shouldRecordContentHeight(previous, next) {
  if (!Number.isFinite(next) || next <= 0) return false;
  const prev = Number(previous);
  if (!Number.isFinite(prev) || prev <= 0) return true;
  return Math.abs(next - prev) > CONTENT_HEIGHT_TOLERANCE;
}
