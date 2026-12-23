import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Excalidraw,
  MainMenu,
  exportToBlob,
  viewportCoordsToSceneCoords,
} from "@excalidraw/excalidraw";
import MarkdownCard from "./MarkdownCard.jsx";
import BoardCard from "./BoardCard.jsx";
import {
  createBoardCardElement,
  createMarkdownCardElement,
  isBoardCardElement,
  isBoardEmbedLink,
  isMarkdownCardElement,
  isMarkdownEmbedLink,
  partitionFiles,
  planPostSaveSync,
  reconcileElements,
  sceneSignature,
  selectionContext,
  shouldRecordContentHeight,
} from "./helpers.js";
import { setCollapseBelow, setZoom } from "./zoomStore.js";

function blobToDataURL(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onloadend = () => resolve(String(reader.result || ""));
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

async function hydrateFiles(serverFiles) {
  const hydrated = {};
  const cache = {};
  await Promise.all(
    Object.entries(serverFiles || {}).map(async ([fileId, meta]) => {
      if (!meta || !meta.url) return;
      try {
        const res = await fetch(meta.url);
        if (!res.ok) return;
        const blob = await res.blob();
        const dataURL = await blobToDataURL(blob);
        hydrated[fileId] = {
          id: fileId,
          mimeType: meta.mimeType || blob.type || "image/png",
          dataURL,
          created: meta.created || Date.now(),
        };
        cache[fileId] = {
          assetId: meta.assetId,
          mimeType: meta.mimeType || blob.type || "image/png",
        };
      } catch {
        // Ignore broken individual asset fetch so rest of canvas still loads.
      }
    }),
  );
  return { hydrated, cache };
}

export default function CanvasView({ name, onBack, onOpen }) {
  const [initialData, setInitialData] = useState(null);
  const [title, setTitle] = useState(name);
  const [allBoards, setAllBoards] = useState([]);
  const [agentName, setAgentName] = useState("agent");
  const [userName, setUserName] = useState("user");
  const [rev, setRev] = useState("");
  const [saveState, setSaveState] = useState("saved"); // saved | saving | error
  const [loadError, setLoadError] = useState("");
  const [toast, setToast] = useState("");
  const [editingCardId, setEditingCardId] = useState(null);
  const [boardPickerOpen, setBoardPickerOpen] = useState(false);
  const [insertMenuOpen, setInsertMenuOpen] = useState(false);

  // Rename: the title field replaces the board switcher while it is open.
  const [renaming, setRenaming] = useState(false);
  const [draftTitle, setDraftTitle] = useState("");

  // Ask Tara popover state
  const [nudgeOpen, setNudgeOpen] = useState(false);
  const [nudgeMsg, setNudgeMsg] = useState("");
  const [attachSnap, setAttachSnap] = useState(false);
  const [nudgeSending, setNudgeSending] = useState(false);
  const [nudgeScope, setNudgeScope] = useState({
    scope: "board",
    selectedCount: 0,
    targetIds: [],
    elementsToExport: [],
    suggestSnapshot: false,
  });

  const apiRef = useRef(null);
  const revRef = useRef("");
  const lastSigRef = useRef("");
  const uploadedCacheRef = useRef({});
  const saveTimerRef = useRef(null);
  const inFlightSaveRef = useRef(null);
  const pendingSaveRef = useRef(false);
  const toastTimerRef = useRef(null);
  // One press of Enter, or one click away, renames once: the field closes either
  // way, and a blur that follows a handled commit must not rename a second time.
  const renameHandledRef = useRef(false);

  const showToast = useCallback((msg) => {
    setToast(msg);
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    toastTimerRef.current = setTimeout(() => setToast(""), 3200);
  }, []);

  // Load initial board + board switcher list
  useEffect(() => {
    let cancelled = false;
    setInitialData(null);
    setLoadError("");
    uploadedCacheRef.current = {};

    async function load() {
      try {
        const [boardRes, listRes, cfgRes] = await Promise.all([
          fetch(`/api/boards/${encodeURIComponent(name)}`),
          fetch("/api/boards"),
          fetch("/api/config"),
        ]);
        if (!boardRes.ok) {
          throw new Error(
            boardRes.status === 404
              ? `Board "${name}" not found.`
              : `HTTP ${boardRes.status}`,
          );
        }
        const data = await boardRes.json();
        const listData = listRes.ok ? await listRes.json() : { boards: [] };
        const cfgData = cfgRes.ok ? await cfgRes.json() : {};
        const { hydrated, cache } = await hydrateFiles(data.files);

        if (cancelled) return;
        uploadedCacheRef.current = cache;
        revRef.current = data.rev || "";
        lastSigRef.current = sceneSignature(data.elements || [], data.appState || {});
        setRev(data.rev || "");
        setTitle(data.title || name);
        setAllBoards(listData.boards || []);
        if (cfgData.agentName) setAgentName(cfgData.agentName);
        if (cfgData.userName) setUserName(cfgData.userName);
        if (cfgData.collapseBelow) setCollapseBelow(cfgData.collapseBelow);
        setInitialData({
          elements: data.elements || [],
          appState: {
            ...(data.appState || {}),
            collaborators: new Map(),
          },
          files: hydrated,
        });
      } catch (err) {
        if (!cancelled) setLoadError(err.message);
      }
    }
    load();
    return () => {
      cancelled = true;
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    };
  }, [name]);

  // Flush scene + externalized pasted images to backend.
  // If a save is already in-flight, await it and flush any newer pending edits so
  // callers (such as submitNudge) never act on stale persisted state.
  const flushSave = useCallback(
    async ({ strict = false } = {}) => {
      const api = apiRef.current;
      if (!api) return true;

      while (inFlightSaveRef.current) {
        pendingSaveRef.current = true;
        await inFlightSaveRef.current;
      }

      const run = async () => {
        while (true) {
          pendingSaveRef.current = false;
          const elements = api.getSceneElementsIncludingDeleted();
          const appState = api.getAppState();
          const files = api.getFiles();
          const sig = sceneSignature(elements, appState);
          const { toUpload, manifest } = partitionFiles(files, uploadedCacheRef.current, elements);

          if (sig === lastSigRef.current && toUpload.length === 0) {
            return true;
          }

          setSaveState("saving");
          try {
            for (const item of toUpload) {
              const upRes = await fetch("/api/assets", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ dataURL: item.dataURL }),
              });
              if (!upRes.ok) {
                const body = await upRes.json().catch(() => ({}));
                throw new Error(body.detail || `Image upload failed (${upRes.status})`);
              }
              const savedAsset = await upRes.json();
              uploadedCacheRef.current[item.fileId] = {
                assetId: savedAsset.assetId,
                mimeType: savedAsset.mimeType,
              };
              manifest[item.fileId] = {
                id: item.fileId,
                assetId: savedAsset.assetId,
                mimeType: savedAsset.mimeType,
                created: item.created,
              };
            }

            const res = await fetch(`/api/boards/${encodeURIComponent(name)}`, {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                elements,
                appState: {
                  viewBackgroundColor: appState.viewBackgroundColor,
                  gridSize: appState.gridSize,
                  gridStep: appState.gridStep,
                  gridModeEnabled: appState.gridModeEnabled,
                },
                files: manifest,
                rev: revRef.current || null,
                actor: userName,
                merge: true,
              }),
            });
            if (!res.ok) throw new Error(`Save failed (${res.status})`);
            const saved = await res.json();
            const persistedFileIds = new Set(Object.keys(saved.files || {}));
            for (const fid of Object.keys(uploadedCacheRef.current)) {
              if (!persistedFileIds.has(fid)) {
                delete uploadedCacheRef.current[fid];
              }
            }
            const missingFiles = {};
            for (const [fid, meta] of Object.entries(saved.files || {})) {
              if (!uploadedCacheRef.current[fid]) {
                missingFiles[fid] = meta;
              }
            }
            if (Object.keys(missingFiles).length > 0) {
              const { hydrated, cache } = await hydrateFiles(missingFiles);
              uploadedCacheRef.current = { ...uploadedCacheRef.current, ...cache };
              api.addFiles(Object.values(hydrated));
            }

            const plan = planPostSaveSync({
              sentElements: elements,
              sentAppState: appState,
              savedElements: saved.elements,
              currentElements: api.getSceneElementsIncludingDeleted(),
              currentAppState: api.getAppState(),
            });
            if (plan.adoptRev) {
              revRef.current = saved.rev;
              setRev(saved.rev);
            }
            lastSigRef.current = plan.nextSig;
            if (plan.applyElements) {
              api.updateScene({ elements: plan.applyElements });
            }
            if (!plan.needsFollowUpSave) {
              setSaveState("saved");
              if (!pendingSaveRef.current) {
                return true;
              }
            }
          } catch (err) {
            setSaveState("error");
            showToast(err.message);
            if (strict) throw err;
            return false;
          }
        }
      };

      const promise = run().finally(() => {
        if (inFlightSaveRef.current === promise) {
          inFlightSaveRef.current = null;
        }
      });
      inFlightSaveRef.current = promise;
      return promise;
    },
    [name, userName, showToast],
  );

  // Live SSE sync: pull updates whenever the agent (or another tab) patches the board.
  useEffect(() => {
    if (!initialData) return;
    const es = new EventSource(`/api/boards/${encodeURIComponent(name)}/stream`);

    es.addEventListener("update", async (event) => {
      try {
        const msg = JSON.parse(event.data || "{}");
        if (!msg.rev || msg.rev === revRef.current) return;

        const res = await fetch(`/api/boards/${encodeURIComponent(name)}`);
        if (!res.ok) return;
        const remote = await res.json();
        const api = apiRef.current;
        if (!api) return;

        // Hydrate any new image assets added remotely.
        const missingFiles = {};
        for (const [fid, meta] of Object.entries(remote.files || {})) {
          if (!uploadedCacheRef.current[fid]) {
            missingFiles[fid] = meta;
          }
        }
        if (Object.keys(missingFiles).length > 0) {
          const { hydrated, cache } = await hydrateFiles(missingFiles);
          uploadedCacheRef.current = { ...uploadedCacheRef.current, ...cache };
          api.addFiles(Object.values(hydrated));
        }

        const local = api.getSceneElementsIncludingDeleted();
        const merged = reconcileElements(local, remote.elements || []);
        revRef.current = remote.rev;
        setRev(remote.rev);
        // A rename rides on the revision, not on the element list, so the title
        // has to be read from the fetched board or the canvas keeps the old one.
        if (remote.title) {
          setTitle(remote.title);
          setAllBoards((prev) =>
            prev.map((b) => (b.name === name ? { ...b, title: remote.title } : b)),
          );
        }
        lastSigRef.current = sceneSignature(merged, api.getAppState());
        api.updateScene({ elements: merged });

        if (msg.actor && msg.actor !== userName) {
          const count = Array.isArray(msg.changes) ? msg.changes.length : 0;
          showToast(
            `${msg.actor} updated the board${count ? ` (${count} change${count === 1 ? "" : "s"})` : ""}`,
          );
        }
      } catch {
        // Keep SSE resilient to transient errors.
      }
    });

    return () => es.close();
  }, [name, userName, initialData, showToast]);

  // A rename is a patch op, the same one BoardPatch sends: the board's title lives
  // beside its elements, so the canvas saves the scene first and then renames.
  const commitRename = useCallback(async () => {
    if (renameHandledRef.current) return;
    renameHandledRef.current = true;
    const next = draftTitle.trim();
    setRenaming(false);
    if (!next || next === title) return;
    try {
      const savedOk = await flushSave({ strict: true });
      if (!savedOk) return;
      const res = await fetch(`/api/boards/${encodeURIComponent(name)}/patch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ops: [{ op: "rename", title: next }],
          actor: userName,
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || `Rename failed (${res.status})`);
      // The title is part of the revision, so the board's rev moves here; adopting
      // it now keeps the save dot and the next PUT describing the board as it is.
      if (body.rev) {
        revRef.current = body.rev;
        setRev(body.rev);
      }
      setTitle(next);
      setAllBoards((prev) =>
        prev.map((b) => (b.name === name ? { ...b, title: next } : b)),
      );
      showToast(`Renamed to "${next}"`);
    } catch (err) {
      showToast(err.message);
    }
  }, [draftTitle, title, name, userName, flushSave, showToast]);

  const handleChange = useCallback(
    (elements, appState, files) => {
      const sig = sceneSignature(elements, appState);
      const { toUpload } = partitionFiles(files, uploadedCacheRef.current);
      if (sig === lastSigRef.current && toUpload.length === 0) return;

      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
      saveTimerRef.current = setTimeout(() => {
        flushSave();
      }, 650);
    },
    [flushSave],
  );

  const openNudgePopover = useCallback(() => {
    const api = apiRef.current;
    if (!api) return;
    const ctx = selectionContext(
      api.getSceneElements(),
      api.getAppState().selectedElementIds,
    );
    setNudgeScope(ctx);
    setAttachSnap(ctx.suggestSnapshot);
    setNudgeOpen(true);
  }, []);

  // Cmd/Ctrl + Shift + Enter opens the Ask Tara popover directly from the canvas.
  useEffect(() => {
    function onKeyDown(e) {
      if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key === "Enter") {
        e.preventDefault();
        openNudgePopover();
      } else if (e.key === "Escape" && nudgeOpen) {
        setNudgeOpen(false);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [openNudgePopover, nudgeOpen]);

  async function submitNudge(e) {
    e.preventDefault();
    const api = apiRef.current;
    if (!api) return;
    setNudgeSending(true);
    try {
      // Flush latest edits (and wait for any in-flight save) before notifying the agent.
      if (saveTimerRef.current) {
        clearTimeout(saveTimerRef.current);
        saveTimerRef.current = null;
      }
      const savedOk = await flushSave({ strict: true });
      if (!savedOk) return;

      let snapshotPath = "";
      if (attachSnap && nudgeScope.elementsToExport.length > 0) {
        const blob = await exportToBlob({
          elements: nudgeScope.elementsToExport,
          appState: {
            exportBackground: true,
            viewBackgroundColor: api.getAppState().viewBackgroundColor || "#ffffff",
          },
          files: api.getFiles(),
          maxWidthOrHeight: 1280,
          exportPadding: 20,
        });
        const dataURL = await blobToDataURL(blob);
        const snapRes = await fetch("/api/snapshots", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            board: name,
            dataURL,
            targets: nudgeScope.targetIds,
            label: nudgeMsg.trim().slice(0, 80),
          }),
        });
        if (!snapRes.ok) throw new Error(`Snapshot upload failed (${snapRes.status})`);
        const snap = await snapRes.json();
        snapshotPath = snap.path || "";
      }

      const inboxRes = await fetch("/api/inbox", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          board: name,
          targets: nudgeScope.targetIds,
          snapshot: snapshotPath,
          message: nudgeMsg.trim(),
        }),
      });
      if (!inboxRes.ok) throw new Error(`Nudge failed (${inboxRes.status})`);

      setNudgeMsg("");
      setNudgeOpen(false);
      const who = agentName === "agent" ? "agent" : agentName;
      showToast(
        snapshotPath
          ? `Nudged ${who} with visual snapshot!`
          : `Nudged ${who} on this board!`,
      );
    } catch (err) {
      showToast(err.message);
    } finally {
      setNudgeSending(false);
    }
  }

  const clearEditingCard = useCallback((id) => {
    setEditingCardId((cur) => (cur === id ? null : cur));
  }, []);

  const handleUpdateMarkdownCard = useCallback((elementId, patch) => {
    const api = apiRef.current;
    if (!api) return;
    const current = api.getSceneElementsIncludingDeleted();
    let changed = false;
    const next = current.map((el) => {
      if (!el || el.id !== elementId) return el;
      changed = true;
      const customData = {
        ...(el.customData || {}),
        kind: "markdown",
        title: patch.title ?? el.customData?.title ?? "",
        markdown: patch.markdown ?? el.customData?.markdown ?? "",
      };
      // A measurement of the old text says nothing about the new text: drop it
      // and let the card measure again.
      if (customData.markdown !== (el.customData?.markdown ?? "")) {
        delete customData.contentHeight;
      }
      return {
        ...el,
        version: Number(el.version || 0) + 1,
        versionNonce: Math.floor(Math.random() * 2_000_000_000),
        updated: Date.now(),
        customData,
      };
    });
    if (!changed) return;
    api.updateScene({ elements: next });
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      flushSave();
    }, 300);
  }, [flushSave]);

  // The card reports how tall its content renders; record it on the element so
  // it travels through the normal save. `updateScene` fires onChange, which
  // schedules that save, so no timer of our own.
  const handleMeasureMarkdownCard = useCallback((elementId, contentHeight) => {
    const api = apiRef.current;
    if (!api) return;
    const current = api.getSceneElementsIncludingDeleted();
    let changed = false;
    const next = current.map((el) => {
      if (!el || el.id !== elementId || el.isDeleted) return el;
      // Re-check against the live element: the card's view of it may be stale.
      if (!shouldRecordContentHeight(el.customData?.contentHeight, contentHeight)) {
        return el;
      }
      changed = true;
      return {
        ...el,
        version: Number(el.version || 0) + 1,
        versionNonce: Math.floor(Math.random() * 2_000_000_000),
        updated: Date.now(),
        customData: { ...(el.customData || {}), contentHeight },
      };
    });
    if (changed) api.updateScene({ elements: next });
  }, []);

  const handleAddMarkdownCard = useCallback(() => {
    const api = apiRef.current;
    if (!api) return;
    const appState = api.getAppState();
    const width = 460;
    const height = 320;
    const center = viewportCoordsToSceneCoords(
      {
        clientX: (appState.offsetLeft || 0) + (appState.width || 960) / 2,
        clientY: (appState.offsetTop || 0) + (appState.height || 640) / 2,
      },
      appState,
    );
    const card = createMarkdownCardElement({
      x: center.x - width / 2,
      y: center.y - height / 2,
      width,
      height,
    });
    const existing = api.getSceneElementsIncludingDeleted();
    api.updateScene({
      elements: [...existing, card],
      appState: {
        selectedElementIds: { [card.id]: true },
        activeEmbeddable: { element: card, state: "active" },
      },
    });
    setEditingCardId(card.id);
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      flushSave();
    }, 300);
  }, [flushSave]);

  const insertBoardCard = useCallback(
    (targetName) => {
      const api = apiRef.current;
      if (!api) return;
      const appState = api.getAppState();
      const width = 320;
      const height = 140;
      const center = viewportCoordsToSceneCoords(
        {
          clientX: (appState.offsetLeft || 0) + (appState.width || 960) / 2,
          clientY: (appState.offsetTop || 0) + (appState.height || 640) / 2,
        },
        appState,
      );
      const target = allBoards.find((board) => board.name === targetName);
      const card = createBoardCardElement({
        board: targetName,
        title: target?.title || targetName,
        x: center.x - width / 2,
        y: center.y - height / 2,
        width,
        height,
      });
      const existing = api.getSceneElementsIncludingDeleted();
      api.updateScene({
        elements: [...existing, card],
        appState: { selectedElementIds: { [card.id]: true } },
      });
      setBoardPickerOpen(false);
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
      saveTimerRef.current = setTimeout(() => {
        flushSave();
      }, 300);
    },
    [allBoards, flushSave],
  );

  const validateEmbeddable = useCallback(
    (link) => (isMarkdownEmbedLink(link) || isBoardEmbedLink(link) ? true : undefined),
    [],
  );

  const renderEmbeddable = useCallback(
    (element, appState) => {
      if (isBoardCardElement(element)) {
        return (
          <BoardCard
            element={element}
            boards={allBoards}
            currentName={name}
            theme={appState?.theme || "light"}
            onOpen={onOpen}
          />
        );
      }
      if (!isMarkdownCardElement(element)) return null;
      return (
        <MarkdownCard
          element={element}
          theme={appState?.theme || "light"}
          startEditing={editingCardId === element.id}
          onClearStartEditing={clearEditingCard}
          onUpdate={handleUpdateMarkdownCard}
          onMeasure={handleMeasureMarkdownCard}
        />
      );
    },
    [
      allBoards,
      editingCardId,
      clearEditingCard,
      handleUpdateMarkdownCard,
      handleMeasureMarkdownCard,
      name,
      onOpen,
    ],
  );

  if (loadError) {
    return (
      <div className="list-shell">
        <div className="error-banner">{loadError}</div>
        <button type="button" className="btn-secondary" onClick={onBack}>
          ← Back to boards
        </button>
      </div>
    );
  }

  if (!initialData) {
    return <div className="loading-screen">Loading board "{name}"…</div>;
  }

  const nudgeLabel = agentName === "agent" ? "Nudge" : `Ask ${agentName}`;
  const nudgeTitle = agentName === "agent" ? "Nudge agent" : `Nudge ${agentName}`;

  return (
    <div className="canvas-root">
      <Excalidraw
        excalidrawAPI={(api) => {
          apiRef.current = api;
          setZoom(api.getAppState().zoom?.value);
        }}
        initialData={initialData}
        onChange={handleChange}
        // Cards collapse to their titles when the camera is far out; the zoom
        // reaches them through zoomStore, not through renderEmbeddable's props.
        onScrollChange={(_scrollX, _scrollY, zoom) => setZoom(zoom?.value ?? zoom)}
        validateEmbeddable={validateEmbeddable}
        renderEmbeddable={renderEmbeddable}
        renderTopRightUI={() => (
          <div className="topbar-actions">
            <div className="insert-menu">
              <button
                type="button"
                className="topbar-btn topbar-btn--icon"
                onClick={() => setInsertMenuOpen((open) => !open)}
                title="Insert a card"
                aria-label="Insert a card"
                aria-expanded={insertMenuOpen}
              >
                ＋
              </button>
              {insertMenuOpen && (
                <div className="insert-menu-popover" role="menu">
                  <button
                    type="button"
                    role="menuitem"
                    className="insert-menu-item"
                    onClick={() => {
                      setInsertMenuOpen(false);
                      handleAddMarkdownCard();
                    }}
                  >
                    <span className="insert-menu-glyph" aria-hidden="true">MD</span>
                    Markdown card
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="insert-menu-item"
                    onClick={() => {
                      setInsertMenuOpen(false);
                      setBoardPickerOpen(true);
                    }}
                  >
                    <span className="insert-menu-glyph insert-menu-glyph--symbol" aria-hidden="true">⊞</span>
                    Board card
                  </button>
                </div>
              )}
            </div>
            <button
              type="button"
              className="topbar-btn topbar-btn--icon"
              onClick={onBack}
              title="All boards"
              aria-label="All boards"
            >
              ←
            </button>
            {renaming ? (
              <input
                type="text"
                className="board-select board-rename-input"
                aria-label="Board title"
                autoFocus
                value={draftTitle}
                onChange={(e) => setDraftTitle(e.target.value)}
                onBlur={commitRename}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    commitRename();
                  } else if (e.key === "Escape") {
                    e.preventDefault();
                    renameHandledRef.current = true;
                    setRenaming(false);
                  }
                }}
              />
            ) : (
              <>
                <select
                  className="board-select"
                  value={name}
                  aria-label="Switch board"
                  onChange={(e) => {
                    if (e.target.value && e.target.value !== name) {
                      onOpen(e.target.value);
                    }
                  }}
                >
                  {allBoards.map((b) => (
                    <option key={b.name} value={b.name}>
                      {b.title}
                    </option>
                  ))}
                  {!allBoards.some((b) => b.name === name) && (
                    <option value={name}>{title}</option>
                  )}
                </select>
                <button
                  type="button"
                  className="topbar-btn topbar-btn--icon"
                  onClick={() => {
                    renameHandledRef.current = false;
                    setDraftTitle(title);
                    setRenaming(true);
                  }}
                  title={`Rename this board (now "${title}")`}
                  aria-label="Rename board"
                >
                  ✎
                </button>
              </>
            )}
            <span
              className={`save-dot save-dot--${saveState}`}
              title={
                saveState === "saving"
                  ? "Saving…"
                  : saveState === "error"
                    ? "Save failed — will retry on next edit"
                    : `Saved (rev ${rev || "—"})`
              }
              aria-label={saveState}
            />
            <button
              type="button"
              className="topbar-btn topbar-btn--primary"
              onClick={openNudgePopover}
              title={`${nudgeTitle} about your selection or board (Cmd+Shift+Enter)`}
            >
              ✦ {nudgeLabel}
            </button>
          </div>
        )}
      >
        <MainMenu>
          <MainMenu.DefaultItems.Export />
          {/* The background is a per-board appState colour, saved with the
              scene, so its swatch belongs beside Export: both act on the whole
              board rather than on a selection. */}
          <MainMenu.DefaultItems.ChangeCanvasBackground />
          <MainMenu.DefaultItems.SearchMenu />
          <MainMenu.DefaultItems.Help />
        </MainMenu>
      </Excalidraw>

      {boardPickerOpen && (
        <div
          className="board-picker-backdrop"
          onClick={() => setBoardPickerOpen(false)}
        >
          <div
            className="board-picker"
            role="dialog"
            aria-modal="true"
            aria-label="Insert a board card"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="board-picker-header">
              <strong>Insert a board card</strong>
              <span className="board-picker-hint">
                Pick the board this tile opens.
              </span>
            </div>
            <div className="board-picker-list">
              {allBoards.filter((board) => board.name !== name).length === 0 && (
                <div className="board-picker-empty">
                  This is the only board so far — make another one first.
                </div>
              )}
              {allBoards
                .filter((board) => board.name !== name)
                .map((board) => (
                  <button
                    key={board.name}
                    type="button"
                    className="board-picker-item"
                    onClick={() => insertBoardCard(board.name)}
                  >
                    <span className="board-picker-item-title">
                      {board.title || board.name}
                    </span>
                    <span className="board-picker-item-meta">
                      {board.name} · {board.frames?.length ?? 0} frames ·{" "}
                      {board.elements ?? 0} elements
                    </span>
                  </button>
                ))}
            </div>
            <div className="board-picker-footer">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setBoardPickerOpen(false)}
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}

      {nudgeOpen && (
        <div className="nudge-backdrop" onClick={() => setNudgeOpen(false)}>
          <form
            className="nudge-popover"
            onClick={(e) => e.stopPropagation()}
            onSubmit={submitNudge}
          >
            <div className="nudge-header">
              <strong>{nudgeTitle}</strong>
              <span className="nudge-scope">
                {nudgeScope.scope === "selection"
                  ? `${nudgeScope.selectedCount} selected element${nudgeScope.selectedCount === 1 ? "" : "s"}`
                  : "Whole board"}
              </span>
            </div>
            <textarea
              className="nudge-textarea"
              rows={3}
              autoFocus
              placeholder="Optional note or question (leave blank if your sticky/sketch speaks for itself)…"
              value={nudgeMsg}
              onChange={(e) => setNudgeMsg(e.target.value)}
            />
            <label className="nudge-checkbox">
              <input
                type="checkbox"
                checked={attachSnap}
                onChange={(e) => setAttachSnap(e.target.checked)}
                disabled={nudgeScope.elementsToExport.length === 0}
              />
              <span>
                Attach composited PNG snapshot
                {nudgeScope.suggestSnapshot ? " (recommended: image/sketch detected)" : ""}
              </span>
            </label>
            <div className="nudge-footer">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setNudgeOpen(false)}
                disabled={nudgeSending}
              >
                Cancel
              </button>
              <button
                type="submit"
                className="btn-primary"
                disabled={nudgeSending}
              >
                {nudgeSending ? "Sending…" : "Send nudge"}
              </button>
            </div>
          </form>
        </div>
      )}

      {toast && <div className="toast-pill">{toast}</div>}
    </div>
  );
}
