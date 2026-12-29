"""Inspect visible endpoints or add explicitly authorised strokes on a model-edited plate."""

import argparse
import itertools
import json
import math
from pathlib import Path

from check_graph import read, scan
from PIL import Image, ImageColor, ImageDraw


def require(test, msg):
    if not test:
        raise ValueError(msg)


def ports(plan, tolerance):
    """Distribute unspecified ports along facing sides in the order of the opposite nodes."""
    nodes = {n["id"]: n["box"] for n in plan["nodes"]}
    require(len(nodes) == len(plan["nodes"]), "duplicate node")
    centers = {k: ((l + r) / 2, (t + b) / 2) for k, (l, t, r, b) in nodes.items()}
    slots = {}
    for j, e in enumerate(plan["edges"]):
        if "points" in e:
            continue
        require(e.get("draw", True), "trace the existing route for a retained stroke")
        require(e["from"] != e["to"], "draw self-loop with explicit points")
        e["points"] = [None, None]
        for side, here, there in [(0, e["from"], e["to"]), (1, e["to"], e["from"])]:
            x, y = centers[here]
            u, v = centers[there]
            vertical = plan["axis"] == "vertical"
            require((y != v if vertical else x != u), "same-layer edge needs explicit bends")
            face = ("b" if v > y else "t") if vertical else ("r" if u > x else "l")
            slots.setdefault((here, face), []).append((u if vertical else v, j, side))
    for (here, face), members in slots.items():
        l, t, r, b = nodes[here]
        for rank, (_, j, side) in enumerate(sorted(members), 1):
            k = rank / (len(members) + 1)
            p = (
                [l + (r - l) * k, t if face == "t" else b]
                if face in "bt"
                else [l if face == "l" else r, t + (b - t) * k]
            )
            edge = plan["edges"][j]
            # A perpendicular stop bar must not merge into the target border.
            if edge["marks"][side] == "bar":
                gap = min(tolerance, float(edge["width"]) * 1.5)
                require(
                    gap > float(edge["width"]) / 2 + 1, "insufficient clearance for a stop bar"
                )
                p[int(face in "tb")] += gap if face in "br" else -gap
            edge["points"][side] = [round(x, 4) for x in p]
    return plan


def stroke(draw, edge, scale, canvas):
    width = float(edge["width"])
    size = float(edge["head_px"])
    require(0 < width <= size / 2, "check line width and head length")
    color = ImageColor.getrgb(edge["color"])
    require(len(color) == 3, "use opaque RGB strokes")
    points = [(scale * x, scale * y) for x, y in edge["points"]]
    require(all(a != b for a, b in itertools.pairwise(points)), "remove repeated points")
    shifted = points.copy()
    heads = []
    for pos, step, mark in [(0, 1, edge["marks"][0]), (-1, -2, edge["marks"][1])]:
        require(mark in ("arrow", "bar", "none"), "unsupported marker, edit with model")
        if mark == "none":
            continue
        x, y = points[pos]
        u, v = points[step]
        length = math.hypot(u - x, v - y)
        a = size * scale
        require(length >= a * 1.35, "terminal segment too short")
        if len(points) == 2 and "none" not in edge["marks"]:
            require(length >= a * 2.7, "two terminal symbols too close")
        dx = (u - x) / length
        dy = (v - y) / length
        base = a if mark == "arrow" else 0
        wings = [
            (x + base * dx + n * a * 0.43 * dy, y + base * dy - n * a * 0.43 * dx)
            for n in (-1, 1)
        ]
        require(
            all(0 <= xx < canvas[0] and 0 <= yy < canvas[1] for xx, yy in wings),
            "clipped marker",
        )
        if mark == "arrow":
            shifted[pos] = (x + dx * a * 0.67, y + dy * a * 0.67)
            heads.append(("arrow", [(x, y), *wings]))
        else:
            heads.append(("bar", wings))
    w = max(1, round(width * scale))
    draw.line(shifted, fill=color, width=w, joint="curve")
    for style, shape in heads:
        if style == "arrow":
            draw.polygon(shape, fill=color)
        else:
            draw.line(shape, fill=color, width=w)


def finish(plate, ref, plan, folder):
    require(plan.get("allow_strokes") is True, "check editing permissions before using strokes")
    require(plan["axis"] in ("vertical", "horizontal"), "axis must be vertical or horizontal")
    require(tuple(plan["size"]) == plate.size, "plate dimensions differ")
    require(0 < plate.width * plate.height <= 24000000, "use a smaller working area")
    for edge in plan["edges"]:
        marks = edge.get("marks", [])
        require(len(marks) == 2, "specify both end markers")
        if edge["kind"] in ("flow", "activate", "inhibit", "undirected", "bidirectional"):
            expect = {
                "flow": ["none", "arrow"],
                "activate": ["none", "arrow"],
                "inhibit": ["none", "bar"],
                "undirected": ["none", "none"],
                "bidirectional": ["arrow", "arrow"],
            }
            require(marks == expect[edge["kind"]], "kind disagrees with marker placement")
    require(all("marks" in e for e in ref["edges"]), "enter the true terminal shapes first")
    ports(plan, ref.get("tolerance", max(3, min(plate.size) * 0.012)))
    audit = scan(ref, plan)
    folder.mkdir(parents=True, exist_ok=False)

    def store(name, x):
        (folder / name).write_text(json.dumps(x, ensure_ascii=False, indent=2), encoding="utf8")

    store("plan_check.json", audit)
    store("planned_paths.json", plan)
    require(
        not audit["issues"] and not audit["inspect"],
        "inspect plan_check.json and move conflicting paths",
    )
    scale = 3 if plate.width * plate.height < 6000000 else 2
    layer = Image.new("RGBA", (plate.width * scale, plate.height * scale))
    draw = ImageDraw.Draw(layer)
    for edge in plan["edges"]:
        if edge.get("draw", True):
            stroke(draw, edge, scale, layer.size)
    layer = layer.resize(plate.size, Image.Resampling.LANCZOS)
    alpha = layer.getchannel("A")
    require(alpha.getbbox(), "no strokes to add")
    locked = plan.get("protected", []) + [n["box"] for n in plan.get("labels", [])]
    for n in plan["nodes"]:
        x, y, u, v = n["box"]
        inset = (
            math.ceil(
                max([edge.get("width", 1) for edge in plan["edges"] if edge.get("draw", True)])
                / 2
            )
            + 3
        )
        if u - x > inset * 2 and v - y > inset * 2:
            locked.append([x + inset, y + inset, u - inset, v - inset])
    for rect in locked:
        x, y, u, v = rect
        require(
            0 <= x < u <= plate.width and 0 <= y < v <= plate.height, "invalid protected region"
        )
        require(
            not alpha.crop(
                (math.floor(x), math.floor(y), math.ceil(u), math.ceil(v))
            ).getbbox(),
            "stroke touches protected region; move it before export",
        )
    result = Image.alpha_composite(plate, layer)
    result.save(folder / "candidate.png")


def inspect(plate, observed, folder):
    require(tuple(observed["size"]) == plate.size, "wrong observation canvas")
    require(bool(observed["edges"]), "no edges to inspect")
    folder.mkdir(parents=True, exist_ok=False)
    for j, edge in enumerate(observed["edges"], 1):
        pts = edge["points"]
        require(len(pts) >= 2, "missing visible endpoints")
        for k, (x, y) in enumerate((pts[0], pts[-1])):
            require(0 <= x <= plate.width and 0 <= y <= plate.height, "endpoint clipped")
            radius = max(40, round(3 * edge.get("head_px", 0)))
            region = plate.crop(
                (
                    max(0, round(x - radius)),
                    max(0, round(y - radius)),
                    min(plate.width, round(x + radius)),
                    min(plate.height, round(y + radius)),
                )
            )
            region.resize((region.width * 3, region.height * 3), Image.Resampling.NEAREST).save(
                folder / f"edge-{j:03}-{('start', 'end')[k]}.png"
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=["finish", "inspect"])
    p.add_argument("image")
    p.add_argument("coordinates")
    p.add_argument("folder", type=Path)
    p.add_argument("--reference")
    a = p.parse_args()
    plate = Image.open(a.image).convert("RGBA")
    if a.operation == "finish":
        if not a.reference:
            p.error("finish requires --reference")
        finish(plate, read(a.reference), read(a.coordinates), a.folder)
    else:
        inspect(plate, read(a.coordinates), a.folder)
