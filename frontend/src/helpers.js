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
