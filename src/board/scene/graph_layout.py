"""Deterministic layered graph layout for the board's diagrams.

The engine takes nodes with real sizes, labelled edges and optional groups, and returns
top-left node positions, a polyline for every edge, a position for every edge label and a
box for every group. It is pure Python, has no dependencies and no randomness: the same
input always gives the same output.

The pipeline is the classic layered ("Sugiyama") one:

1. weakly connected components (and nodes sharing a group) are laid out separately and
   stacked along the cross axis;
2. cycles are broken by reversing the DFS back edges for layering only -- they are still
   drawn in their real direction;
3. longest-path layering, then sources are pulled next to their targets;
4. long edges get one dummy slot per skipped layer, so every edge only ever runs between
   adjacent layers;
5. crossings are reduced with alternating barycenter sweeps and an adjacent-swap pass,
   keeping the members of a group contiguous inside a layer;
6. cross-axis coordinates come from isotonic-regression sweeps (every node is pulled
   towards the mean of its neighbours without overlapping its layer mates), then group
   regions push foreign nodes out of their way;
7. the gap between two layers grows with the widest edge label and the number of parallel
   channels, so a label never lands on a node;
8. edges are orthogonal polylines: they leave a node through the side that faces the
   flow, run along the free channels between layers and the free slots inside layers,
   and arrive at the facing side of the target. A reversed (back) edge leaves from the
   cross-axis side of its source and enters the cross-axis side of its target through the
   free lane next to the node, so loops go around the side instead of through a node.

Every edge polyline has an even number of points and its middle segment lies in a corridor
that was reserved for the label, so the label position Excalidraw derives for an arrow
(the middle of its middle segment) is clear of every node.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

Point = tuple[float, float]
Box = tuple[float, float, float, float]

STANDOFF = 6.0  # an arrow ends this far clear of the shape it is bound to
DUMMY_SIZE = 14.0  # cross-axis room of a pass-through slot
CHANNEL_SPACING = 14.0
LABEL_PAD = 14.0
MIN_GAP = 48.0
LOOP_SIZE = 34.0
LOOP_RESERVE = 44.0

GROUP_PAD_SIDE = 24.0
GROUP_PAD_TOP = 50.0  # room for the group's title
GROUP_PAD_BOTTOM = 24.0


@dataclass(frozen=True)
class GraphNode:
    id: str
    width: float
    height: float
    group: str | None = None
    rect_like: bool = True  # rectangles may anchor a self loop off-centre


@dataclass(frozen=True)
class GraphEdge:
    id: str
    source: str
    target: str
    label: tuple[float, float] | None = None  # (width, height) of the label


@dataclass(frozen=True)
class GraphGroup:
    id: str
    title_width: float = 0.0


@dataclass
class GraphLayout:
    """Result of `layout_graph`; every coordinate is relative to the top-left corner."""

    nodes: dict[str, Point] = field(default_factory=dict)
    routes: dict[str, list[Point]] = field(default_factory=dict)
    labels: dict[str, Point] = field(default_factory=dict)  # label centre
    groups: dict[str, Box] = field(default_factory=dict)
    width: float = 0.0
    height: float = 0.0
    warnings: list[str] = field(default_factory=list)


def layout_graph(
    nodes: Sequence[GraphNode],
    edges: Sequence[GraphEdge] = (),
    groups: Sequence[GraphGroup] = (),
    *,
    direction: str = "LR",
    gap: float = 72.0,
) -> GraphLayout:
    """Lay the graph out; *direction* is `LR` (left to right) or `TB` (top to bottom)."""
    horizontal = str(direction).strip().upper() != "TB"
    node_ids = [node.id for node in nodes]
    if len(set(node_ids)) != len(node_ids):
        raise ValueError("node ids must be unique")
    known = set(node_ids)
    group_ids = {group.id for group in groups}
    for node in nodes:
        if node.group is not None and node.group not in group_ids:
            raise ValueError(f"node {node.id!r} names unknown group {node.group!r}")
    for edge in edges:
        if edge.source not in known or edge.target not in known:
            raise ValueError(f"edge {edge.id!r} names an unknown node")

    result = GraphLayout()
    if not nodes:
        return result

    has_groups = bool(groups)
    gap = max(MIN_GAP, float(gap), 110.0 if has_groups else 0.0)
    sep = max(40.0, gap * 0.55, 90.0 if has_groups else 0.0)
    config = _Config(horizontal, gap, sep)

    node_by_id = {node.id: node for node in nodes}
    parent = {node_id: node_id for node_id in node_ids}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(first: str, second: str) -> None:
        a, b = find(first), find(second)
        if a != b:
            parent[max(a, b, key=node_ids.index)] = min(a, b, key=node_ids.index)

    for edge in edges:
        union(edge.source, edge.target)
    first_of_group: dict[str, str] = {}
    for node in nodes:
        if node.group is not None:
            union(first_of_group.setdefault(node.group, node.id), node.id)

    order: list[str] = []
    members: dict[str, list[str]] = {}
    for node_id in node_ids:
        root = find(node_id)
        if root not in members:
            members[root] = []
            order.append(root)
        members[root].append(node_id)

    cursor = 0.0
    spacing = max(48.0, sep)
    group_map = {group.id: group for group in groups}
    for root in order:
        ids = members[root]
        id_set = set(ids)
        component = _layout_component(
            [node_by_id[node_id] for node_id in ids],
            [edge for edge in edges if edge.source in id_set],
            [group_map[g] for g in group_map if any(node_by_id[i].group == g for i in ids)],
            config,
        )
        shift_x, shift_y = (0.0, cursor) if horizontal else (cursor, 0.0)
        for node_id, (x, y) in component.nodes.items():
            result.nodes[node_id] = (x + shift_x, y + shift_y)
        for edge_id, points in component.routes.items():
            result.routes[edge_id] = [(x + shift_x, y + shift_y) for x, y in points]
        for edge_id, (x, y) in component.labels.items():
            result.labels[edge_id] = (x + shift_x, y + shift_y)
        for group_id, (x1, y1, x2, y2) in component.groups.items():
            result.groups[group_id] = (x1 + shift_x, y1 + shift_y, x2 + shift_x, y2 + shift_y)
        result.warnings.extend(component.warnings)
        if horizontal:
            result.width = max(result.width, component.width)
            result.height = cursor + component.height
            cursor += component.height + spacing
        else:
            result.height = max(result.height, component.height)
            result.width = cursor + component.width
            cursor += component.width + spacing
    return result


# --------------------------------------------------------------------------------------
# One connected component, in abstract (major, minor) coordinates.
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Config:
    horizontal: bool
    gap: float
    sep: float

    def to_screen(self, major: float, minor: float) -> Point:
        return (major, minor) if self.horizontal else (minor, major)


@dataclass
class _Item:
    index: int
    node: GraphNode | None  # None for a dummy slot
    layer: int = 0
    major: float = 0.0  # real node extent along the flow
    minor: float = 0.0  # real node extent across the flow
    reserve: float = 0.0  # extra room at the minor start (self loops)
    group: str | None = None
    pos: float = 0.0  # minor centre of the reserved box

    @property
    def size(self) -> float:
        return self.minor + self.reserve

    @property
    def center(self) -> float:
        return self.pos + self.reserve / 2.0


@dataclass
class _Chain:
    edge: GraphEdge
    reversed: bool
    items: list[int]  # item indices, ordered by increasing layer
    label_gap: int = -1  # gap index that holds the label, or -1
    label_layer: int = -1  # layer index whose dummy holds the label, or -1
    levels: list[float] = field(default_factory=list)


def _layout_component(
    nodes: list[GraphNode],
    edges: list[GraphEdge],
    groups: list[GraphGroup],
    config: _Config,
) -> GraphLayout:
    horizontal = config.horizontal
    node_index = {node.id: i for i, node in enumerate(nodes)}
    loops = [edge for edge in edges if edge.source == edge.target]
    plain = [edge for edge in edges if edge.source != edge.target]

    items: list[_Item] = []
    for node in nodes:
        major, minor = (node.width, node.height) if horizontal else (node.height, node.width)
        items.append(_Item(len(items), node, major=major, minor=minor, group=node.group))
    loop_gap: dict[str, float] = {}  # node id -> gap a self loop and its label need after it
    for edge in loops:
        item = items[node_index[edge.source]]
        label_major, label_minor = _oriented(edge.label, horizontal) if edge.label else (0.0, 0.0)
        item.reserve = max(item.reserve, LOOP_RESERVE, 42.0 + label_minor / 2.0)
        loop_gap[edge.source] = max(
            loop_gap.get(edge.source, 0.0), LOOP_SIZE + 12.0 + max(label_major / 2.0, STANDOFF)
        )

    # 1. cycle breaking and layering ---------------------------------------------------
    reversed_edges = _find_back_edges(len(nodes), node_index, plain)
    dag = [
        (node_index[e.target], node_index[e.source]) if rev else (node_index[e.source], node_index[e.target])
        for e, rev in zip(plain, reversed_edges)
    ]
    layers_of = _longest_path_layers(len(nodes), dag)
    for i, layer in enumerate(layers_of):
        items[i].layer = layer

    # 2. layered graph with dummy slots -------------------------------------------------
    chains: list[_Chain] = []
    for edge, rev, (a, b) in zip(plain, reversed_edges, dag):
        chain_items = [a]
        for layer in range(items[a].layer + 1, items[b].layer):
            dummy = _Item(len(items), None, layer=layer, minor=DUMMY_SIZE)
            items.append(dummy)
            chain_items.append(dummy.index)
        chain_items.append(b)
        chain = _Chain(edge, rev, chain_items)
        spans = items[b].layer - items[a].layer
        if edge.label is not None:
            label_major, label_minor = _oriented(edge.label, horizontal)
            if spans % 2 == 1:
                chain.label_gap = items[a].layer + (spans - 1) // 2
            else:
                chain.label_layer = items[a].layer + spans // 2
                dummy = items[chain_items[spans // 2]]
                dummy.minor = max(dummy.minor, label_minor + 8.0)
        chains.append(chain)

    layer_count = max(item.layer for item in items) + 1
    layers: list[list[int]] = [[] for _ in range(layer_count)]
    for item in items:
        layers[item.layer].append(item.index)
    up: dict[int, list[int]] = {item.index: [] for item in items}
    down: dict[int, list[int]] = {item.index: [] for item in items}
    for chain in chains:
        for upper, lower in zip(chain.items, chain.items[1:]):
            down[upper].append(lower)
            up[lower].append(upper)

    # 3. crossing reduction -----------------------------------------------------------
    _order_layers(layers, up, down, items)

    # 4. cross-axis coordinates -------------------------------------------------------
    _assign_minor(layers, up, down, items, config.sep, groups, horizontal)

    # 5. back-edge lanes, channels, layer gaps and major coordinates ---------------------
    for chain in chains:
        a, b = items[chain.items[0]], items[chain.items[-1]]
        if chain.reversed:
            chain.levels = [a.center - a.minor / 2.0 - config.sep / 2.0]
            chain.levels += [items[i].center for i in chain.items[1:-1]]
            chain.levels.append(b.center + b.minor / 2.0 + config.sep / 2.0)
        else:
            chain.levels = [items[i].center for i in chain.items]

    column = [
        max((items[i].major for i in layer if items[i].node is not None), default=0.0)
        for layer in layers
    ]
    loop_needs = {
        items[node_index[node_id]].layer: need for node_id, need in loop_gap.items()
    }
    gaps, channel_x_offsets = _plan_gaps(layer_count, chains, items, config, loop_needs)
    column_start: list[float] = []
    cursor = 0.0
    for k in range(layer_count):
        column_start.append(cursor)
        cursor += column[k] + (gaps[k] if k < layer_count - 1 else 0.0)

    def centre_major(item: _Item) -> float:
        return column_start[item.layer] + column[item.layer] / 2.0

    # 6. routes ----------------------------------------------------------------------
    abstract_routes: dict[str, list[Point]] = {}
    abstract_labels: dict[str, Point] = {}
    for number, chain in enumerate(chains):
        abstract_routes[chain.edge.id] = _route_chain(
            number, chain, items, column_start, column, gaps, channel_x_offsets, centre_major
        )
    for edge in loops:
        item = items[node_index[edge.source]]
        points = _route_loop(item, centre_major(item), horizontal)
        abstract_routes[edge.id] = points
    for edge in plain + loops:
        points = abstract_routes[edge.id]
        abstract_labels[edge.id] = _label_anchor(points)

    # 7. to screen coordinates ---------------------------------------------------------
    result = GraphLayout()
    for i, node in enumerate(nodes):
        item = items[i]
        major_start = centre_major(item) - item.major / 2.0
        minor_start = item.center - item.minor / 2.0
        result.nodes[node.id] = config.to_screen(major_start, minor_start)
    for edge in plain + loops:
        result.routes[edge.id] = [config.to_screen(*p) for p in abstract_routes[edge.id]]
        if edge.label is not None:
            result.labels[edge.id] = config.to_screen(*abstract_labels[edge.id])

    sizes = {node.id: (node.width, node.height) for node in nodes}
    for group in groups:
        boxes = [
            (*result.nodes[n.id], result.nodes[n.id][0] + n.width, result.nodes[n.id][1] + n.height)
            for n in nodes
            if n.group == group.id
        ]
        if not boxes:
            continue
        x1 = min(b[0] for b in boxes) - GROUP_PAD_SIDE
        y1 = min(b[1] for b in boxes) - GROUP_PAD_TOP
        x2 = max(b[2] for b in boxes) + GROUP_PAD_SIDE
        y2 = max(b[3] for b in boxes) + GROUP_PAD_BOTTOM
        x2 = max(x2, x1 + group.title_width + 2 * GROUP_PAD_SIDE)
        result.groups[group.id] = (x1, y1, x2, y2)
    for group_id, box in result.groups.items():
        for node in nodes:
            if node.group == group_id:
                continue
            x, y = result.nodes[node.id]
            if _boxes_overlap(box, (x, y, x + node.width, y + node.height)):
                result.warnings.append(
                    f"group {group_id!r} region covers node {node.id!r} that is not a member"
                )

    # 8. normalise to the top-left corner ---------------------------------------------------
    xs: list[float] = []
    ys: list[float] = []
    for node in nodes:
        x, y = result.nodes[node.id]
        w, h = sizes[node.id]
        xs += [x, x + w]
        ys += [y, y + h]
    for points in result.routes.values():
        xs += [p[0] for p in points]
        ys += [p[1] for p in points]
    for edge in plain + loops:
        if edge.label is None:
            continue
        cx, cy = result.labels[edge.id]
        xs += [cx - edge.label[0] / 2.0, cx + edge.label[0] / 2.0]
        ys += [cy - edge.label[1] / 2.0, cy + edge.label[1] / 2.0]
    for x1, y1, x2, y2 in result.groups.values():
        xs += [x1, x2]
        ys += [y1, y2]
    min_x, min_y = min(xs), min(ys)
    result.width = max(xs) - min_x
    result.height = max(ys) - min_y
    result.nodes = {k: (_r(x - min_x), _r(y - min_y)) for k, (x, y) in result.nodes.items()}
    result.routes = {
        k: [(_r(x - min_x), _r(y - min_y)) for x, y in pts] for k, pts in result.routes.items()
    }
    result.labels = {k: (_r(x - min_x), _r(y - min_y)) for k, (x, y) in result.labels.items()}
    result.groups = {
        k: (_r(a - min_x), _r(b - min_y), _r(c - min_x), _r(d - min_y))
        for k, (a, b, c, d) in result.groups.items()
    }
    return result


def _r(value: float) -> float:
    return round(value, 1)


def _oriented(size: tuple[float, float], horizontal: bool) -> tuple[float, float]:
    return (size[0], size[1]) if horizontal else (size[1], size[0])


def _boxes_overlap(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


# --------------------------------------------------------------------------------------
# Layering
# --------------------------------------------------------------------------------------


def _find_back_edges(
    count: int, node_index: dict[str, int], edges: list[GraphEdge]
) -> list[bool]:
    """Flag the edges that close a cycle in a DFS from the sources (stable order)."""
    outgoing: list[list[tuple[int, int]]] = [[] for _ in range(count)]
    indegree = [0] * count
    for position, edge in enumerate(edges):
        source, target = node_index[edge.source], node_index[edge.target]
        outgoing[source].append((position, target))
        indegree[target] += 1
    roots = [i for i in range(count) if indegree[i] == 0] + [
        i for i in range(count) if indegree[i] != 0
    ]
    state = [0] * count  # 0 new, 1 on the stack, 2 done
    back = [False] * len(edges)
    for root in roots:
        if state[root]:
            continue
        state[root] = 1
        stack = [(root, 0)]
        while stack:
            node, cursor = stack.pop()
            if cursor < len(outgoing[node]):
                stack.append((node, cursor + 1))
                position, target = outgoing[node][cursor]
                if state[target] == 1:
                    back[position] = True
                elif state[target] == 0:
                    state[target] = 1
                    stack.append((target, 0))
            else:
                state[node] = 2
    return back


def _longest_path_layers(count: int, edges: list[tuple[int, int]]) -> list[int]:
    successors: list[list[int]] = [[] for _ in range(count)]
    predecessors: list[list[int]] = [[] for _ in range(count)]
    indegree = [0] * count
    for a, b in edges:
        successors[a].append(b)
        predecessors[b].append(a)
        indegree[b] += 1
    topological: list[int] = []
    ready = [i for i in range(count) if indegree[i] == 0]
    layer = [0] * count
    while ready:
        node = ready.pop(0)
        topological.append(node)
        for nxt in successors[node]:
            layer[nxt] = max(layer[nxt], layer[node] + 1)
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    # Pull each source down next to its nearest target so edges stay short.
    for node in reversed(topological):
        if not predecessors[node] and successors[node]:
            layer[node] = min(layer[nxt] for nxt in successors[node]) - 1
    lowest = min(layer)
    return [value - lowest for value in layer]


# --------------------------------------------------------------------------------------
# Crossing reduction
# --------------------------------------------------------------------------------------


def _order_layers(
    layers: list[list[int]],
    up: dict[int, list[int]],
    down: dict[int, list[int]],
    items: list[_Item],
) -> None:
    for layer in layers:
        layer[:] = _contiguous(sorted(layer), items)
    if len(layers) < 2:
        return
    best = [list(layer) for layer in layers]
    best_score = _count_crossings(layers, down)
    stale = 0
    for sweep in range(32):
        if best_score == 0:
            break
        if sweep % 2 == 0:
            for k in range(1, len(layers)):
                _reorder(layers, k, k - 1, up, items)
        else:
            for k in range(len(layers) - 2, -1, -1):
                _reorder(layers, k, k + 1, down, items)
        _transpose(layers, down, items)
        score = _count_crossings(layers, down)
        if score < best_score:
            best, best_score, stale = [list(layer) for layer in layers], score, 0
        else:
            stale += 1
            if stale >= 6:
                break
    for layer, ordered in zip(layers, best):
        layer[:] = ordered


def _contiguous(order: list[int], items: list[_Item]) -> list[int]:
    """Gather the members of each group at the place of the group's first member."""
    seen: set[str] = set()
    result: list[int] = []
    for index in order:
        group = items[index].group
        if group is None:
            result.append(index)
        elif group not in seen:
            seen.add(group)
            result.extend(i for i in order if items[i].group == group)
    return result


def _reorder(
    layers: list[list[int]],
    k: int,
    reference: int,
    neighbours: dict[int, list[int]],
    items: list[_Item],
) -> None:
    position = {index: i for i, index in enumerate(layers[reference])}
    current = layers[k]

    def key_of(index: int) -> float | None:
        near = [position[n] for n in neighbours[index] if n in position]
        if not near:
            return None
        near.sort()
        middle = len(near) // 2
        if len(near) % 2:
            return float(near[middle])
        return (near[middle - 1] + near[middle]) / 2.0

    units: list[list[int]] = []
    for index in current:
        group = items[index].group
        if group is not None and units and items[units[-1][0]].group == group:
            units[-1].append(index)
        else:
            units.append([index])
    keyed: list[float | None] = []
    for unit in units:
        member_keys = [key_of(i) for i in unit]
        known = [value for value in member_keys if value is not None]
        keyed.append(sum(known) / len(known) if known else None)
    movable = [i for i, value in enumerate(keyed) if value is not None]
    ordered = sorted(movable, key=lambda i: (keyed[i], i))
    arranged: list[list[int]] = list(units)
    for slot, unit_index in zip(movable, ordered):
        arranged[slot] = units[unit_index]
    flat: list[int] = []
    for unit in arranged:
        if len(unit) > 1:
            own = {i: key_of(i) for i in unit}
            rank = {i: n for n, i in enumerate(unit)}
            unit = sorted(unit, key=lambda i: (own[i] if own[i] is not None else rank[i], rank[i]))
        flat.extend(unit)
    layers[k] = flat


def _crossings_between(upper: list[int], lower: list[int], down: dict[int, list[int]]) -> int:
    position = {index: i for i, index in enumerate(lower)}
    pairs = [(i, position[t]) for i, index in enumerate(upper) for t in down[index] if t in position]
    count = 0
    for a in range(len(pairs)):
        for b in range(a + 1, len(pairs)):
            if (pairs[a][0] - pairs[b][0]) * (pairs[a][1] - pairs[b][1]) < 0:
                count += 1
    return count


def _count_crossings(layers: list[list[int]], down: dict[int, list[int]]) -> int:
    return sum(_crossings_between(layers[k], layers[k + 1], down) for k in range(len(layers) - 1))


def _transpose(layers: list[list[int]], down: dict[int, list[int]], items: list[_Item]) -> None:
    up_of: dict[int, list[int]] = {}
    for parent, children in down.items():
        for child in children:
            up_of.setdefault(child, []).append(parent)

    def local(k: int) -> int:
        total = 0
        if k > 0:
            total += _crossings_between(layers[k - 1], layers[k], down)
        if k + 1 < len(layers):
            total += _crossings_between(layers[k], layers[k + 1], down)
        return total

    for _ in range(3):
        improved = False
        for k, layer in enumerate(layers):
            for i in range(len(layer) - 1):
                a, b = layer[i], layer[i + 1]
                if items[a].group != items[b].group:
                    continue
                before = local(k)
                layer[i], layer[i + 1] = b, a
                if local(k) < before:
                    improved = True
                else:
                    layer[i], layer[i + 1] = a, b
        if not improved:
            break


# --------------------------------------------------------------------------------------
# Cross-axis coordinates
# --------------------------------------------------------------------------------------


def _pair_sep(a: _Item, b: _Item, sep: float) -> float:
    return 16.0 if a.node is None and b.node is None else sep


def _isotonic(targets: list[float]) -> list[float]:
    blocks: list[list[float]] = []
    for target in targets:
        blocks.append([target, 1.0])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] >= blocks[-1][0] / blocks[-1][1]:
            total, count = blocks.pop()
            blocks[-1][0] += total
            blocks[-1][1] += count
    fitted: list[float] = []
    for total, count in blocks:
        fitted.extend([total / count] * int(count))
    return fitted


def _requirements(layer: list[int], items: list[_Item], sep: float) -> list[float]:
    return [
        (items[a].size + items[b].size) / 2.0 + _pair_sep(items[a], items[b], sep)
        for a, b in zip(layer, layer[1:])
    ]


def _place_layer(layer: list[int], items: list[_Item], sep: float, desired: list[float]) -> None:
    offsets = [0.0]
    for requirement in _requirements(layer, items, sep):
        offsets.append(offsets[-1] + requirement)
    fitted = _isotonic([d - o for d, o in zip(desired, offsets)])
    for index, base, offset in zip(layer, fitted, offsets):
        items[index].pos = base + offset


def _assign_minor(
    layers: list[list[int]],
    up: dict[int, list[int]],
    down: dict[int, list[int]],
    items: list[_Item],
    sep: float,
    groups: list[GraphGroup],
    horizontal: bool,
) -> None:
    for layer in layers:
        _place_layer(layer, items, sep, [float(i) for i in range(len(layer))])
    for layer in layers:
        _place_layer(layer, items, sep, [items[i].pos for i in layer])

    def pull(k: int, neighbour_maps: list[dict[int, list[int]]]) -> None:
        desired = []
        for index in layers[k]:
            near = [items[n].center for m in neighbour_maps for n in m[index]]
            centre = sum(near) / len(near) if near else items[index].center
            desired.append(centre - items[index].reserve / 2.0)
        _place_layer(layers[k], items, sep, desired)

    for _ in range(4):
        for k in range(1, len(layers)):
            pull(k, [up])
        for k in range(len(layers) - 2, -1, -1):
            pull(k, [down])
    for _ in range(3):
        for k in range(len(layers)):
            pull(k, [up, down])
    if groups:
        _enforce_groups(layers, items, sep, [g.id for g in groups], horizontal)


def _enforce_groups(
    layers: list[list[int]], items: list[_Item], sep: float, group_ids: list[str], horizontal: bool
) -> None:
    pad_start = GROUP_PAD_TOP if horizontal else GROUP_PAD_SIDE
    pad_end = GROUP_PAD_BOTTOM if horizontal else GROUP_PAD_SIDE
    margin = 16.0
    for _ in range(16):
        moved = False
        for group in group_ids:
            members = [i for i in items if i.group == group]
            if not members:
                continue
            start = min(m.center - m.minor / 2.0 for m in members) - pad_start
            end = max(m.center + m.minor / 2.0 for m in members) + pad_end
            low = min(m.layer for m in members)
            high = max(m.layer for m in members)
            for k in range(low, high + 1):
                layer = layers[k]
                inside = [n for n, index in enumerate(layer) if items[index].group == group]
                for n, index in enumerate(layer):
                    item = items[index]
                    if item.group == group:
                        continue
                    after = n > inside[-1] if inside else item.center >= (start + end) / 2.0
                    if after:
                        limit = end + margin + (pad_start if item.group else 0.0) + item.reserve + item.minor / 2.0
                        if item.center < limit - 0.01:
                            item.pos += limit - item.center
                            moved = True
                    else:
                        limit = start - margin - (pad_end if item.group else 0.0) - item.minor / 2.0
                        if item.center > limit + 0.01:
                            item.pos -= item.center - limit
                            moved = True
                requirements = _requirements(layer, items, sep)
                for n in range(1, len(layer)):
                    below = items[layer[n]]
                    above = items[layer[n - 1]]
                    if below.pos - above.pos < requirements[n - 1] and below.group != group:
                        below.pos = above.pos + requirements[n - 1]
                for n in range(len(layer) - 2, -1, -1):
                    below = items[layer[n + 1]]
                    above = items[layer[n]]
                    if below.pos - above.pos < requirements[n] and above.group != group:
                        above.pos = below.pos - requirements[n]
        for number, first_id in enumerate(group_ids):
            for second_id in group_ids[number + 1 :]:
                if _separate_groups(layers, items, sep, first_id, second_id, pad_start, pad_end, margin):
                    moved = True
        if not moved:
            break


def _separate_groups(
    layers: list[list[int]],
    items: list[_Item],
    sep: float,
    first_id: str,
    second_id: str,
    pad_start: float,
    pad_end: float,
    margin: float,
) -> bool:
    """Keep two group regions that share a layer from overlapping; True when one moved."""
    first = [i for i in items if i.group == first_id]
    second = [i for i in items if i.group == second_id]
    if not first or not second:
        return False
    low = max(min(m.layer for m in first), min(m.layer for m in second))
    high = min(max(m.layer for m in first), max(m.layer for m in second))
    if low > high:
        return False
    order = 0.0
    for k in range(low, high + 1):
        positions = {items[index].group: n for n, index in reversed(list(enumerate(layers[k])))}
        if first_id in positions and second_id in positions:
            order = positions[second_id] - positions[first_id]
            break
    else:
        order = sum(m.center for m in second) / len(second) - sum(m.center for m in first) / len(first)
    if order < 0:
        first, second = second, first
    end = max(m.center + m.minor / 2.0 for m in first) + pad_end
    start = min(m.center - m.minor / 2.0 for m in second) - pad_start
    need = end + margin - start
    if need <= 0.01:
        return False
    for member in second:
        member.pos += need
    for k in sorted({m.layer for m in second}):
        layer = layers[k]
        requirements = _requirements(layer, items, sep)
        for n in range(1, len(layer)):
            below, above = items[layer[n]], items[layer[n - 1]]
            if below.pos - above.pos < requirements[n - 1]:
                below.pos = above.pos + requirements[n - 1]
    return True


# --------------------------------------------------------------------------------------
# Gaps, channels and routes
# --------------------------------------------------------------------------------------


def _plan_gaps(
    layer_count: int,
    chains: list[_Chain],
    items: list[_Item],
    config: _Config,
    loop_needs: dict[int, float],
) -> tuple[list[float], dict[tuple[int, int], float]]:
    """Width of every gap between layers, and the offset of each edge's channel in it."""
    segments: dict[int, list[tuple[float, float, int]]] = {k: [] for k in range(layer_count - 1)}
    for number, chain in enumerate(chains):
        first = items[chain.items[0]].layer
        for j in range(len(chain.items) - 1):
            low, high = sorted((chain.levels[j], chain.levels[j + 1]))
            segments[first + j].append((low, high, number))

    offsets: dict[tuple[int, int], float] = {}
    gaps: list[float] = []
    for k in range(layer_count - 1):
        ends: list[float] = []
        used = 0
        assigned: dict[int, int] = {}
        for low, high, number in sorted(segments[k]):
            for channel, last in enumerate(ends):
                if low > last + 8.0:
                    ends[channel] = high
                    break
            else:
                channel = len(ends)
                ends.append(high)
            assigned[number] = channel
            used = len(ends)
        spread = (max(used, 1) - 1) * CHANNEL_SPACING
        for number, channel in assigned.items():
            offsets[(k, number)] = channel * CHANNEL_SPACING - spread / 2.0
        label_room = 0.0
        for chain in chains:
            if chain.label_gap == k and chain.edge.label is not None:
                label_room = max(label_room, _oriented(chain.edge.label, config.horizontal)[0])
        width = max(config.gap, label_room + 2.0 * LABEL_PAD + spread, spread + 4.0 * STANDOFF + 16.0)
        width = max(width, loop_needs.get(k, 0.0))
        gaps.append(width)
    return gaps, offsets


def _route_chain(
    number: int,
    chain: _Chain,
    items: list[_Item],
    column_start: list[float],
    column: list[float],
    gaps: list[float],
    offsets: dict[tuple[int, int], float],
    centre_major,
) -> list[Point]:
    first, last = items[chain.items[0]], items[chain.items[-1]]
    layer0 = first.layer

    def channel_x(k: int) -> float:
        return column_start[k] + column[k] + gaps[k] / 2.0 + offsets[(k, number)]

    body: list[Point] = []
    for j in range(len(chain.items) - 1):
        k = layer0 + j
        body.append((channel_x(k), chain.levels[j]))
        body.append((channel_x(k), chain.levels[j + 1]))

    if not chain.reversed:
        start = (centre_major(first) + first.major / 2.0 + STANDOFF, first.center)
        end = (centre_major(last) - last.major / 2.0 - STANDOFF, last.center)
        return [start, *body, end]

    # Reversed: drawn from the later node round the side to the earlier one.
    lane_in, lane_out = chain.levels[0], chain.levels[-1]
    points: list[Point] = [
        (centre_major(first), first.center - first.minor / 2.0 - STANDOFF),
        (centre_major(first), lane_in),
        *body,
        (centre_major(last), lane_out),
        (centre_major(last), last.center + last.minor / 2.0 + STANDOFF),
    ]
    points.reverse()
    return points


def _route_loop(item: _Item, major_centre: float, horizontal: bool) -> list[Point]:
    top = item.center - item.minor / 2.0
    major_end = major_centre + item.major / 2.0
    if item.node is not None and item.node.rect_like:
        start_major = major_centre + item.major / 4.0
        end_minor = item.center - item.minor / 4.0
    else:
        start_major = major_centre
        end_minor = item.center
    return [
        (start_major, top - STANDOFF),
        (start_major, top - LOOP_SIZE),
        (major_end + LOOP_SIZE, top - LOOP_SIZE),
        (major_end + LOOP_SIZE, end_minor),
        (major_end + STANDOFF, end_minor),
    ]


def _label_anchor(points: list[Point]) -> Point:
    """Where Excalidraw puts an arrow's label: the middle of its middle segment."""
    count = len(points)
    if count % 2:
        return points[count // 2]
    a, b = points[count // 2 - 1], points[count // 2]
    return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
