# zrb-board

An Excalidraw-backed infinite whiteboard for a human and a coding agent: zoom in and out,
arrange frames and diagrams, paste images, sketch directly on top of them, and nudge the
agent to collaborate right on the canvas.

The design — why scenes are standard `.excalidraw` files with externalized images, how
tiered spatial digests (`BoardMap` / `BoardZoom`) save tokens, why agent edits are
incremental patches with relative layout, and how the nudge trigger works — is in
[`docs/architecture.md`](docs/architecture.md).

## Install

```bash
pip install zrb-board
zrb-board          # http://127.0.0.1:8765
```

The wheel bundles the Excalidraw frontend and its fonts — no network is required at runtime.

## Run it from a checkout

```bash
cd ~/zrb-board
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # once
.venv/bin/zrb-board                                          # http://127.0.0.1:8765
```

## Building the frontend

The prebuilt frontend lives under `src/board/static/dist/` and is included in the Python
wheel, so end users and Python-only contributors never need Node.js.

If you edit files under `frontend/` (React, Excalidraw integration, Markdown cards, or CSS),
rebuild the static bundle with Node.js 20+:

```bash
npm ci               # install frontend dependencies from package-lock.json
npm run build        # runs Vite + frontend/copy-assets.mjs -> src/board/static/dist/
```

What `npm run build` does:

1. `vite build` bundles `frontend/src/` (`@excalidraw/excalidraw`, `marked`, `dompurify`,
   and lazy-loaded `mermaid`) into `src/board/static/dist/`.
2. `node frontend/copy-assets.mjs` copies Excalidraw's runtime fonts into
   `src/board/static/dist/fonts/` (skipping the optional 12 MB CJK subset so the wheel stays
   compact) so the board works completely offline.

Other useful frontend scripts:

```bash
npm run dev          # Vite dev server (proxies /api/* to http://127.0.0.1:8765)
npm test             # runs node --test tests-js/*.test.js (zero-dependency ESM helpers)
```

Commit the updated `src/board/static/dist/` files whenever you change `frontend/` so CI and
`python -m build` package the latest UI without requiring Node.js.

Your boards live in `~/.zrb/board`, never in this checkout:

```
~/.zrb/board/boards/<name>.excalidraw     standard Excalidraw scene JSON (no inline base64)
~/.zrb/board/assets/<sha256>.<ext>        pasted images, content-addressed
~/.zrb/board/.board/inbox.md              nudges queued via "Nudge"
~/.zrb/board/.board/events/<name>.jsonl   compact change log for token-efficient deltas
~/.zrb/board/.board/snapshots/<id>.png    composited PNG crops exported on nudge
```

*(Any legacy `~/.zrb/board/docs/` markdown files are left completely untouched.)*

Every setting is `$ZRB_BOARD_<NAME>` (with `ZRB` read from `_ZRB_ENV_PREFIX`):

| Variable | Default | What it does |
|---|---|---|
| `ZRB_BOARD_HOME` | `~/.zrb/board` | root folder holding `boards/`, `assets/`, and `.board/` |
| `ZRB_BOARD_BOARDS` | `<home>/boards` | `.excalidraw` board files |
| `ZRB_BOARD_ASSETS` | `<home>/assets` | externalized pasted images |
| `ZRB_BOARD_META` | `<home>/.board` | inbox, claim ledger, change logs, and snapshots |
| `ZRB_BOARD_HOST` | `127.0.0.1` | bind address (loopback desk, no auth) |
| `ZRB_BOARD_PORT` | `8765` | port |
| `ZRB_BOARD_AGENT_NAME` | `agent` | display & author name for the agent (also falls back to `BOARD_AUTHOR`) |
| `ZRB_BOARD_USER_NAME` | `user` | author name recorded for browser edits |
| `ZRB_BOARD_NUDGE` | unset — off | `1` lets a canvas nudge start a chat turn automatically |
| `ZRB_BOARD_NUDGE_EVERY` | `5` | seconds between trigger checks |
| `ZRB_BOARD_NUDGE_SETTLE` | `10` | seconds of quiet before a nudge starts a turn |
| `ZRB_BOARD_COLLAPSE_BELOW` | `0.6` | canvas zoom under which a card draws only its title |

## Run it in the background

```bash
zrb-board -d        # detached server, writes ~/.zrb/board/board.pid
zrb-board status    # running status and health check
zrb-board stop      # stops that pid cleanly
```

## Run it through zrb

`board.zrb_init` (see [The agent's tools](#the-agents-tools)) also registers these commands
as zrb tasks, so one `zrb` reaches the board without the console script on `PATH`:

```bash
zrb board serve         # zrb-board
zrb board background    # zrb-board -d
zrb board stop          # zrb-board stop
zrb board status        # zrb-board status
zrb board mcp           # zrb-board mcp
zrb board version       # zrb-board --version
zrb board help          # zrb-board --help
```

Each task hands back the line its command prints, so the two spellings say the same thing:
both call the commands in `src/board/commands.py`, and the console script reaches them through
`src/board/__main__.py`. `board.tasks` imports those commands when one runs, never when the
plugin loads, so `zrb --help` never loads FastAPI or uvicorn. `zrb-board` itself is unchanged,
and still works without zrb installed. The zrb side needs zrb 4.21.0 or newer, the first
release with `zrb.plugin`; the `zrb` extra declares that floor
(`pip install zrb-board[zrb]`).

## Working on the canvas

- **Infinite canvas:** pan, zoom in/out, group areas into **Frames** (`F`), draw rectangles,
  diamonds, ellipses, bound arrows, stickies, and freehand sketches.
- **Rich Markdown cards (`+ MD`):** embed editable Markdown cards directly on the canvas with
  GFM tables, interactive clickable checklists (`- [ ]` / `- [x]`), syntax-formatted code blocks,
  and live ` ```mermaid ` diagrams — draggable, resizable, and connectable with Excalidraw arrows.
  **Read** on a card opens the same Markdown full width in a dialog (`Esc` closes it), so a card
  can stay small on the canvas and still be readable.
- **Paste images (`Cmd+V` / drag-and-drop):** pasted images are automatically uploaded to
  `~/.zrb/board/assets/<hash>.<ext>` so scene files stay small and diffable. You can draw
  arrows, circles, and sticky notes directly over pasted screenshots.
- **Live sync:** when the agent patches the board, new nodes, stickies, and arrows appear live
  on your open canvas via Server-Sent Events (`/api/boards/{name}/stream`) without losing
  your zoom/pan or concurrent edits.
- **Rename a board (`✎` beside the board switcher):** type the new title and press `Enter`
  (`Escape` cancels). The title is part of the board's revision, so the agent's next `BoardMap`
  reads it; the board's name — its URL and its file — stays as it was.
- **Nudge (`✦ Nudge` or `Cmd+Shift+Enter`):** select elements (or a frame) and send a
  nudge with an optional message. When your selection includes pasted images or freehand
  sketches, **Attach composited PNG snapshot** is automatically checked so the agent receives a
  crisp cropped image with your drawings overlaid.

## The agent's tools

Install it into the environment zrb runs from, then name the module there:

```sh
pipx inject --include-apps zrb zrb-board   # if zrb came from pipx
# pip install zrb-board                    # if zrb came from pip, in that same venv

export ZRB_INIT_MODULES="${ZRB_INIT_MODULES:+$ZRB_INIT_MODULES,}board.zrb_init"
```

`--include-apps` is what links the `zrb-board` command beside `zrb` — the canvas server, and
`zrb-board mcp`; plain `pipx inject` installs the package and links no command. A
white-labeled zrb reads `<its prefix>_INIT_MODULES` (`_ZRB_ENV_PREFIX` names it), so replace
`ZRB` above when it is set. A `pipx install zrb-board` on its own is not enough for the zrb
side either: zrb imports `board.zrb_init`, and its environment cannot see a package installed
into another. If a profile line still exports `ZRB_INIT_SCRIPTS=...board/zrb_init.py`, remove
it first: with both, the module loads twice and the nine tools register twice.

`zrb-board init-path` is gone: the profile names the module, and nothing loads the file by
path any more. A profile still carrying `$(zrb-board init-path)` captures an empty string and
prints the warning in your terminal.

Nine auto-approved tools in `src/board/tools.py`:

| Tool | What it does |
|---|---|
| `BoardState` | pending nudges + every board with its revision, counts, and frame names |
| `BoardMap` | token-efficient macro map (frames, BlurryShapes, edges, clustered sketches, recent change deltas) |
| `BoardZoom` | focused view of a frame, element id(s) + neighbors, or `x,y,w,h` region — full text, bounds, and local image/snapshot paths |
| `BoardCreate` | create a new empty canvas board (409 if name exists) |
| `BoardPatch` | incremental semantic edits (`rename`, `add_frame`, `add_node`, `add_note`, `add_markdown`, `add_diagram`, `connect`, `update`, `delete`, `layout`) with relative placement (`right_of:`, `below:`, `inside:`), an absolute corner (`"x,y"`, or the `x`/`y` fields — on a diagram it anchors the frame, never the nodes) and auto-sizing |
| `BoardValidate` | check the geometry the agent cannot see: overlapping elements, children outside their frame, dangling arrow bindings, arrow labels on cards, arrows through unrelated cards, crossing arrows, bound text spilling out of its shape, text too small to read at fit-to-screen — FAIL / WARN lines with element ids, optionally scoped to a frame or ids. A Markdown card's content is never checked for fit: it scrolls, and Read opens it whole. `BoardPatch` also ends each reply with the findings about what it just touched (`validate: clean` when there are none) |
| `BoardTransfer` | copy or move elements between boards (`ids` may include frames; children, labels, internal arrows, and images travel; fresh ids on collision; `place`: `auto`, `x,y`, `right_of:<id>`, `below:<id>`) |
| `BoardSnapshot` | list exact local PNG paths for composited snapshots and pasted images |
| `BoardRetireMarks` | retire handled nudge marks by `id` or timestamp watermark |

To draw a graph, describe it and let the server lay it out — `add_diagram` layers the nodes,
reduces crossings, keeps edge labels clear of cards, routes loops round the side, sizes the
frame, and pushes neighbouring frames aside:

```json
{"op": "add_diagram", "title": "Checkout", "direction": "LR",
 "groups": [{"id": "store", "title": "Storage"}],
 "nodes": [{"id": "api", "text": "API Gateway"},
           {"id": "pay", "text": "Payments", "color": "green"},
           {"id": "db", "text": "Postgres", "group": "store"}],
 "edges": [{"from": "api", "to": "pay", "label": "charge"},
           {"from": "pay", "to": "db", "label": "SQL"},
           {"from": "pay", "to": "api", "label": "retry", "style": "dashed"}]}
```

Node ids stay usable as aliases in later ops; `layout` re-runs the same engine on a frame.
Keep node text short (the patch summary warns past ~12 words) and put detail in a card.

The same module registers the **board-authoring skill**
(`src/board/skills/board-authoring/SKILL.md`). It teaches an agent how to read and lay out a
board — a drawing process, one frame per question, a card whose claim fits its first screen,
diagram nodes that are labels, arrows that stay inside their frame. `BoardState`,
`BoardPatch` and the nudge prompt point at it. It ships in the package, so the instructions cannot drift from the
tools they describe. zrb lists it beside the core skills; an agent activates it by name.

## Use it from another agent

The same nine tools are an MCP server on stdin/stdout, for an agent that is not zrb. Start
the board, then point the client at it:

```json
{
  "mcpServers": {
    "zrb-board": {
      "command": "zrb-board",
      "args": ["mcp"]
    }
  }
}
```

The server needs the `mcp` package: `pip install "zrb-board[mcp]"`. Without it, `zrb-board mcp`
says so on stderr and exits 2.

A zrb user must not add this to `mcp-config.json`: zrb already has `BoardState` and the other
eight through `board.zrb_init`, so they would appear twice — once native, once over MCP — and
the agent would pick between two identical tool names.

## API

| Route | Purpose |
|---|---|
| `GET /api/config` | UI display defaults (`agentName`, `userName`) |
| `GET /api/boards` | list boards with counts and frame names |
| `POST /api/boards` | `{name, title}` — create a new board |
| `GET /api/boards/{name}` | full Excalidraw scene with hydrated `/api/assets/` URLs |
| `PUT /api/boards/{name}` | save scene (reconciles concurrent edits by element version and GCs dropped assets) |
| `DELETE /api/boards/{name}` | remove a board, its change log, snapshots, pending nudges, and unreferenced assets |
| `POST /api/boards/{name}/patch` | apply semantic patch ops atomically |
| `POST /api/boards/{name}/transfer` | `{target, ids, mode: copy\|move, place, actor}` — copy or move elements to another board; returns the id mapping, dropped arrows, and both revisions |
| `GET /api/boards/{name}/map.md` | token-efficient zoomed-out digest (`?since_rev=...`) |
| `GET /api/boards/{name}/zoom.md` | zoomed-in digest (`?target=f1` or `n1,n2` or `x,y,w,h`) |
| `GET /api/boards/{name}/visuals` | list snapshots and pasted images with local paths |
| `GET /api/boards/{name}/stream` | Server-Sent Events stream for live browser sync |
| `POST /api/assets` / `GET /api/assets/{id}` | externalized content-addressed image storage |
| `POST /api/snapshots` / `GET /api/snapshots/{id}` | composited visual crops for agent inspection |
| `GET`/`POST /api/inbox`, `POST /api/inbox/retire` | nudge queue |

## Tests

```bash
.venv/bin/python -m pytest -q
node --test tests-js/*.test.js
.venv/bin/python test_ci.py
```
