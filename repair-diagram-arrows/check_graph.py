"""Validate a transcription of an actual rendered graph against its required multigraph."""

import itertools
import json
import math
import sys
from collections import Counter
from pathlib import Path


def read(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def dist(p, r):
    x, y = p
    l, t, u, b = r
    return math.hypot(max(l - x, 0, x - u), max(t - y, 0, y - b))


def border(p, r):
    x, y = p
    l, t, u, b = r
    return dist(p, r) or min(x - l, u - x, y - t, b - y)


def through(p, q, rect):
    # Liang-Barsky clip against the actual rectangle including its boundary.
    lo, hi = 0.0, 1.0
    for v, w, a, b in zip(p, q, rect[:2], rect[2:]):
        if w == v:
            if not a <= v <= b:
                return False
        else:
            x, y = sorted(((a - v) / (w - v), (b - v) / (w - v)))
            lo = max(lo, x)
            hi = min(hi, y)
    return lo <= hi


def intersect(a, b, c, d):
    def cross(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return cross(a, b, c) * cross(a, b, d) < 0 and cross(c, d, a) * cross(c, d, b) < 0


def shared_length(a, b, c, d):
    """Length shared by two collinear segments, excluding point contacts."""
    u, v = b[0] - a[0], b[1] - a[1]
    n = math.hypot(u, v)
    if not n or any(abs(u * (p[1] - a[1]) - v * (p[0] - a[0])) > 1e-6 * n for p in (c, d)):
        return 0
    lo, hi = sorted(((x - a[0]) * u + (y - a[1]) * v) / n for x, y in (c, d))
    return max(0, min(n, hi) - max(0, lo))


def terminals(e):
    marks = e.get("marks")
    if (
        not isinstance(marks, list)
        or len(marks) != 2
        or any(not isinstance(m, str) or not m for m in marks)
    ):
        return ("unknown", "unknown")
    if e["kind"] in ("undirected", "bidirectional") and e["from"] > e["to"]:
        return tuple(reversed(marks))
    return tuple(marks)


def key(e):
    a, b = e["from"], e["to"]
    if e["kind"] in ("undirected", "bidirectional"):
        a, b = sorted((a, b))
    return (a, b, e["kind"], e.get("label", ""))


def edges(items):
    return Counter(key(e) for e in items)


def scan(ref, obs):
    w, h = obs["size"]
    if not all(math.isfinite(z) and z > 0 for z in (w, h)):
        raise ValueError("invalid canvas")
    tol = ref.get("tolerance", max(3, min(w, h) * 0.012))
    if not math.isfinite(tol) or tol < 0:
        raise ValueError("invalid tolerance")
    issues = []
    warnings = []
    kind = ref.get("layout", "any")
    if (
        (kind == "landscape" and w <= h)
        or (kind == "portrait" and h <= w)
        or (kind == "square" and w != h)
    ):
        issues.append("wrong canvas orientation")
    if "size" in ref and ref["size"] != obs["size"]:
        issues.append("wrong canvas size")

    def nodes(lst):
        return Counter((n["id"], n["label"]) for n in lst)

    ids = [n["id"] for n in ref["nodes"]]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate id in reference")
    for e in ref["edges"]:
        if e["from"] not in ids or e["to"] not in ids:
            raise ValueError("unknown reference endpoint")
    for label, a, b in [
        ("nodes", nodes(ref["nodes"]), nodes(obs["nodes"])),
        ("edges", edges(ref["edges"]), edges(obs["edges"])),
    ]:
        for diff, cat in [(a - b, "missing"), (b - a, "unexpected")]:
            for item, n in diff.items():
                issues.append([cat, label, list(item), n])
    boxes = {}
    for n in obs["nodes"]:
        name = n["id"]
        x, y, r, b = n["box"]
        if not (0 <= x < r <= w and 0 <= y < b <= h):
            issues.append(["node out of bounds", name])
        for prev, (l, t, u, v) in boxes.items():
            if max(l, x) < min(u, r) and max(t, y) < min(v, b):
                issues.append(["overlap", prev, name])
        boxes[name] = n["box"]
    centers = {k: ((x + u) / 2, (y + v) / 2) for k, (x, y, u, v) in boxes.items()}
    for a, relation, b in ref.get("order", []):
        axis = {"left": 0, "above": 1}[relation]
        if a not in centers or b not in centers or centers[a][axis] >= centers[b][axis]:
            issues.append(["layout order", a, relation, b])
    # Compare visible terminal shapes independently of the semantic relation.
    expected = Counter((key(e), terminals(e)) for e in ref["edges"] if "marks" in e)
    visible = Counter((key(e), terminals(e)) for e in obs["edges"])
    for (sig, tips), n in (expected - visible).items():
        issues.append(["wrong or unverified terminal shapes", sig, tips, n])
    # A dashed line can carry a different meaning. Match the combination,
    # including the terminals, even for otherwise identical parallel edges.
    styled = Counter(
        (key(e), terminals(e), e["line"]) for e in ref["edges"] if "line" in e and "marks" in e
    )
    actual = Counter((key(e), terminals(e), e.get("line")) for e in obs["edges"])
    for (sig, tips, style), count in (styled - actual).items():
        issues.append(["wrong or missing line style", sig, tips, style, count])
    line_only = Counter((key(e), e["line"]) for e in ref["edges"] if "line" in e)
    seen_lines = Counter((key(e), e.get("line")) for e in obs["edges"])
    for (sig, style), count in (line_only - seen_lines).items():
        issues.append(["line style count", sig, style, count])

    def degree(edges, node):
        d = {"in": 0, "out": 0, "two_way": 0, "undirected": 0}
        for e in edges:
            if node not in (e["from"], e["to"]):
                continue
            if e["kind"] == "undirected":
                d["undirected"] += 1
            elif e["kind"] == "bidirectional":
                d["two_way"] += 1
                d["in"] += 1
                d["out"] += 1
            else:
                d["in"] += int(node == e["to"])
                d["out"] += int(node == e["from"])
        return d

    ports = {}
    segments = []
    balance = {}
    for name in ids:
        d = degree(ref["edges"], name)
        v = degree(obs["edges"], name)
        balance[name] = {"expected": d, "observed": v}
        if d != v:
            issues.append(["wrong incoming or outgoing count", name, d, v])
    for j, e in enumerate(obs["edges"], 1):
        a, b = e["from"], e["to"]
        if a not in boxes or b not in boxes:
            issues.append(["orphan edge", j])
            continue
        line = e["points"]
        if len(line) < 2 or any(not (0 <= x <= w and 0 <= y <= h) for x, y in line):
            issues.append(["missing or invalid path", j])
            continue
        if not any(p != q for p, q in itertools.pairwise(line)):
            issues.append(["empty path", j])
            continue
        if "marks" in e and any(t.lower() in ("?", "unknown", "unclear") for t in terminals(e)):
            issues.append(["unresolved terminal", j])
        for point, name in [(line[0], a), (line[-1], b)]:
            if border(point, boxes[name]) > tol:
                issues.append(["detached endpoint", j, name])
            for k, p in ports.setdefault(name, []):
                if math.dist(point, p) < ref.get("port_gap", max(3, tol)):
                    warnings.append(["crowded ports", name, k, j])
            ports[name].append((j, point))
        for z, (p, q) in enumerate(itertools.pairwise(line)):
            if p == q:
                warnings.append(["zero length segment", j])
                continue
            for name, r in boxes.items():
                if (name == a and z == 0) or (name == b and z == len(line) - 2):
                    # A segment that crosses its own node from the far side is also wrong.
                    l, t, u, v = r
                    inset = min(tol + 0.01, (u - l) / 3, (v - t) / 3)
                    if through(p, q, [l + inset, t + inset, u - inset, v - inset]):
                        issues.append(["route through own endpoint", j, name])
                    continue
                if through(p, q, r):
                    issues.append(["node obstructed", j, name])
            for k, r, s in segments:
                if intersect(p, q, r, s):
                    warnings.append(["crossing", k, j])
                elif shared_length(p, q, r, s) > 1:
                    warnings.append(["shared stroke", k, j])
                elif k != j and any(
                    through(u, v, [*tip, *tip])
                    for u, v, tip in ((p, q, r), (p, q, s), (r, s, p), (r, s, q))
                ):
                    warnings.append(["touching routes", k, j])
            segments.append((j, p, q))
    label_boxes = []
    for n in obs.get("labels", []):
        x, y, r, b = n["box"]
        if not 0 <= x < r <= w or not 0 <= y < b <= h:
            issues.append(["label clipped", n["text"]])
        for k, (l, t, u, v) in boxes.items():
            if max(l, x) < min(u, r) and max(t, y) < min(v, b):
                issues.append(["label covers node", n["text"], k])
        for j, p, q in segments:
            if through(p, q, n["box"]):
                warnings.append(["label over route", n["text"], j])
        for text, (l, t, u, v) in label_boxes:
            if max(l, x) < min(u, r) and max(t, y) < min(v, b):
                issues.append(["labels overlap", text, n["text"]])
        label_boxes.append((n["text"], n["box"]))
    if ref.get("check_label_boxes") and Counter(
        e["label"] for e in ref["edges"] if e.get("label")
    ) != Counter(s["text"] for s in obs.get("labels", [])):
        issues.append(["edge label boxes do not match"])
    return {
        "nodes": len(boxes),
        "edges": len(obs["edges"]),
        "issues": issues,
        "inspect": warnings,
        "degrees": balance,
        "needs_visual_review": bool(warnings or issues),
        "transcription_matches": not issues,
        "scope": "Only the supplied transcription was tested. Inspect arrowheads, intersections and text against the raster.",
    }


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("check_graph.py reference.json observed.json audit.json")
    audit = scan(read(sys.argv[1]), read(sys.argv[2]))
    Path(sys.argv[3]).write_text(
        json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf8"
    )
    sys.exit(0 if audit["transcription_matches"] else 2)
