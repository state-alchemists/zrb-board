/**
 * The canvas zoom, shared with the cards drawn on it.
 *
 * Excalidraw decides when an embeddable re-renders, and `renderEmbeddable`'s
 * props are not guaranteed to reach a card when the camera moves. So the zoom
 * does not travel through props: the canvas writes it here and each card
 * subscribes, which re-renders that card and nothing else.
 *
 * The stored value is a bucket, not the raw zoom — see `collapseBucket`.
 */
import { useSyncExternalStore } from "react";
import { COLLAPSE_BELOW, collapseBucket, collapsedTitleFit } from "./helpers.js";

let bucket = null;
// The last camera zoom exactly as Excalidraw reported it, kept so a threshold
// that arrives after the camera has stopped still re-buckets what is on screen.
let rawZoom = 1;
let collapseBelow = COLLAPSE_BELOW;
const listeners = new Set();

function publish(next) {
  if (next === bucket) return;
  bucket = next;
  for (const listener of listeners) listener();
}

/**
 * Record the camera's zoom. A zoom that lands in the bucket already stored
 * wakes nobody.
 */
export function setZoom(zoom) {
  rawZoom = Number(zoom);
  publish(collapseBucket(rawZoom, collapseBelow));
}

/**
 * Take the collapse threshold from `/api/config` — the board reads
 * `<prefix>_BOARD_COLLAPSE_BELOW` there, 0.6 by default.
 *
 * The camera may not move again for minutes, so the bucket on screen is
 * recomputed here instead of staying stale until the next scroll.
 */
export function setCollapseBelow(below) {
  const wanted = Number(below);
  if (!Number.isFinite(wanted) || wanted <= 0) return;
  collapseBelow = wanted;
  publish(collapseBucket(rawZoom, collapseBelow));
}

export function subscribeZoom(listener) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getZoomBucket() {
  return bucket;
}

/**
 * What a card should draw at the current zoom.
 *
 * Both kinds of card collapse the same way — a markdown card and a board tile
 * are the same thing to a reader three zoom steps out: a name.
 */
export function useCardZoom(cardWidth, cardHeight) {
  const zoom = useSyncExternalStore(subscribeZoom, getZoomBucket);
  if (zoom === null) return { collapsed: false, titleFontSize: 0, titleLines: 0 };
  // The card is drawn inside the canvas transform, so a font size in card units
  // shrinks with the zoom. Dividing the wanted on-screen size by the zoom keeps
  // the title legible however far out the camera is.
  const { px, lines } = collapsedTitleFit(cardWidth, zoom, cardHeight);
  // px is 0 when the card is too short for readable text: the card draws no title.
  return {
    collapsed: true,
    titleFontSize: px > 0 ? Math.max(1, Math.round(px / zoom)) : 0,
    titleLines: lines,
  };
}
