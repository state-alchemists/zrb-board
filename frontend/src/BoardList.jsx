import React, { useEffect, useState } from "react";
import { slugifyBoardName } from "./helpers.js";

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

      {error && <div className="error-banner">{error}</div>}

      {loading ? (
        <div className="empty-state">Loading boards…</div>
      ) : boards.length === 0 ? (
        <div className="empty-state">
          <p>No boards yet.</p>
          <p className="muted">Create one above or let {agentDisplay} create one with <code>BoardCreate</code>.</p>
        </div>
      ) : (
        <div className="board-grid">
          {boards.map((b) => (
            <div
              key={b.name}
              className="board-card"
              role="button"
              tabIndex={0}
              onClick={() => onOpen(b.name)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") onOpen(b.name);
              }}
            >
              <div className="board-card-top">
                <div className="board-card-title">{b.title}</div>
                <button
                  type="button"
                  className="btn-icon-danger"
                  title={`Delete ${b.name}`}
                  onClick={(e) => handleDelete(e, b.name)}
                >
                  ×
                </button>
              </div>
              <div className="board-card-slug">{b.name}</div>
              <div className="board-card-meta">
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
          ))}
        </div>
      )}
    </div>
  );
}
