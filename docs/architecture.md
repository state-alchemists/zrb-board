# The spatial board, and why it is built this way

Two collaborators think on one infinite canvas. One thinks visually — zooming out for the
whole architecture, zooming in on one module, pasting a screenshot, circling a problem,
dragging boxes around. The other is a language model that pays for every token, reasons
best over crisp graph structure, and should only spend vision tokens when a drawing or
pasted image actually matters.

```mermaid
flowchart TD
  G[Go in Excalidraw] -->|PUT debounced + reconcile| S[(boards/*.excalidraw)]
  G -->|Cmd+V image| A[(assets/<sha>.png)]
  G -->|Ask Tara + optional PNG crop| I[(.board/inbox.md)]
  I -->|zrb settle-debounced trigger| T[Tara]
  T -->|BoardMap / BoardZoom| D[tiered spatial digest]
  S --> D
  T -->|BoardPatch semantic ops| P[scene patch + layout]
  P --> S
  S -->|SSE live update| G
```

## 1. Standard `.excalidraw` scenes + externalized assets

Every board is a real `.excalidraw` JSON file under `~/.zrb/board/boards/`. Pasted images
are intercepted and saved by content hash under `~/.zrb/board/assets/<sha256>.<ext>` so
scene files stay small, fast to diff, and free of multi-megabyte base64 blobs.

## 2. Token-efficient tiered digests (`BoardMap` vs `BoardZoom`)

Raw Excalidraw JSON is ~25,000 tokens for a 50-element diagram (styling props, nonces,
seed values, stroke point arrays). `zrb-board` never feeds raw JSON to the model:

- **`BoardMap`** returns a zoomed-out overview (~50–80× smaller): frames, one-line
  BlurryShape summaries (`[id] kind "short label" (x,y w×h)`), bound/inferred connections,
  spatially clustered freehand strokes (`[sketch_1] 4 stroke(s) near [img1]`), and recent
  change deltas (`since_rev`).
- **`BoardZoom`** expands a single frame, element (+ 1-hop neighbors), or `x,y,w,h` region
  with untruncated text, exact bounds, and local file paths for any images or snapshots.
- **Selective vision:** when you nudge Tara on a pasted image or sketch, the browser uses
  Excalidraw's `exportToBlob` to upload a composited PNG (image + red-pen markups overlaid)
  to `.board/snapshots/`, and passes that exact path in the nudge prompt.

## 3. Incremental semantic patches + relative layout

Instead of asking an LLM to emit 40-field Excalidraw JSON or compute pixel coordinates:

- `BoardPatch` accepts concise operations: `add_frame`, `add_node`, `add_note`, `connect`,
  `update`, `delete`, and `layout`.
- Nodes auto-size to fit their wrapped text and create proper Excalidraw bound text
  (`containerId` + `boundElements`) so text moves when dragged.
- Arrows bind cleanly edge-to-edge (`startBinding` / `endBinding`) and recalculate when
  connected nodes move or lay out.
- Relative placement (`right_of:<id>`, `below:<id>`, `inside:<frame_id>`, `auto`) and a
  layered topological auto-layout (`layout`) prevent overlapping piles of boxes.

## 4. Per-element reconciliation + live sync

Both the browser and server reconcile concurrent edits per element using Excalidraw's
`(version, versionNonce)` rule. When Tara calls `BoardPatch`, the server pushes an SSE
update over `/api/boards/{name}/stream` so her boxes, arrows, and sticky replies appear
live on the open canvas without resetting your camera or clobbering what you just moved.

## 5. Settle-debounced nudge trigger

`src/board/nudge.py` preserves the same six guarantees as before: off unless
`ZRB_BOARD_NUDGE=1`, waits `ZRB_BOARD_NUDGE_SETTLE` seconds (30s) after the newest mark,
claims one mark at a time under an advisory file lock (`daemon.only_one`), leases claims
for 10 minutes so crashes retry instead of dropping marks, identifies marks by content hash,
and reads `.board/inbox.md` directly from disk.
