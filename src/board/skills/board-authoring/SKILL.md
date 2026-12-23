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

To move content between boards, use `BoardTransfer(source, target, ids, mode, place)`. Never edit scene files to move it.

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
