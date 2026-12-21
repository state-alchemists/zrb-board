---
name: board-authoring
description: Write and revise a zrb-board canvas board — choose the frames, cards and arrows so the board reads as a map when zoomed out and as evidence when zoomed in. Use when drawing a board from a document or a question, when a board has grown into a wall of cards, or when asked what a board should hold.
---

# Authoring a board

Zoomed out, a board shows the shape of the answer; zoomed in, it shows the evidence for one part of it. Check both views after every edit.

## Read before you draw

1. `BoardState` — which boards exist, their revisions, frame names, and any nudge waiting.
2. `BoardMap` — frames, elements, connections, recent deltas. The cheapest whole picture, and usually enough to plan an edit.
3. `BoardZoom` — only for the frame or ids you are about to change: full text, exact bounds, neighbours, and the local paths of any image.

Then edit with `BoardPatch`, by id. Do not write a scene file and do not curl the board API on someone's board: a patch carries the revision it read and reports what it changed.

## Reading the digest

`BoardMap` prints one line per element:

```
### [f1] "What fails first" (-91,-39 800x948) (3 item(s))
- [m1] markdown "The claim" (-51,669 640x200) [1 line(s)]
- [bd_y0d7bpq6] board "Another board" -> another-board (120,128 320x140)
- [e1] [m1] --"opens"--> [bd_y0d7bpq6]
```

Bounds read `(x,y widthxheight)` in scene units, so a gap in the numbers is a gap on the screen. An arrow line names the element it starts from and the one it ends at, and `~~>` marks an arrow whose ends were guessed from geometry rather than bound. Card bodies come through as fenced markdown; read one before rewriting it, since the words are what you are changing.

## What belongs on a board

- One frame per question. Use four to six frames; at seven or more, split the board and point at its parts with board cards.
- Give each frame one card that states the frame's question and its answer. Place it at the frame's left edge, with the evidence cards to its right.
- A frame title names the question, not the department: "Where the time goes", not "Analysis".
- A card holds one fact.

## A card is a scroll window

A markdown card shows its first screen and scrolls the rest.

- Open with the claim as a header, then the evidence as sub-bullets under it. A header that only names the topic — "Details", "Notes" — reads as empty.
- Scrollbars can hide, so cut text looks complete. End the first screen on a full sentence, and compare the body's length against the card's stored height.
- Keep a sentence under 25 words.
- Use a table only for things compared, a list for parallel items, and prose for a chain of reasoning.

## Arrows are the argument

- Two or three frame-to-frame arrows beat a dozen border-crossers. An arrow leaving its frame usually marks a card that belongs in the other frame.
- Dragging in the UI can rebind an arrow to whichever card it lands on. After any move in the UI, call `BoardMap` again and check both ends of every arrow.
- An arrow whose endpoint lost its card is a defect. Rebind it or delete it; leave it and the board claims a relationship it no longer has.

## Board cards point at parts

```
{"op": "add_board", "board": "<name>", "title": "<what it holds>"}
```

The tile shows the target's frames, elements and revision, or reads red for a name that does not exist. An unselected embeddable takes no pointer events, so tell the user to select a board card before clicking it to open.

## Before you believe a layout

Measure the board; do not eyeball it. Union the frame bounds in the map, then divide that width by the width of the window the board will be opened in — 1440 px when you do not know it.

```
scale = window width / board width
pixels of text = font size x scale
```

Text drawn at 16 units reaches the eye at `16 x scale` pixels. Below about 8 px the text is unreadable when the whole board is in view: split the board, or add board cards to its parts.

The one thing geometry cannot settle is whether a card's words fit inside it. Estimate from characters against the card's stored height, and say it is an estimate.
