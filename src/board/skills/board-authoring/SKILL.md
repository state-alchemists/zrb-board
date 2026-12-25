---
name: board-authoring
description: Draw and revise a zrb-board canvas board. Use before drawing a diagram, flow, architecture or sequence on the board, before turning a document or question into frames and cards, when a board has grown into a wall of cards or text, or when asked what a board should hold.
---

# Authoring a board

Zoomed out, a board shows the shape of the answer. Zoomed in, it shows the evidence for one part. You cannot see the page, so follow the process and let the validator check what you cannot.

## Follow this process every time

1. **State the question and the one-sentence answer.** If you cannot, you are not ready to draw.
2. **Choose a representation for each piece.**
   - Comparison: a table.
   - Explanation: a markdown card.
   - Progress: a checklist.
   - A small flow, sequence or state machine (under about 10 nodes): Mermaid inside a card.
   - A box-and-arrow graph: `add_diagram`.
   - Several levels of detail: separate boards, linked by board cards.
3. **Decide the groups and the reading order.** One frame per question. Inside a diagram, a cluster is a `groups` entry, not another frame. Order runs left to right, then top to bottom.
4. **Draw with `add_diagram` or patches.** Never compute coordinates by hand for a diagram. The engine places and routes it.
5. **Check the result.** Read the validation summary in the `BoardPatch` result. Then run `BoardValidate(name, scope)`. Fix every FAIL. Judge every WARN and keep it only with a reason.
6. **Report what you checked and what you could not.** You cannot see the page. Say so, and name what stayed unchecked.

## Read before you draw

1. `BoardState` lists boards, revisions, frame names and any nudge waiting.
2. `BoardMap` shows frames, elements and connections. It is usually enough to plan an edit.
3. `BoardZoom` gives full text and exact bounds for the frame or ids you will change.

Edit with `BoardPatch`, by id. Do not write a scene file and do not curl the board API. A patch carries the revision it read and reports what it changed.

## Patch operations

`BoardPatch(name, ops, rev)` takes a list of `{"op": ...}` dicts. Give short readable `id`s to frames, nodes and cards, and later ops in the same call can use them in `connect` or `place`.

- `rename`: `{"op": "rename", "title": "What the board is about now"}`. It changes the board's own title and names no id. Send it at most once per call. A rename and element edits in one call land in one revision.
- `add_frame`: `id`, `title`, `place` (`auto`).
- `add_node`: `id`, `shape` (`rectangle|ellipse|diamond|sticky|text`), `text`, `color` (`blue|green|yellow|red|purple|orange|teal|gray`), `frame`, `place`.
- `add_note`: `target` (an element id), `text`, `color`.
- `add_markdown`: `id`, `title`, `markdown`, `frame`, `place`, `color` (`white|blue|yellow|...`). It renders GFM tables, interactive checklists, code blocks and ```mermaid diagrams. Use it for tables, specs, checklists, code and Mermaid.
- `add_board`: `id`, `board` (another board's name), `title`, `frame`, `place`, `color`. A tile that names another board; the reader clicks it to open that board. Use it when a board is a level of another board. The tile shows the target's title and size. `update` retargets one with `"board": "<name>"`.
- `connect`: `from`, `to`, `label`, `style` (`solid|dashed|dotted`).
- `update`: `id` plus any of `text`, `markdown`, `title`, `color`, `place`, `x`, `y`, `width`, `height`, `frame`.
- `delete`: `{"ids": ["n1", "e1"]}`.
- `layout`: `frame`, `direction` (`LR|TB`).
- `add_diagram`: `title` (or `frame` to draw into an existing frame), `direction` (`LR|TB`), `place`, `groups` (`id`, `title`), `nodes` (`id`, `text`, `shape` as `add_node` or `markdown`, `color`, `group`), `edges` (`from`, `to`, `label`, `style`). Use it for a box-and-arrow diagram of three or more nodes. For one-offs use `add_node` plus `connect`.

`place` is `auto`, `right_of:<id>`, `below:<id>`, `left_of:<id>`, `above:<id>`, `inside:<frame>`, or an absolute corner `"x,y"`. A diagram's `place` takes `auto`, `right_of:`, `below:` or `x,y` and anchors the frame, never the nodes.

For `add_diagram`, describe the graph, never the coordinates. The server layers it, spaces labels clear of nodes, routes loops round the side, sizes the frame and pushes neighbours aside.

## Reading the patch reply

The reply ends with `validate:` lines: the geometry problems (FAIL / WARN) that involve what this call created or changed, or `validate: clean`. Fix FAIL lines before moving on. `BoardValidate` gives the whole board's picture.

You cannot see the rendered board, so a patch can succeed while leaving overlapping elements, arrow labels on cards, arrows through unrelated cards, text taller than its card, or text too small to read at fit-to-screen. `BoardValidate` lists them: FAIL is broken, so fix it. WARN reads badly, so judge it. Each comes with element ids. Run it before you call a board done. `scope` is a frame id, element id or comma-separated ids; a frame covers everything inside it. Empty checks the whole board.

## Moving content between boards

Use `BoardTransfer(source, target, ids, mode, place)`. Never rewrite scene files by hand.

- Use it to split a big board into several or to gather cards onto one board.
- `target` must already exist (see `BoardCreate`). `mode` is `copy` (the source stays) or `move` (removes from the source, only after the target is written).
- A frame id takes all of its children. Bound text and arrow labels travel with their shapes. An arrow travels only when both of its ends do; an arrow with one end left behind is dropped and reported.
- Pasted images keep their stored file.
- Ids already taken on the target are replaced with fresh ones, and the mapping is returned.
- `place` is `auto` (free space right of the target's content), `x,y` (top-left, scene coordinates), `right_of:<id>` or `below:<id>`.

## A diagram node is a label, not a document

- A node holds at most about 12 words.
- Put detail in a markdown card beside the diagram, and name the node it explains.
- Keep a frame to about 15 nodes. Past that, split by group or by level.
- Label an edge with one to three words, or leave it bare.
- Loops are fine. The engine routes them.
- Do not build a diagram from markdown cards joined by arrows. It turns a flow into a wall of text.

```
{"op": "add_diagram", "title": "How an order is stored", "direction": "LR",
 "groups": [{"id": "core", "title": "Order service"}],
 "nodes": [{"id": "api", "text": "API gateway"},
           {"id": "svc", "text": "Order service", "group": "core"},
           {"id": "db", "text": "Orders DB", "group": "core"}],
 "edges": [{"from": "api", "to": "svc", "label": "POST /orders"},
           {"from": "svc", "to": "db", "label": "writes"}]}
```

Without `frame`, the op makes a frame named by `title` in a free spot. With `"frame": "<id>"`, it draws into that frame. To grow a diagram later, add nodes with `add_node` and `connect`, then send `{"op": "layout", "frame": "<id>"}`. Do not place the new nodes by hand.

## A card is a scroll window

A markdown card shows its first screen and scrolls the rest.

- Keep the first screen under about 600 characters.
- Open with the claim as a header, then the evidence as sub-bullets. A header that only names the topic, like "Details", reads as empty.
- One fact per card. Split a long card into several.
- End the first screen on a full sentence. Scrollbars can hide, so cut text looks complete.
- Keep a sentence under 25 words.
- Use a table only for things compared, a list for parallel items, and prose for a chain of reasoning.
- The digest marks each card `[fits]` or `[overflows: content X > card Y]`. Overflow is allowed — the card scrolls and Read opens it whole — so the mark is not a defect; it says how much sits below the fold. A card no browser has rendered yet has no measure.

## What belongs on a board

- One frame per question. Use four to six frames. At seven or more, split the board and point at its parts with board cards.
- A frame title names the question, not the department: "Where the time goes", not "Analysis".
- Give each frame one card that states its question and answer. Put it at the frame's left edge, with the evidence to its right.

## Arrows are the argument

- Two or three frame-to-frame arrows beat a dozen border-crossers. An arrow leaving its frame usually marks a card that belongs elsewhere.
- Dragging in the UI can rebind an arrow to whichever card it lands on. After any move in the UI, call `BoardMap` and check both ends of every arrow.
- An arrow whose endpoint lost its card is a defect. Rebind or delete it.

## Board cards point at parts

```
{"op": "add_board", "board": "<name>", "title": "<what it holds>"}
```

The tile shows the target's frames, elements and revision, or reads red for a name that does not exist. An unselected embeddable takes no pointer events. Tell the user to select a board card before clicking to open it.

## Text must stay readable

Text at 16 units must reach 8 px or more when the frame fits a 1440 px window. The validator reports this.

```
scale = window width / frame width
pixels of text = font size x scale
```

If text falls under 8 px, split the frame, shrink the diagram's node count, or add board cards to its parts.

## What the tools cannot settle

Geometry checks do not tell you whether a diagram reads well, or whether the order makes sense. Re-read the digest as a stranger would, then say what you judged and what you only measured.
