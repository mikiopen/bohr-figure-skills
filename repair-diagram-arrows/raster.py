"""Read thickness along a traced path in a real raster. Heuristic, not OCR."""

import itertools
import math
from statistics import median

from PIL import ImageColor


def measure(image, edge):
    """Simple, opaque single-color strokes. Reject samples below usable resolution."""
    if edge.get("line", "solid") != "solid" or not all(
        k in edge for k in ("color", "width", "head_px", "marks")
    ):
        return {"review": ["manual inspection required for unsampled style"]}
    h, w = edge["head_px"], edge["width"]
    target = ImageColor.getrgb(edge["color"])
    slack = edge.get("color_slack", 75)
    if len(target) != 3 or not 0 <= slack <= 180 or not 1 <= w <= h / 2 or not 8 <= h <= 256:
        return {"review": ["insufficient resolution or unsupported style"]}
    pixels = image.load()
    path = edge["points"]

    def ink(x, y):
        x, y = round(x), round(y)
        if not (0 <= x < image.width and 0 <= y < image.height):
            return False
        color = pixels[x, y]
        return color[3] > 125 and max(abs(c - t) for c, t in zip(color, target)) <= slack

    def profile(p, q):
        length = math.dist(p, q)
        if length < 1:
            raise ValueError("remove subpixel or repeated segments")
        dx, dy = [(b - a) / length for a, b in zip(p, q)]

        def sample(t, r):
            return ink(p[0] + dx * t - dy * r, p[1] + dy * t + dx * r)

        return length, sample

    flags = []
    missing = longest = 0
    for a, b in itertools.pairwise(path):
        length, sample = profile(a, b)
        for d in range(math.ceil(length)):
            if any(sample(d, r) for r in (-1, 0, 1)):
                missing = 0
            else:
                missing += 1
                longest = max(longest, missing)
    if longest > max(3, w):
        flags.append("gap along trace or wrong color")
    tips = []
    for name, mark, line in zip(("start", "end"), edge["marks"], (path, path[::-1])):
        length, sample = profile(*line[:2])
        if length < h * 1.35 or h < 2.8 * w:
            tips.append({"shape": "unresolved"})
            flags.append(name + ": inspect short or broad terminal")
            continue
        radius = math.ceil(h * 0.62)

        def span(t):
            # Connected thickness nearest the path, excluding unrelated ink.
            hits = [r for r in range(-radius, radius + 1) if sample(t, r)]
            if not hits or min(map(abs, hits)) > 1:
                return 0
            runs = [
                list(r) for _, r in itertools.groupby(enumerate(hits), lambda v: v[1] - v[0])
            ]
            return len(min(runs, key=lambda run: min(abs(v) for i, v in run)))

        root = median(span(h * f) for f in (0.69, 0.77, 0.85, 0.91))
        early = median(span(h * f) for f in (0.2, 0.29, 0.38))
        end = max(span(i) for i in range(0, 1 + round(w / 2)))
        stem = median(span(h * f) for f in (1.1, 1.2, 1.3))
        continuous = sum(span(h * f / 10) > 0 for f in range(2, 11))
        if stem < max(1, w * 0.4) or stem > w * 1.8 + 1 or continuous < 7:
            shape = "unresolved"
        elif root >= max(stem + 1.5, h * 0.48) and root >= early + h * 0.13:
            shape = "arrow"
        # A long straight node border can have exactly the same color as a line.
        # A bar has two finite wings and stops well inside the search radius.
        elif (
            max(stem + 2, h * 0.55) <= end <= h * 1.12
            and root <= stem + 1.5
            and early <= stem + 1.5
        ):
            shape = "bar"
        elif max(root, early) <= stem + max(1.5, 0.13 * h) and (
            end > h * 1.12 or end < h * 0.55
        ):
            shape = "none"
        else:
            shape = "unresolved"
        tips.append(
            {"shape": shape, "expected_from_trace": mark, "widths_px": [end, early, root, stem]}
        )
        if shape != mark or shape == "unresolved":
            flags.append(f"{name}: inspect {shape} vs {mark}")
    return {"longest_gap_px": longest, "ends": tips, "review": flags}
