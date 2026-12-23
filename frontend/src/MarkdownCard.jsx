import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import DOMPurify from "dompurify";
import { Marked } from "marked";
import {
  measureContentHeight,
  shouldRecordContentHeight,
  toggleMarkdownCheckbox,
} from "./helpers.js";
import { useCardZoom } from "./zoomStore.js";

let mermaidPromise = null;
let mermaidRenderSeq = 0;
let purifyHooksInstalled = false;

function ensurePurifyHooks() {
  if (purifyHooksInstalled) return;
  purifyHooksInstalled = true;
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A") {
      const href = (node.getAttribute("href") || "").trim();
      if (!/^(https?:|mailto:)/i.test(href)) {
        node.removeAttribute("href");
      } else {
        node.setAttribute("target", "_blank");
        node.setAttribute("rel", "noopener noreferrer");
      }
    }
    if (node.tagName === "INPUT") {
      const isTaskCheckbox =
        node.getAttribute("type") === "checkbox" &&
        node.hasAttribute("data-checkbox-idx");
      if (!isTaskCheckbox) {
        node.remove();
      }
    }
  });
}

function loadMermaid() {
  if (!mermaidPromise) {
    mermaidPromise = import("mermaid").then((mod) => mod.default || mod);
  }
  return mermaidPromise;
}

function escapeHtml(text) {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function compileMarkdown(markdown) {
  ensurePurifyHooks();
  const mermaidBlocks = [];
  let checkboxIdx = 0;

  const instance = new Marked({
    gfm: true,
    breaks: true,
    renderer: {
      code(token) {
        const lang = String(token.lang || "").trim().toLowerCase();
        const raw = String(token.text || "");
        if (lang === "mermaid") {
          const idx = mermaidBlocks.length;
          mermaidBlocks.push(raw);
          return `<div class="md-mermaid-slot" data-mermaid-idx="${idx}">Rendering diagram…</div>`;
        }
        const cls = lang ? ` class="language-${escapeHtml(lang)}"` : "";
        return `<pre><code${cls}>${escapeHtml(raw)}</code></pre>`;
      },
      checkbox(token) {
        const idx = checkboxIdx;
        checkboxIdx += 1;
        const checked = token.checked ? " checked" : "";
        return `<input type="checkbox" class="md-task-checkbox" data-checkbox-idx="${idx}"${checked} />`;
      },
      link(token) {
        const href = String(token.href || "");
        const titleAttr = token.title ? ` title="${escapeHtml(token.title)}"` : "";
        const body = this.parser.parseInline(token.tokens || []);
        return `<a href="${escapeHtml(href)}"${titleAttr} target="_blank" rel="noopener noreferrer">${body}</a>`;
      },
    },
  });

  const rawHtml = instance.parse(String(markdown || ""));
  const html = DOMPurify.sanitize(rawHtml, {
    ALLOWED_TAGS: [
      "h1", "h2", "h3", "h4", "h5", "h6",
      "p", "br", "hr", "strong", "b", "em", "i", "del", "s", "code", "pre",
      "blockquote", "ul", "ol", "li", "input",
      "table", "thead", "tbody", "tr", "th", "td",
      "a", "span", "div", "details", "summary", "sup", "sub",
    ],
    ALLOWED_ATTR: [
      "class", "href", "title", "target", "rel",
      "type", "checked", "colspan", "rowspan", "align",
      "data-mermaid-idx", "data-checkbox-idx",
    ],
  });

  return { html, mermaidBlocks };
}

function stopCanvasShortcut(e) {
  e.stopPropagation();
}

// Render every ```mermaid slot inside a container. Shared by the card preview
// and the dialog: both show the same compiled HTML, so both need the same pass
// over the placeholders.
function useMermaidRender({ containerRef, blocks, html, theme, elementId, active }) {
  useEffect(() => {
    if (!active || blocks.length === 0 || !containerRef.current) return;
    let cancelled = false;

    async function renderDiagrams() {
      const mermaid = await loadMermaid();
      if (cancelled || !containerRef.current) return;
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        theme: theme === "dark" ? "dark" : "default",
        // Load-bearing: with HTML labels every node's text lives in a
        // <span> inside <foreignObject>, and the SVG sanitizer below
        // (SVG + HTML DOMPurify profiles) drops those spans, leaving the
        // boxes empty. SVG <text> labels survive the same sanitizer.
        htmlLabels: false,
      });

      const slots = containerRef.current.querySelectorAll("[data-mermaid-idx]");
      for (const slot of slots) {
        if (cancelled) return;
        const idx = Number(slot.getAttribute("data-mermaid-idx"));
        const code = blocks[idx];
        if (typeof code !== "string") continue;

        mermaidRenderSeq += 1;
        const safeElem = String(elementId || "card").replace(/[^a-zA-Z0-9_-]/g, "");
        const svgId = `zrb_mmd_${safeElem}_${idx}_${mermaidRenderSeq}`;
        try {
          const { svg } = await mermaid.render(svgId, code);
          if (cancelled) return;
          const safeSvg = DOMPurify.sanitize(svg, {
            USE_PROFILES: { svg: true, svgFilters: true, html: true },
            ADD_TAGS: ["style", "foreignObject"],
            FORBID_TAGS: ["script", "iframe", "object", "embed"],
          });
          slot.classList.remove("is-error");
          slot.classList.add("is-rendered");
          slot.innerHTML = safeSvg;
        } catch (err) {
          if (cancelled) return;
          slot.classList.remove("is-rendered");
          slot.classList.add("is-error");
          slot.textContent = `Mermaid syntax error: ${err?.message || String(err)}`;
        }
      }
    }

    renderDiagrams();
    return () => {
      cancelled = true;
    };
  }, [active, blocks, html, theme, elementId, containerRef]);
}

const DIALOG_READ = "read";
const DIALOG_EDIT = "edit";

export default function MarkdownCard({
  element,
  theme = "light",
  startEditing = false,
  onClearStartEditing,
  onUpdate,
  onMeasure,
}) {
  const custom = element.customData || {};
  const title = typeof custom.title === "string" ? custom.title : "";
  const markdown = typeof custom.markdown === "string" ? custom.markdown : "";

  // null = closed. Read and Edit are one dialog, so the card itself never grows
  // an editor: the dialog is the room the text gets.
  const [mode, setMode] = useState(null);
  const [draftTitle, setDraftTitle] = useState(title);
  const [draftMarkdown, setDraftMarkdown] = useState(markdown);
  const [isDirty, setIsDirty] = useState(false);
  // Zoomed far out, the body would be a grey wash a few pixels tall. The zoom
  // arrives through zoomStore rather than a prop: Excalidraw decides when an
  // embeddable re-renders, and this card re-rendering itself is the one thing it
  // cannot postpone.
  const cardZoom = useCardZoom(element.width, element.height);
  const collapsed = cardZoom.collapsed;
  const prevSavedRef = useRef({ title, markdown });
  const bodyRef = useRef(null);
  const cardRef = useRef(null);
  const headerRef = useRef(null);
  const proseRef = useRef(null);
  const dialogBodyRef = useRef(null);
  const textareaRef = useRef(null);

  const openDialog = useCallback(
    (nextMode) => {
      setDraftTitle(title);
      setDraftMarkdown(markdown);
      setIsDirty(false);
      setMode(nextMode);
    },
    [title, markdown],
  );

  const closeDialog = useCallback(() => {
    setMode(null);
    setIsDirty(false);
    setDraftTitle(title);
    setDraftMarkdown(markdown);
  }, [title, markdown]);
  const isEditing = mode === DIALOG_EDIT;

  // A card created from the canvas menu opens straight into the editor.
  useEffect(() => {
    if (startEditing) {
      openDialog(DIALOG_EDIT);
      onClearStartEditing?.(element.id);
    }
  }, [startEditing, element.id, openDialog, onClearStartEditing]);

  // Keep the draft synced with external updates (e.g. an agent BoardPatch)
  // unless the user has unsaved edits in the dialog.
  useEffect(() => {
    const prev = prevSavedRef.current;
    if (prev.title === title && prev.markdown === markdown) return;
    prevSavedRef.current = { title, markdown };
    if (!isDirty) {
      setDraftTitle(title);
      setDraftMarkdown(markdown);
    }
  }, [title, markdown, isDirty]);

  useEffect(() => {
    if (!isEditing) return;
    textareaRef.current?.focus();
  }, [isEditing]);

  // Escape closes the dialog. Capture phase and stopPropagation so the
  // Excalidraw canvas does not also act on the key.
  useEffect(() => {
    if (mode === null) return undefined;
    function onKeyDown(e) {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeDialog();
      }
    }
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [mode, closeDialog]);

  const saved = useMemo(() => compileMarkdown(markdown), [markdown]);

  // Tell the canvas how tall this card's content really is, so the agent (which
  // only reads text) can see whether the box hides any of it. Measured from the
  // uncropped prose, not the scroll box, so a roomy card reports what it needs
  // rather than what it has. A collapsed card draws a title only: nothing to
  // measure, and nothing worth recording.
  const recordedHeight = custom.contentHeight;
  const recordedHeightRef = useRef(recordedHeight);
  recordedHeightRef.current = recordedHeight;
  useEffect(() => {
    if (collapsed) return undefined;
    const card = cardRef.current;
    const header = headerRef.current;
    const body = bodyRef.current;
    const prose = proseRef.current;
    if (!card || !header || !body || !prose || typeof onMeasure !== "function") {
      return undefined;
    }
    let timer = null;
    function measure() {
      const style = window.getComputedStyle(body);
      const next = measureContentHeight({
        headerHeight: header.offsetHeight,
        bodyPaddingY:
          (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0),
        proseHeight: prose.offsetHeight,
        renderedWidth: card.offsetWidth,
        sceneWidth: element.width,
      });
      if (next !== null && shouldRecordContentHeight(recordedHeightRef.current, next)) {
        onMeasure(element.id, next);
      }
    }
    // Wait for layout to settle: a resize drag, a mermaid diagram or a late web
    // font each change the height many times in a row.
    function schedule() {
      if (timer) clearTimeout(timer);
      timer = setTimeout(measure, 350);
    }
    schedule();
    const observer =
      typeof ResizeObserver === "function" ? new ResizeObserver(schedule) : null;
    observer?.observe(prose);
    observer?.observe(card);
    return () => {
      if (timer) clearTimeout(timer);
      observer?.disconnect();
    };
  }, [collapsed, onMeasure, element.id, element.width, saved.html]);

  // Preview renders the current draft so switching from Edit shows what Done
  // will save; read mode with no edits reuses the saved compilation.
  const dialogPreview = useMemo(() => {
    if (mode !== DIALOG_READ || draftMarkdown === markdown) return saved;
    return compileMarkdown(draftMarkdown);
  }, [mode, draftMarkdown, markdown, saved]);

  useMermaidRender({
    containerRef: bodyRef,
    blocks: saved.mermaidBlocks,
    html: saved.html,
    theme,
    elementId: element.id,
    active: mode === null && !collapsed,
  });
  useMermaidRender({
    containerRef: dialogBodyRef,
    blocks: dialogPreview.mermaidBlocks,
    html: dialogPreview.html,
    theme,
    elementId: `${element.id}-dialog`,
    active: mode === DIALOG_READ,
  });

  function commitDraft() {
    const cleanTitle = draftTitle.trim();
    setDraftTitle(cleanTitle);
    setIsDirty(false);
    if (cleanTitle !== title || draftMarkdown !== markdown) {
      onUpdate?.(element.id, { title: cleanTitle, markdown: draftMarkdown });
    }
    setMode(DIALOG_READ);
  }

  function handleBodyClick(e) {
    const target = e.target;
    if (
      target instanceof HTMLInputElement &&
      target.type === "checkbox" &&
      target.hasAttribute("data-checkbox-idx")
    ) {
      e.stopPropagation();
      const idx = Number(target.getAttribute("data-checkbox-idx"));
      const nextMd = toggleMarkdownCheckbox(markdown, idx);
      if (nextMd !== markdown) {
        onUpdate?.(element.id, { title, markdown: nextMd });
      }
    }
  }

  function handleDialogBodyClick(e) {
    const target = e.target;
    if (
      target instanceof HTMLInputElement &&
      target.type === "checkbox" &&
      target.hasAttribute("data-checkbox-idx")
    ) {
      e.stopPropagation();
      const idx = Number(target.getAttribute("data-checkbox-idx"));
      const nextMd = toggleMarkdownCheckbox(draftMarkdown, idx);
      if (nextMd !== draftMarkdown) {
        setDraftMarkdown(nextMd);
        if (!isDirty) {
          onUpdate?.(element.id, { title, markdown: nextMd });
        }
      }
    }
  }

  function handleTextareaKeyDown(e) {
    e.stopPropagation();
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      commitDraft();
      return;
    }
    if (e.key === "Tab") {
      e.preventDefault();
      const el = e.currentTarget;
      const start = el.selectionStart;
      const end = el.selectionEnd;
      const next = `${draftMarkdown.slice(0, start)}  ${draftMarkdown.slice(end)}`;
      setDraftMarkdown(next);
      setIsDirty(true);
      requestAnimationFrame(() => {
        el.selectionStart = start + 2;
        el.selectionEnd = start + 2;
      });
    }
  }

  function handleWheel(e) {
    // Let Ctrl/Cmd+wheel bubble so pinch-to-zoom still zooms the Excalidraw canvas.
    if (!e.ctrlKey && !e.metaKey) {
      e.stopPropagation();
    }
  }

  const isDark = theme === "dark";
  const dialogTitle = draftTitle.trim() || "Markdown";
  const hasDraftChanges =
    isDirty && (draftTitle.trim() !== title || draftMarkdown !== markdown);
  const cardBg =
    !isDark && element.backgroundColor && element.backgroundColor !== "transparent"
      ? element.backgroundColor
      : undefined;

  // The reader is a portal at the end of this component, so the collapsed card
  // must not short-circuit it: a double-click at 20% zoom still has to open.
  if (collapsed && mode === null) {
    return (
      <div
        className={`md-card md-card--collapsed ${isDark ? "is-dark" : ""}`}
        style={{
          ...(cardBg ? { backgroundColor: cardBg } : null),
          fontSize: `${cardZoom.titleFontSize}px`,
        }}
        onWheel={handleWheel}
        onDoubleClick={(e) => {
          e.stopPropagation();
          openDialog(DIALOG_READ);
        }}
      >
        {cardZoom.titleFontSize > 0 && (
          <div
            className="md-card-collapsed-title"
            style={{ WebkitLineClamp: cardZoom.titleLines }}
          >
            {title || "Markdown"}
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      ref={cardRef}
      className={`md-card ${isDark ? "is-dark" : ""}`}
      style={cardBg ? { backgroundColor: cardBg } : undefined}
      onWheel={handleWheel}
    >
      <div ref={headerRef} className="md-card-header">
        <div className="md-card-title-wrap">
          <span className="md-card-badge">MD</span>
          <span className="md-card-title">{title || "Markdown"}</span>
        </div>
        <div className="md-card-actions">
          <button
            type="button"
            className="md-card-btn"
            title="Read this card in a dialog"
            onClick={(e) => {
              e.stopPropagation();
              openDialog(DIALOG_READ);
            }}
          >
            Read
          </button>
          <button
            type="button"
            className="md-card-btn"
            title="Edit this card in a dialog"
            onClick={(e) => {
              e.stopPropagation();
              openDialog(DIALOG_EDIT);
            }}
          >
            Edit
          </button>
        </div>
      </div>

      <div
        ref={bodyRef}
        className="md-card-body"
        onClick={handleBodyClick}
        onDoubleClick={(e) => {
          e.stopPropagation();
          openDialog(DIALOG_READ);
        }}
      >
        {markdown.trim() ? (
          <div
            ref={proseRef}
            className="md-card-prose"
            dangerouslySetInnerHTML={{ __html: saved.html }}
          />
        ) : (
          <div ref={proseRef} className="md-card-empty">Empty card — click Edit to add Markdown, tables, or Mermaid.</div>
        )}
      </div>

      {mode !== null &&
        createPortal(
          <div
            className="md-reader-overlay"
            role="presentation"
            onClick={closeDialog}
          >
            <div
              className={`md-reader ${isDark ? "is-dark" : ""}`}
              role="dialog"
              aria-modal="true"
              aria-label={dialogTitle}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="md-reader-header">
                <span className="md-card-badge">MD</span>
                {isEditing ? (
                  <input
                    type="text"
                    className="md-reader-title-input"
                    value={draftTitle}
                    onChange={(e) => {
                      setDraftTitle(e.target.value);
                      setIsDirty(true);
                    }}
                    onKeyDown={(e) => {
                      e.stopPropagation();
                      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                        e.preventDefault();
                        commitDraft();
                      }
                    }}
                    onKeyUp={stopCanvasShortcut}
                    onCopy={stopCanvasShortcut}
                    onCut={stopCanvasShortcut}
                    onPaste={stopCanvasShortcut}
                    aria-label="Card title"
                    placeholder="Card title"
                  />
                ) : (
                  <h2 className="md-reader-title">{dialogTitle}</h2>
                )}
                <div className="md-reader-toggle" role="tablist" aria-label="Card view">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={!isEditing}
                    className={`md-reader-tab ${!isEditing ? "is-active" : ""}`}
                    onClick={() => setMode(DIALOG_READ)}
                  >
                    Preview
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={isEditing}
                    className={`md-reader-tab ${isEditing ? "is-active" : ""}`}
                    onClick={() => setMode(DIALOG_EDIT)}
                  >
                    Edit
                  </button>
                </div>
                {(isEditing || hasDraftChanges) && (
                  <button
                    type="button"
                    className="md-card-btn is-primary"
                    onClick={commitDraft}
                    title="Save (Cmd/Ctrl+Enter)"
                  >
                    Done
                  </button>
                )}
                <button
                  type="button"
                  className="md-card-btn"
                  onClick={closeDialog}
                  title="Close (Esc)"
                >
                  Close
                </button>
              </div>

              {isEditing ? (
                <div className="md-reader-edit">
                  <textarea
                    ref={textareaRef}
                    className="md-reader-textarea"
                    value={draftMarkdown}
                    onChange={(e) => {
                      setDraftMarkdown(e.target.value);
                      setIsDirty(true);
                    }}
                    onKeyDown={handleTextareaKeyDown}
                    onKeyUp={stopCanvasShortcut}
                    onCopy={stopCanvasShortcut}
                    onCut={stopCanvasShortcut}
                    onPaste={stopCanvasShortcut}
                    placeholder={"Write Markdown, GFM tables, checklists (- [ ] task), or ```mermaid blocks…"}
                  />
                  <div className="md-card-editor-hint">
                    Preview shows this draft unsaved · ⌘/Ctrl+Enter saves · Esc closes without saving
                  </div>
                </div>
              ) : (
                <div
                  className="md-reader-body"
                  ref={dialogBodyRef}
                  onClick={handleDialogBodyClick}
                >
                  {draftMarkdown.trim() ? (
                    <div
                      className="md-card-prose"
                      dangerouslySetInnerHTML={{ __html: dialogPreview.html }}
                    />
                  ) : (
                    <div className="md-card-empty">
                      Empty card — switch to Edit to add Markdown, tables, or Mermaid.
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
