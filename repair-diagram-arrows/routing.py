"""Orthogonal routing for a measured, model-edited plate. No graph inference."""

import heapq
import itertools
import math

from check_graph import through

NORMAL = {"t": (0, -1), "r": (1, 0), "b": (0, 1), "l": (-1, 0)}


def pad(r, d):
    l, t, u, b = r
    return (l - d, t - d, u + d, b + d)


def straightened(points):
    out = []
    for xy in points:
        if out and xy == out[-1]:
            continue
        if len(out) >= 2:
            a, b = out[-2:]
            if any(
                a[k] == b[k] == xy[k] and (b[1 - k] - a[1 - k]) * (xy[1 - k] - b[1 - k]) > 0
                for k in [0, 1]
            ):
                out.pop()
        out.append(xy)
    return [list(p) for p in out]


def keep_clear(points, width):
    # Diagonals of retained lines get a conservative staircase envelope.
    for a, b in itertools.pairwise(points):
        count = max(
            1, min(32, math.ceil(min(abs(x - y) for x, y in zip(a, b)) / max(6, width)))
        )
        for i in range(count):
            p, q = [tuple(x + (y - x) * v / count for x, y in zip(a, b)) for v in (i, i + 1)]
            yield pad((*map(min, p, q), *map(max, p, q)), width)


def path_between(start, end, outward, inward, size, margin, obstacles, penalty):
    """Shortest Manhattan path with a bend cost and mandatory port directions."""
    xs, ys = [set((margin, limit - margin, start[k], end[k])) for k, limit in enumerate(size)]
    for a, b, c, d in obstacles:
        xs.update((a - 1, c + 1))
        ys.update((b - 1, d + 1))
    axes = [
        sorted(x for x in vals if margin <= x <= limit - margin)
        for vals, limit in zip((xs, ys), size)
    ]
    if any(p[k] not in axis for k, axis in enumerate(axes) for p in (start, end)):
        raise ValueError("not enough space at canvas edge")
    if len(axes[0]) * len(axes[1]) > 85000:
        raise ValueError("too many channels; specify the route manually")
    offsets = [{v: i for i, v in enumerate(axis)} for axis in axes]
    state = (start, outward)
    cost = {state: 0}
    previous = {state: None}
    queue = [(0, 0, state)]
    best = math.inf
    goal = None
    while queue:
        lower, g, v = heapq.heappop(queue)
        if lower >= best:
            break
        if cost[v] != g:
            continue
        p, prev = v
        if p == end and prev != tuple(-t for t in inward):
            score = g + penalty * (prev != inward)
            if score < best:
                best, goal = score, v
            continue
        for direction in NORMAL.values():
            k = int(direction[0] == 0)
            if direction[k] == -prev[k]:
                continue
            idx = offsets[k][p[k]] + direction[k]
            if not 0 <= idx < len(axes[k]):
                continue
            q = list(p)
            q[k] = axes[k][idx]
            q = tuple(q)
            alt = g + abs(p[k] - q[k]) + penalty * (prev != direction)
            w = (q, direction)
            if alt >= cost.get(w, math.inf) or any(through(p, q, r) for r in obstacles):
                continue
            previous[w] = v
            cost[w] = alt
            dist = sum(abs(x - y) for x, y in zip(q, end))
            heapq.heappush(queue, (alt + dist, alt, w))
    if goal is None:
        raise ValueError("no safe route; free a wider channel or supply measured points")
    result = []
    while goal:
        result.append(goal[0])
        goal = previous[goal]
    return result[::-1]


def detour(plan, auto, faces):
    """Reserve retained segments first. Never replace user-provided paths."""
    if not auto:
        return
    edges = plan["edges"]
    nodes = {n["id"]: n["box"] for n in plan["nodes"]}
    locked = plan.get("protected", []) + [n["box"] for n in plan.get("labels", [])]
    gap = plan.get("clearance", 4)
    if not 0 <= gap <= max(plan["size"]):
        raise ValueError("invalid clearance")
    fixed = [i for i in range(len(edges)) if i not in auto]

    def plan_one(i, used):
        edge = edges[i]
        head = edge["head_px"]
        width = edge["width"]
        if not 0 < width <= head / 2:
            raise ValueError("check width and head_px")
        margin = math.ceil(max(width / 2 + 3, head * 0.45 + 1)) + gap
        common = [pad(r, margin) for r in locked]
        for j, points in used.items():
            old = edges[j]
            reserve = max(old.get("width", width) / 2, old.get("head_px", head) * 0.45)
            common.extend(keep_clear(points, margin + reserve))
        ports = [tuple(p) for p in edge["points"]]
        dirs = [NORMAL[faces[(i, k)]] for k in (0, 1)]
        # A clear, aligned connection has no bends, even in a short gap.
        a, b = ports
        aligned = (b[0] - a[0], b[1] - a[1])
        distance = math.dist(a, b)
        if (
            distance
            and all(abs(d * distance - s) < 1e-6 for d, s in zip(dirs[0], aligned))
            and dirs[0] == tuple(-d for d in dirs[1])
        ):
            avoid = common + [
                pad(r, margin)
                for name, r in nodes.items()
                if name not in [edge["from"], edge["to"]]
            ]
            if not any(through(a, b, r) for r in avoid):
                return [list(a), list(b)]
        stubs = []
        for point, normal, name, mark in zip(
            ports, dirs, (edge["from"], edge["to"]), edge["marks"]
        ):
            length = max(margin + 2, math.ceil(head * 1.5) if mark != "none" else 0)
            stub = tuple(x + d * length for x, d in zip(point, normal))
            block = common + [pad(r, margin) for other, r in nodes.items() if other != name]
            if any(through(point, stub, r) for r in block):
                raise ValueError(f"blocked port on {name}; change faces or space the nodes")
            stubs.append(stub)
        avoid = common + [pad(r, margin) for r in nodes.values()]
        mid = path_between(
            *stubs, dirs[0], tuple(-d for d in dirs[1]), plan["size"], margin, avoid, 2 * head
        )
        return straightened([a, *mid, b])

    by_span = sorted(auto, key=lambda i: math.dist(*edges[i]["points"]))
    attempts = dict.fromkeys(map(tuple, (by_span, by_span[::-1], sorted(auto))))
    for order in attempts:
        routed = {i: edges[i]["points"] for i in fixed}
        try:
            for i in order:
                routed[i] = plan_one(i, routed)
        except ValueError as exc:
            error = f"edge {i + 1}: {exc}"
            continue
        for i in auto:
            edges[i]["points"] = routed[i]
        return
    raise ValueError(error)
