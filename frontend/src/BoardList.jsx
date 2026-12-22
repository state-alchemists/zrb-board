import React, { useEffect, useState } from "react";
import { matchesBoardQuery, slugifyBoardName, tilePalette } from "./helpers.js";

function formatTime(iso) {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

export default function BoardList({ onOpen }) {
  const [boards, setBoards] = useState([]);
  const [inboxCount, setInboxCount] = useState(0);
  const [agentName, setAgentName] = useState("agent");
  const [title, setTitle] = useState("");
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState("title");
  const [contentMatches, setContentMatches] = useState(null);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState("");

  // Names and titles are filtered in the browser; card text lives on the server,
  // so "Everything" asks for it, debounced while the query is still being typed.
  // A result set belongs to the query that asked for it, so a pending query shows
  // the title matches only rather than the previous query's boards.
  useEffect(() => {
    const needle = query.trim();
    setContentMatches(null);
    if (scope !== "content" || needle.length < 2) {
      setSearching(false);
      return undefined;
    }
    let cancelled = false;
    setSearching(true);
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(`/api/search?q=${encodeURIComponent(needle)}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (cancelled) return;
        setContentMatches({
          query: needle,
          names: new Set((data.matches || []).map((m) => m.name)),
        });
        setSearchError("");
      } catch (err) {
        if (!cancelled) setSearchError(`Search failed: ${err.message}`);
      } finally {
        if (!cancelled) setSearching(false);
      }
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [query, scope]);

  async function refresh() {
    try {
      const [boardsRes, inboxRes, cfgRes] = await Promise.all([
        fetch("/api/boards"),
        fetch("/api/inbox"),
        fetch("/api/config"),
      ]);
      if (!boardsRes.ok) throw new Error(`HTTP ${boardsRes.status}`);
      const data = await boardsRes.json();
      setBoards(data.boards || []);
      if (inboxRes.ok) {
        const text = await inboxRes.text();
        setInboxCount(text.split("\n").filter((l) => l.trim()).length);
      }
      if (cfgRes.ok) {
        const cfg = await cfgRes.json();
        if (cfg.agentName) setAgentName(cfg.agentName);
      }
      setError("");
    } catch (err) {
      setError(`Could not load boards: ${err.message}`);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function handleCreate(e) {
    e.preventDefault();
    const trimmed = title.trim();
    const slug = slugifyBoardName(trimmed) || `board-${Date.now().toString(36)}`;
    setCreating(true);
    setError("");
    try {
      const res = await fetch("/api/boards", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: slug, title: trimmed || slug }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      setTitle("");
      onOpen(slug);
    } catch (err) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  }

  async function handleDelete(e, name) {
    e.stopPropagation();
    if (!window.confirm(`Delete board "${name}"? This cannot be undone.`)) return;
    try {
      const res = await fetch(`/api/boards/${encodeURIComponent(name)}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await refresh();
    } catch (err) {
      setError(`Could not delete ${name}: ${err.message}`);
    }
  }

  const agentDisplay = agentName === "agent" ? "your agent" : agentName;
  const needle = query.trim();
  // A result set answers one query; anything older is stale and is ignored.
  const serverNames =
    contentMatches && contentMatches.query === needle ? contentMatches.names : null;
  const visible = boards.filter(
    (b) => matchesBoardQuery(b, needle) || (serverNames ? serverNames.has(b.name) : false),
  );
  const filtering = needle.length > 0;

  return (
    <div className="list-shell">
      <header className="list-header">
        <div>
          <h1 className="list-title">zrb-board</h1>
          <p className="list-subtitle">
            Infinite spatial canvas for you &amp; {agentDisplay} — zoom, diagram, paste images, sketch, and nudge.
          </p>
        </div>
        {inboxCount > 0 && (
          <div className="inbox-pill" title="Pending nudges in .board/inbox.md">
            {inboxCount} nudge{inboxCount === 1 ? "" : "s"} waiting
          </div>
        )}
      </header>

      <form className="create-form" onSubmit={handleCreate}>
        <input
          type="text"
          className="create-input"
          placeholder="New board title (e.g. Auth Architecture, UI Feedback)…"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          disabled={creating}
        />
        <button type="submit" className="btn-primary" disabled={creating}>
          {creating ? "Creating…" : "+ New board"}
        </button>
      </form>

      <div className="list-toolbar">
        <input
          type="search"
          className="search-input"
          placeholder="Search boards by title, name or frame…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Search boards"
        />
        <div className="list-toolbar-scope" role="group" aria-label="What to search">
          <button
            type="button"
            className={`scope-btn ${scope === "title" ? "is-active" : ""}`}
            aria-pressed={scope === "title"}
            onClick={() => setScope("title")}
            title="Search board titles, names and frame titles"
          >
            Title
          </button>
          <button
            type="button"
            className={`scope-btn ${scope === "content" ? "is-active" : ""}`}
            aria-pressed={scope === "content"}
            onClick={() => setScope("content")}
            title="Also search card text and labels, on the server"
          >
            Everything
          </button>
        </div>
      </div>

      {error && <div className="error-banner">{error}</div>}
      {searchError && <div className="error-banner">{searchError}</div>}

      {loading ? (
        <div className="empty-state">Loading boards…</div>
      ) : boards.length === 0 ? (
        <div className="empty-state">
          <p>No boards yet.</p>
          <p className="muted">Create one above or let {agentDisplay} create one with <code>BoardCreate</code>.</p>
        </div>
      ) : (
        <>
          {filtering && (
            <div className="result-count">
              {visible.length} of {boards.length} board{boards.length === 1 ? "" : "s"}
              {scope === "content" && searching ? " · searching card text…" : ""}
            </div>
          )}
          {visible.length === 0 ? (
            <div className="empty-state">
              <p>No board matches “{needle}”.</p>
              <p className="muted">
                {scope === "title"
                  ? "Titles only. Switch to Everything to search card text too."
                  : "No board's title, frames, cards or labels mention it."}
              </p>
            </div>
          ) : (
            <div className="board-grid">
              {visible.map((b) => {
                const palette = tilePalette(b.background);
                return (
                  <div
                    key={b.name}
                    className={`board-tile ${palette.dark ? "is-dark" : ""}`}
                    style={{ backgroundColor: palette.background }}
                    role="button"
                    tabIndex={0}
                    onClick={() => onOpen(b.name)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") onOpen(b.name);
                    }}
                  >
                    <div className="board-tile-top">
                      <div className="board-tile-title">{b.title}</div>
                      <button
                        type="button"
                        className="btn-icon-danger"
                        title={`Delete ${b.name}`}
                        onClick={(e) => handleDelete(e, b.name)}
                      >
                        ×
                      </button>
                    </div>
                    <div className="board-tile-slug">{b.name}</div>
                    <div className="board-tile-meta">
                      <span>{b.elements} element{b.elements === 1 ? "" : "s"}</span>
                      {b.images > 0 && <span>· {b.images} image{b.images === 1 ? "" : "s"}</span>}
                      <span>· {formatTime(b.updated)}</span>
                    </div>
                    {b.frames && b.frames.length > 0 && (
                      <div className="frame-tags">
                        {b.frames.slice(0, 4).map((f) => (
                          <span key={f} className="frame-tag">
                            {f}
                          </span>
                        ))}
                        {b.frames.length > 4 && (
                          <span className="frame-tag">+{b.frames.length - 4}</span>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}
    </div>
  );
}

