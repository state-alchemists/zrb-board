# The spatial board, and why it is built this way

Two collaborators think on one infinite canvas. One thinks visually — zooming out for the
whole architecture, zooming in on one module, pasting a screenshot, circling a problem,
writing a table or checklist, dragging boxes around. The other is a language model that pays
for every token, reasons best over crisp graph structure and clean Markdown, and should only
spend vision tokens when a drawing or pasted image actually matters.

```mermaid
flowchart TD
  U[User in Excalidraw] -->|PUT debounced + reconcile| S[(boards/*.excalidraw)]
  U -->|Cmd+V image| A[(assets/<sha>.ext)]
  U -->|Nudge + optional PNG crop| I[(.board/inbox.md)]
  I -->|zrb settle-debounced trigger| G[Agent]
  G -->|BoardMap / BoardZoom| D[tiered spatial digest]
  S --> D
  G -->|BoardPatch semantic ops| P[scene patch + layout]
  P --> S
  S -->|SSE live update| U
```

## 1. Standard `.excalidraw` scenes + externalized assets

Every board is a real `.excalidraw` JSON file under `~/.zrb/board/boards/`. Pasted raster
images (`png`, `jpeg`, `webp`, `gif` — SVGs are rejected to prevent stored XSS) are
intercepted and stored by MIME-qualified SHA-256 hash under `~/.zrb/board/assets/` so scene
files stay small, fast to diff, and free of multi-megabyte base64 blobs.

Unreferenced assets are garbage-collected immediately when images or boards are deleted
(while sparing fresh in-flight uploads and sweeping abandoned uploads after a 1-hour grace
window). Deleting a board also removes its event log, visual snapshots, and any pending
inbox marks targeting that board.

## 2. Rich Markdown cards inside Excalidraw

Shapes and arrows are great for architecture graphs, while tables, checklists, specs, code
snippets, and sequence/ER diagrams are much clearer in Markdown. `zrb-board` embeds rich
Markdown cards as standard Excalidraw `embeddable` elements (`customData.kind = "markdown"`):

- Rendered natively on the canvas via Excalidraw's `renderEmbeddable` + `validateEmbeddable`
  hooks, so cards pan, zoom, resize, nest inside frames, and bind to Excalidraw arrows.
- Parsed client-side with `marked` (GFM tables, task lists, code blocks) and strictly
  sanitized with `DOMPurify`; fenced ` ```mermaid ` blocks render live via lazy-loaded
  `mermaid` (`securityLevel: "strict"`) matching Excalidraw's light/dark theme.
- Checkboxes toggle `[ ]` ↔ `[x]` directly in the preview and auto-save.
- **Read** and **Edit** open the same dialog, portalled onto `document.body` outside the canvas
  transform. A card stays a tile; the text gets the width it needs. The dialog carries a
  Preview/Edit toggle, and Preview renders the draft, so a change can be read before it is
  saved.
- Cards are created from Excalidraw's own menu (☰ → *Insert Markdown card*), not a board
  toolbar button. Excalidraw has no plugin API for element types — its extension point is an
  embeddable plus `validateEmbeddable`, which is exactly what a card is.
- A frame drag moves the cards inside it and redraws nothing, so every save re-anchors the
  arrows left behind (`scene/anchors.py`). An arrow already sitting on its two elements is left
  untouched, which keeps a hand-laid elbow as it was drawn. An arrow that must follow keeps its
  route (`scene/reroute.py`): translated when both ends moved together, otherwise only the moved
  ends slide along their edge (and the next waypoint with them); a self loop is warped with its
  box. `update` moves arrows only when the element's bounds changed.
- Because raw Markdown source lives in `customData.markdown`, the agent reads tables,
  checklists, and Mermaid diagrams losslessly via `BoardZoom` with zero OCR.
- The agent cannot see whether a card's text overflows its box, and the server only estimates
  size from character counts. So the browser measures the rendered content height (title
  included, in scene units, never while a card is collapsed to its title) and records it as
  `customData.contentHeight` through the normal save, only when it moved by more than 2 units.
  `BoardMap`/`BoardZoom` print `[fits]` or `[overflows: content 940 > card 560]` from it
  (`BoardZoom` prints `[unmeasured]` before a browser has seen the card). An agent `update`
  that changes a card's markdown or width drops the value, so the open browser measures again.

## 3. Token-efficient tiered digests (`BoardMap` vs `BoardZoom`)

Raw Excalidraw JSON is ~25,000 tokens for a 50-element diagram (styling props, nonces,
seed values, stroke point arrays). `zrb-board` never feeds raw JSON to the model:

- **`BoardMap`** returns a zoomed-out overview (~50–80× smaller): frames, one-line
  BlurryShape summaries (`[id] kind "short label" (x,y w×h)`), compact Markdown card
  feature tags (`[table, mermaid, checklist 1/2, 9 line(s)]`), bound/inferred connections,
  spatially clustered freehand strokes (`[sketch_1] 4 stroke(s) near [img1]`), and recent
  change deltas (`since_rev`).
- **`BoardZoom`** expands a single frame, element (+ 1-hop neighbors), or `x,y,w,h` region
  with untruncated text, full fenced Markdown bodies, exact bounds, and local file paths
  for any images or snapshots.
- **Selective vision:** when you nudge the agent on a pasted image or sketch, the browser
  uses Excalidraw's `exportToBlob` to upload a composited PNG (image + markups overlaid) to
  `.board/snapshots/`, and passes that exact path in the nudge prompt.

## 4. Incremental semantic patches + relative layout

Instead of asking an LLM to emit 40-field Excalidraw JSON or compute pixel coordinates:

- `BoardPatch` accepts concise operations: `rename`, `add_frame`, `add_node`, `add_note`,
  `add_markdown`, `add_diagram`, `connect`, `update`, `delete`, and `layout`. `rename` sets the board's
  own title, the one thing a patch changes that is not an element.
- Nodes and Markdown cards auto-size to fit their content, and shapes create proper
  Excalidraw bound text (`containerId` + `boundElements`) so text moves when dragged.
- Arrows bind cleanly edge-to-edge (`startBinding` / `endBinding`) and recalculate when
  connected nodes move or lay out.
- Relative placement (`right_of:<id>`, `below:<id>`, `inside:<frame_id>`, `auto`), an absolute
  corner (`"x,y"` in `place`, or the `x`/`y` fields on `update`) and a
  layered auto-layout (`layout`, `add_diagram`) prevent overlapping piles of boxes. A `place`
  string that names no directive and no corner is refused rather than read as `auto`, and a
  corner whose number is too large to hold as a finite float is refused too — an `inf` reaches
  the saved scene, which the response encoder then rejects. When no
  free spot is within reach, the element is placed where it overlaps least and the patch
  result says so.
- `BoardValidate` (`GET /api/boards/{name}/validate.md`) checks the geometry the agent
  cannot see (`scene/validate.py`): overlaps, children outside frames, dangling bindings
  (FAIL); arrow labels on cards, arrows through unrelated cards, crossings, bound text that
  spills out of its shape, and text unreadably small at fit-to-screen (WARN). Every patch
  reply carries the findings that involve the elements it created or changed. A Markdown
  card's content is never checked for fit: the card scrolls and Read opens it whole.
- `add_diagram` takes a graph (nodes, labelled edges, optional groups) and never a coordinate for
  any of its nodes — the engine decides their places. The diagram's *frame* may be anchored
  instead: `x` and `y`, or the same corner written as `"x,y"` in `place`, says where its top-left
  goes while the engine still sizes it. Every other `place` value is relative (`auto`,
  `right_of:<id>`, `below:<id>`), and one that names nothing is refused.
  `scene/graph_layout.py` is a deterministic pure-Python layered engine: DFS cycle breaking
  (back edges are reversed for layering but drawn in their real direction), longest-path
  layering, dummy slots for long edges, barycenter crossing reduction that keeps groups
  contiguous, isotonic-regression coordinate assignment, layer gaps that grow with the widest
  edge label, and orthogonal multi-point arrow routes that send loops round the side. The
  save-time re-anchor pass keeps those elbows because their ends sit on the shapes' edges.
  `scene/arrange.py` applies the result, sizes the frame, and pushes overlapping sibling
  frames and loose elements right or down.

## 5. Per-element reconciliation + live sync

Both the browser and server reconcile concurrent edits per element using Excalidraw's
`(version, versionNonce)` rule. When the agent calls `BoardPatch`, the server pushes an SSE
update over `/api/boards/{name}/stream` so new nodes, Markdown cards, stickies, and arrows
appear live on the open canvas without resetting your camera or clobbering concurrent edits.

## 6. Settle-debounced nudge trigger

`src/board/nudge.py` preserves six core guarantees: off unless `ZRB_BOARD_NUDGE=1`, waits
`ZRB_BOARD_NUDGE_SETTLE` seconds (10s) after the newest mark while looking at the inbox every
`ZRB_BOARD_NUDGE_EVERY` seconds (5s), claims one mark at a time
under an advisory file lock (`daemon.only_one`), leases claims for 10 minutes so crashes
retry instead of dropping marks, identifies marks by content hash, and reads
`.board/inbox.md` directly from disk.

## 7. Offline frontend bundle

The React + Vite frontend under `frontend/` is compiled via `npm run build` (`vite build` +
`frontend/copy-assets.mjs`) into `src/board/static/dist/` and committed to the repository.
That lets Python packaging (`python -m build`) and runtime (`zrb-board`) stay completely
self-contained with zero Node.js or network dependencies.

## 8. Python code layout

The server is one package, split by responsibility:

- `app.py` — the FastAPI app: HTTP routes, request models, and payloads.
- `commands.py` — what each `zrb-board` command does, returning the line it says, or raising
  `CommandError` when it cannot do its job. `__main__.py` is the console script: argv, printing,
  and the exit code; `tasks.py` is the same commands as `zrb board` tasks, imported lazily.
- `store.py` — board files, externalized assets, snapshots, events, inbox, and live streams.
- `transfer.py` — plans a copy or move of elements between boards (selection, fresh ids, placement); `Store.transfer` writes it.
- `scene/` — Excalidraw scene construction and semantic patches:
  - `patch.py` — the public `apply_patch` entry point, and `split_title_operation`, which
    lifts a `rename` out because a title is the board's, not an element's.
  - `editor.py` — the mutable scene copy, placement, and dependent-element updates.
  - `elements.py`, `geometry.py`, `text.py` — element factories and shared measurements.
  - `validate.py` — the geometry checks behind `BoardValidate` and the patch summary.
  - `graph_layout.py` — the pure layered graph layout engine; `arrange.py` — applying a
    layout to elements, fitting frames, and pushing neighbours aside.
  - `operations/` — one focused module per element operation (`add_frame`, `add_node`,
    `add_note`, `add_markdown`, `add_diagram`, `connect`, `update`, `delete`, and `layout`).
- `digest.py` — token-efficient `BoardMap` / `BoardZoom` text.
- `nudge.py` — the inbox-to-agent trigger.
- `daemon.py` — background start, stop, and health-check primitives.
- `tools.py` — the zrb tool wrappers over the HTTP API.
- `config.py` — environment-backed settings.
