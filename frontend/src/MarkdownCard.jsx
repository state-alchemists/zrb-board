import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import DOMPurify from "dompurify";
import { Marked } from "marked";
import { toggleMarkdownCheckbox } from "./helpers.js";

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
// and the reader dialog: both show the same compiled HTML, so both need the
// same pass over the placeholders.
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

export default function MarkdownCard({
  element,
  theme = "light",
  startEditing = false,
  onClearStartEditing,
  onUpdate,
}) {
  const custom = element.customData || {};
  const title = typeof custom.title === "string" ? custom.title : "";
  const markdown = typeof custom.markdown === "string" ? custom.markdown : "";

  const [editing, setEditing] = useState(Boolean(startEditing));
  const [draftTitle, setDraftTitle] = useState(title);
  const [draftMarkdown, setDraftMarkdown] = useState(markdown);
  const [reading, setReading] = useState(false);
  const bodyRef = useRef(null);
  const readerBodyRef = useRef(null);
  const textareaRef = useRef(null);

  const closeReader = useCallback(() => setReading(false), []);

  // Escape closes the reader. Capture phase and stopPropagation so the
  // Excalidraw canvas does not also act on the key.
  useEffect(() => {
    if (!reading) return undefined;
    function onKeyDown(e) {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setReading(false);
      }
    }
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [reading]);

  // Open in edit mode when newly created via toolbar button.
  useEffect(() => {
    if (startEditing) {
      setDraftTitle(title);
      setDraftMarkdown(markdown);
      setEditing(true);
      onClearStartEditing?.(element.id);
    }
  }, [startEditing, element.id, title, markdown, onClearStartEditing]);

  // Keep draft synced with external updates (e.g. agent BoardPatch) when not actively editing.
  useEffect(() => {
    if (!editing) {
      setDraftTitle(title);
      setDraftMarkdown(markdown);
    }
  }, [title, markdown, editing]);

  useEffect(() => {
    if (editing && textareaRef.current) {
      textareaRef.current.focus();
    }
  }, [editing]);

  const { html, mermaidBlocks } = useMemo(
    () => compileMarkdown(markdown),
    [markdown],
  );

  useMermaidRender({
    containerRef: bodyRef,
    blocks: mermaidBlocks,
    html,
    theme,
    elementId: element.id,
    active: !editing,
  });
  useMermaidRender({
    containerRef: readerBodyRef,
    blocks: mermaidBlocks,
    html,
    theme,
    elementId: `${element.id}-reader`,
    active: reading,
  });

  function commitEdit() {
    const cleanTitle = draftTitle.trim();
    if (cleanTitle !== title || draftMarkdown !== markdown) {
      onUpdate?.(element.id, { title: cleanTitle, markdown: draftMarkdown });
    }
    setEditing(false);
  }

  function cancelEdit() {
    setDraftTitle(title);
    setDraftMarkdown(markdown);
    setEditing(false);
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

  function handleTextareaKeyDown(e) {
    e.stopPropagation();
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      commitEdit();
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      cancelEdit();
      return;
    }
    if (e.key === "Tab") {
      e.preventDefault();
      const el = e.currentTarget;
      const start = el.selectionStart;
      const end = el.selectionEnd;
      const next = `${draftMarkdown.slice(0, start)}  ${draftMarkdown.slice(end)}`;
      setDraftMarkdown(next);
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
  const cardBg =
    !isDark && element.backgroundColor && element.backgroundColor !== "transparent"
      ? element.backgroundColor
      : undefined;

  return (
    <div
      className={`md-card ${isDark ? "is-dark" : ""}`}
      style={cardBg ? { backgroundColor: cardBg } : undefined}
      onWheel={handleWheel}
    >
      <div className="md-card-header">
        <div className="md-card-title-wrap">
          <span className="md-card-badge">MD</span>
          {editing ? (
            <input
              type="text"
              className="md-card-title-input"
              value={draftTitle}
              onChange={(e) => setDraftTitle(e.target.value)}
              onKeyDown={(e) => {
                e.stopPropagation();
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                  e.preventDefault();
                  commitEdit();
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  cancelEdit();
                }
              }}
              onKeyUp={stopCanvasShortcut}
              onCopy={stopCanvasShortcut}
              onCut={stopCanvasShortcut}
              onPaste={stopCanvasShortcut}
              placeholder="Card title"
            />
          ) : (
            <span className="md-card-title">{title || "Markdown"}</span>
          )}
        </div>
        <div className="md-card-actions">
          {editing ? (
            <>
              <button
                type="button"
                className="md-card-btn"
                onClick={(e) => {
                  e.stopPropagation();
                  cancelEdit();
                }}
              >
                Cancel
              </button>
              <button
                type="button"
                className="md-card-btn is-primary"
                onClick={(e) => {
                  e.stopPropagation();
                  commitEdit();
                }}
                title="Save (Cmd/Ctrl+Enter)"
              >
                Done
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                className="md-card-btn"
                title="Read this card full width"
                onClick={(e) => {
                  e.stopPropagation();
                  setReading(true);
                }}
              >
                Read
              </button>
              <button
                type="button"
                className="md-card-btn"
                onClick={(e) => {
                  e.stopPropagation();
                  setDraftTitle(title);
                  setDraftMarkdown(markdown);
                  setEditing(true);
                }}
              >
                Edit
              </button>
            </>
          )}
        </div>
      </div>

      {editing ? (
        <div className="md-card-editor">
          <textarea
            ref={textareaRef}
            className="md-card-textarea"
            value={draftMarkdown}
            onChange={(e) => setDraftMarkdown(e.target.value)}
            onKeyDown={handleTextareaKeyDown}
            onKeyUp={stopCanvasShortcut}
            onCopy={stopCanvasShortcut}
            onCut={stopCanvasShortcut}
            onPaste={stopCanvasShortcut}
            placeholder={"Write Markdown, GFM tables, checklists (- [ ] task), or ```mermaid blocks…"}
          />
          <div className="md-card-editor-hint">
            Supports GFM tables, checklists, code &amp; <code>```mermaid</code> · ⌘/Ctrl+Enter to save
          </div>
        </div>
      ) : (
        <div
          ref={bodyRef}
          className="md-card-body"
          onClick={handleBodyClick}
          onDoubleClick={(e) => {
            e.stopPropagation();
            setDraftTitle(title);
            setDraftMarkdown(markdown);
            setEditing(true);
          }}
        >
          {markdown.trim() ? (
            <div
              className="md-card-prose"
              dangerouslySetInnerHTML={{ __html: html }}
            />
          ) : (
            <div className="md-card-empty">Empty card — click Edit to add Markdown, tables, or Mermaid.</div>
          )}
        </div>
      )}
      {reading &&
        createPortal(
          <div
            className="md-reader-overlay"
            role="presentation"
            onClick={closeReader}
          >
            <div
              className={`md-reader ${isDark ? "is-dark" : ""}`}
              role="dialog"
              aria-modal="true"
              aria-label={title || "Markdown"}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="md-reader-header">
                <span className="md-card-badge">MD</span>
                <h2 className="md-reader-title">{title || "Markdown"}</h2>
                <button
                  type="button"
                  className="md-card-btn"
                  onClick={closeReader}
                  title="Close (Esc)"
                >
                  Close
                </button>
              </div>
              <div
                className="md-reader-body"
                ref={readerBodyRef}
                onClick={handleBodyClick}
              >
                <div
                  className="md-card-prose"
                  dangerouslySetInnerHTML={{ __html: html }}
                />
              </div>
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
