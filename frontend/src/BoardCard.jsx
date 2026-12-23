import React from "react";
import { useCardZoom } from "./zoomStore.js";

function shortRev(rev) {
  return String(rev || "").slice(0, 8);
}

function plural(count, word) {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

/**
 * A tile naming another board: the reader clicks it to open that board.
 *
 * The card holds only a name; everything it shows about the target comes from the
 * board list the canvas already loaded, so a tile costs no request and a deleted
 * target reads as a dead tile rather than a blank one.
 */
export default function BoardCard({ element, boards, onOpen, theme, currentName }) {
  const custom = element.customData || {};
  const target = String(custom.board || "").trim();
  const title = String(custom.title || "").trim() || target || "Board";
  const summary = target
    ? (boards || []).find((board) => board.name === target)
    : null;
  const isSelf = Boolean(target) && target === currentName;
  const isDead = Boolean(target) && !summary && !isSelf;
  const isDark = theme === "dark";

  function openCard(event) {
    event.stopPropagation();
    if (!target || isSelf || !onOpen) return;
    if (event.metaKey || event.ctrlKey) {
      window.open(`/b/${encodeURIComponent(target)}`, "_blank", "noopener");
      return;
    }
    onOpen(target);
  }

  const frameCount = Array.isArray(summary?.frames) ? summary.frames.length : 0;
  const meta = summary
    ? [plural(frameCount, "frame"), plural(summary.elements ?? 0, "element")]
    : [];

  // Zoomed out, a tile shows what it is called and nothing else — the same
  // treatment a markdown card gets, for the same reason.
  const cardZoom = useCardZoom(element.width, element.height);
  if (cardZoom.collapsed) {
    return (
      <div
        className={`board-card board-card--collapsed ${isDark ? "is-dark" : ""} ${isDead ? "is-dead" : ""}`}
        style={{
          ...(element.backgroundColor && element.backgroundColor !== "transparent"
            ? { backgroundColor: element.backgroundColor }
            : null),
          fontSize: `${cardZoom.titleFontSize}px`,
        }}
        role={isDead || isSelf ? "note" : "link"}
        tabIndex={isDead || isSelf ? -1 : 0}
        title={
          isDead
            ? `Missing board: ${target}`
            : isSelf
              ? "This card points at the board it sits on"
              : `Open ${summary?.title || target}`
        }
        onClick={openCard}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            openCard(event);
          }
        }}
      >
        {cardZoom.titleFontSize > 0 && (
          <div
            className="board-card-collapsed-title"
            style={{ WebkitLineClamp: cardZoom.titleLines }}
          >
            {title}
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      className={`board-card ${isDark ? "is-dark" : ""} ${isDead ? "is-dead" : ""}`}
      style={
        element.backgroundColor && element.backgroundColor !== "transparent"
          ? { backgroundColor: element.backgroundColor }
          : undefined
      }
      role={isDead || isSelf ? "note" : "link"}
      tabIndex={isDead || isSelf ? -1 : 0}
      title={
        isDead
          ? `Missing board: ${target}`
          : isSelf
            ? "This card points at the board it sits on"
            : `Open ${summary?.title || target}`
      }
      onClick={openCard}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          openCard(event);
        }
      }}
    >
      <div className="board-card-header">
        <span className="board-card-badge">BOARD</span>
        <span className="board-card-title">{title}</span>
      </div>
      <div className="board-card-body">
        <div className="board-card-target">{target || "(no board named)"}</div>
        {summary && (
          <div className="board-card-meta">
            <span>{meta.join(" · ")}</span>
            {summary.rev ? <span>rev {shortRev(summary.rev)}</span> : null}
          </div>
        )}
        {isSelf && <div className="board-card-note">this board</div>}
        {isDead && <div className="board-card-note">missing board</div>}
      </div>
      <div className="board-card-actions">
        <span className="board-card-open">
          {isDead || isSelf ? "—" : "Open →"}
        </span>
      </div>
    </div>
  );
}
