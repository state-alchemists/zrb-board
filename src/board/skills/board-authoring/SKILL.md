---
name: board-authoring
description: Write and revise a zrb-board canvas board — choose the frames, cards and arrows so the board reads as a map when zoomed out and as evidence when zoomed in. Use when drawing a board from a document or a question, when a board has grown into a wall of cards, or when asked what a board should hold.
---

# Authoring a board

A board is a map, not a wall of notes. Zoomed out it shows the shape of the
answer; zoomed in it shows the evidence for one part of it. Every rule below
serves that one test.

## Read before you draw

1. `BoardState` — which boards exist, their revisions, frame names, and any
   nudge waiting.
2. `BoardMap` — frames, elements, connections, recent deltas. The cheapest
   whole picture, and usually enough to plan an edit.
3. `BoardZoom` — only for the frame or ids you are about to change: full text,
   exact bounds, neighbours, and the local paths of any image.

Then edit with `BoardPatch`, by id. Do not write a scene file and do not curl
the board API on someone's board: a patch carries the revision it read and
reports what it changed.

## What belongs on a board

- One frame per question. Four to six frames is a board; twelve is a filing
  cabinet.
- A frame holds its own topic card, as its left-most node — not only that
  topic's cards.
- A frame title names the question, not the department: "Where the tokens go",
  not "Analysis".
- A card holds one fact. Its title carries the fact; its body carries the
  evidence for it.
- Prefer the card that answers a question over the card that lists
  everything known about the subject.

## A card is a scroll window

A markdown card shows its first screen and scrolls the rest.

- Put the claim in the first screen. A card whose first screen is a heading
  reads as empty.
- A cut card can look finished: macOS hides a scrollbar until you scroll.
- Write for a reader. A sentence under 25 words. A line under 80 characters.
  A header over one fact, with the evidence as a sub-bullet under it.
- Tables compare; lists list; prose carries a chain of reasoning. A table of
  one row is a sentence that lost its nerve.

## Arrows are the argument

- Two or three frame-to-frame arrows beat a dozen border-crossers. An arrow
  leaving its frame usually marks a card that belongs in the other frame.
- Bound arrows follow their cards through the API, but a drag in the UI
  rewrites bindings — one drag rebound 50 of 79 arrows. After moving cards,
  read the map again instead of trusting the picture.
- An arrow whose endpoint lost its card is a defect. Rebind it or delete it;
  leave it and the board claims a relationship it no longer has.

## Board cards point at parts

`add_board` puts a tile that opens another board, so a large board can point
at its parts instead of containing them. The tile shows the target's frames,
elements and revision, or reads red for a name that does not exist. Excalidraw
gives an unselected embeddable no pointer events, so opening one is select,
then click.

## Reading the digest

`BoardMap` prints one line per element:

```
### [f1] "Where the tokens go" (-91,-39 800x948) (5 item(s))
- [b1] embed (16,27 320x140)
- [m1] markdown "The cause" (-51,669 640x200) [1 line(s)]
- [bd_y0d7bpq6] board "Token spend" -> 0003-where-it-goes (120,128 320x140)
- [e1] arrow from a to b
```

Bounds read `(x,y widthxheight)` in scene units, so a gap in the numbers is a
gap on the screen. Card bodies come through as fenced markdown; read them
before rewriting one, since the words are the thing you are changing.

## Before you believe a layout

Measure it. Board 0003 spans 2,828 × 1,851 units — 0.54× at fit-to-window — so
text drawn at 16 px reaches the eye at about 7 px. When the frames do not fit
the window at a readable scale, the board has a detail level and no overview:
split the board, or add a board card to its parts.

The one thing geometry cannot settle is whether a card's words fit inside it.
Estimate from characters against the card's stored height, and say it is an
estimate.
