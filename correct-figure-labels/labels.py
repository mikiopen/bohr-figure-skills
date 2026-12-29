"""Exact labels on a model-cleaned plate. Boxes are integer, right/bottom exclusive."""

import argparse
import hashlib
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def box(b, size):
    check(len(b) == 4 and all(type(x) == int for x in b), f"bad rectangle {b}")
    x, y, u, v = b
    check(0 <= x < u <= size[0] and 0 <= y < v <= size[1], f"outside canvas {b}")
    return tuple(b)


def overlap(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def paragraphs(item, lang):
    keys = {
        "zh": ["zh"],
        "en": ["en"],
        "zh-en": ["zh", "en"],
        "en-zh": ["en", "zh"],
        "exact": ["text"],
    }
    vals = [item[k] for k in keys[lang]]
    check(
        all(isinstance(t, str) and t.strip() and "\t" not in t for t in vals),
        "empty label or tab",
    )
    return vals


def breakable(s, i):
    if i == len(s):
        return True
    x, y = s[i - 1], s[i]
    if x in "\u00a0\u202f\u200d\u2060" or y in "\u00a0\u202f\u200d\u2060\ufe0f":
        return False
    if y in "⁰¹⁴⁵⁶⁷⁸⁹₊₋₌⁼°℃‰" or x in "≈≤≥<>=÷":
        return False
    if x == " ":
        # Do not strand an inequality, an uncertainty, or a unit on its own line.
        left = s[:i].rstrip(" ")
        right = s[i:].lstrip(" ")
        operators = "±∓×÷≤≥≈≠<>＝=−+*/·"
        if not left or not right or left[-1] in operators or right[0] in operators:
            return False
        if left[-1].isnumeric() and (
            right[0].isascii() and right[0].isalpha() or right[0] in "%µμ°℃‰ΩÅ"
        ):
            return False
    if unicodedata.combining(y) or y in "，。；：、）】！？”’)]%,.;:⁻⁺²³₀₁₂₃₄₅₆₇₈₉":
        return False
    if x in "（【“‘([±−-×/·" or y in "±×/·":
        return False
    if x == " ":
        return not re.search(r"\d[ ]+$", s[:i]) or not re.match(r"[%µμ°A-Za-z]", s[i:])
    return (ord(x) >= 0x3000 or ord(y) >= 0x3000) and not y.isspace()


def wrap(s, font, width, keep=()):
    # Prefer few breaks, then balance the line lengths. Keep the original strings for audit.
    locked = set()
    for token in keep:
        check(
            isinstance(token, str) and token and "\n" not in token,
            "invalid keep_together entry",
        )
        for m in re.finditer(re.escape(token), s):
            locked.update(range(m.start() + 1, m.end()))

    @lru_cache(None)
    def best(i):
        if i >= len(s):
            return 0, []
        ans = None
        for j in range(i + 1, len(s) + 1):
            if j in locked or not breakable(s, j):
                continue
            line = s[i:j].strip(" ")
            if not line:
                continue
            l, _t, r, _b = font.getbbox(line)
            if r - l > width:
                break
            tail = best(j)
            if tail is not None:
                cost = tail[0] + 1 + ((width - r + l) / width) ** 2
                if ans is None or cost < ans[0]:
                    ans = cost, [line] + tail[1]
        return ans

    z = best(0)
    return z[1] if z else None


def layout(texts, item, font, px):
    x, y, u, v = item["box"]
    pad = int(item.get("pad", 3))
    if pad < 0:
        raise ValueError("negative padding")
    w = u - x - 2 * pad
    h = v - y - 2 * pad
    if w <= 0 or h <= 0:
        return
    lines = []
    for t in texts:
        for para in t.split("\n"):
            part = wrap(para, font, w, item.get("keep_together", []))
            if not part:
                return
            lines.extend(part)
    gap = max(2, round(px * 0.23))
    bounds = [font.getbbox(t) for t in lines]
    height = sum(b - t for l, t, r, b in bounds) + gap * (len(lines) - 1)
    if height > h:
        return
    y0 = y + pad + (h - height) // 2
    placed = []
    for t, (l, a, r, b) in zip(lines, bounds):
        x0 = (
            x
            + pad
            + round(
                (w - (r - l))
                * {"left": 0, "center": 0.5, "right": 1}[item.get("align", "center")]
            )
        )
        placed.append((t, x0 - l, y0 - a, [x0, y0, x0 + r - l, y0 + b - a]))
        y0 += b - a + gap
    return placed


def check_font(font, strings):
    def shape(ch):
        mask = font.getmask(ch, mode="L")
        return mask.size, bytes(mask)

    missing = shape("\U0010ffff")
    for ch in set("".join(strings)):
        if not ch.isspace():
            pix = shape(ch)
            check(
                pix != missing and any(pix[1]),
                f"missing glyph {ch!r} U+{ord(ch):04X}; choose a font with full coverage",
            )


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ink_delta(a, b):
    """Largest actual visible channel change over light and black backing."""
    values = []
    for color in ("white", "black"):
        bg = Image.new("RGBA", a.size, color)
        diff = ImageChops.difference(Image.alpha_composite(bg, a), Image.alpha_composite(bg, b))
        values.append(max(high for low, high in diff.getextrema()[:3]))
    return max(values)


def run(src, plate, plan, out):
    cfg = json.loads(Path(plan).read_text(encoding="utf-8-sig"))
    base = Image.open(src).convert("RGBA")
    clean = Image.open(plate).convert("RGBA")
    check(base.size == clean.size, "align model plate to source dimensions before use")
    labels = cfg["labels"]
    lang = cfg["language"]
    check(labels and len({z["id"] for z in labels}) == len(labels), "empty or duplicate id")
    busy = [box(b, base.size) for b in cfg.get("protected", [])]
    mask = Image.new("L", base.size, 0)
    groups = {}
    audit = []
    for z in labels:
        check(isinstance(z["id"], str) and z["id"].strip(), "use unique nonempty string IDs")
        b = box(z["box"], base.size)
        check(
            not any(overlap(b, r) for r in busy),
            f"{z['id']} conflicts with another or protected box",
        )
        busy.append(b)
        mask.paste(255, b)
        if z.get("delete") is True:
            check(
                not any(z.get(k) for k in ("text", "zh", "en")),
                "deletion must have no replacement text",
            )
            check(ink_delta(base.crop(b), clean.crop(b)) > 0, "deletion has no visible effect")
            audit.append(
                {
                    "id": z["id"],
                    "box": z["box"],
                    "requested": [],
                    "lines": [],
                    "review": "verify removal and background continuity",
                }
            )
        else:
            groups.setdefault(z.get("style", "body"), []).append(z)
    result = Image.composite(clean, base, mask)
    canvas = ImageDraw.Draw(result)
    for group, items in groups.items():
        style = cfg["styles"][group]
        lo, hi = style["min_px"], style["max_px"]
        check(1 <= lo <= hi <= 2048, "font size range")
        for size in range(hi, lo - 1, -1):
            font = ImageFont.truetype(style["font"], size, index=style.get("index", 0))
            layouts = [layout(paragraphs(z, lang), z, font, size) for z in items]
            if all(layouts):
                break
        else:
            raise ValueError(
                f"{group}: no shared readable size; widen a safe box or change line breaks"
            )
        check_font(font, [t for z in items for t in paragraphs(z, lang)])
        for z, lines in zip(items, layouts):
            ink = []
            minimum = z.get("min_delta", style.get("min_delta", 1))
            check(type(minimum) == int and 1 <= minimum <= 255, "min_delta must be 1..255")
            for text, x, y, b in lines:
                background = result.crop(b)
                canvas.text(
                    (x, y), text, font=font, fill=z.get("color", style.get("color", "#14273C"))
                )
                strength = ink_delta(background, result.crop(b))
                check(strength >= minimum, f"{z['id']}: invisible or insufficient contrast")
                ink.append(strength)
            expected = paragraphs(z, lang)
            compact = lambda s: re.sub(r"[ \n]", "", s)
            check(
                compact("".join(expected)) == compact("".join(a[0] for a in lines)),
                "glyph sequence changed",
            )
            audit.append(
                {
                    "id": z["id"],
                    "box": z["box"],
                    "requested": expected,
                    "font": font.getname(),
                    "px": size,
                    "peak_deltas": ink,
                    "lines": [{"text": t, "ink": b} for t, _, _, b in lines],
                    "review": "needs visual verification",
                }
            )
    diff = ImageChops.difference(result, base)
    for band in diff.split():
        check(
            not ImageChops.multiply(band, ImageChops.invert(mask)).getbbox(),
            "pixel changed outside allowed rectangles",
        )
    dest = Path(out)
    dest.mkdir(parents=True, exist_ok=True)
    check(
        all(
            (dest / f).resolve() != Path(p).resolve()
            for p in (src, plate, plan)
            for f in ("labeled.png", "layout.json")
        ),
        "refuse to overwrite input",
    )
    result.save(dest / "labeled.png")
    seq = {z["id"]: i for i, z in enumerate(labels)}
    audit.sort(key=lambda row: seq[row["id"]])
    manifest = {
        "language": lang,
        "outside_changes": 0,
        "labels": audit,
        "figure_sha256": file_hash(dest / "labeled.png"),
    }
    (dest / "layout.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def unique_keys(pairs):
    result = {}
    for k, v in pairs:
        check(k not in result, "duplicate transcription key " + k)
        result[k] = v
    return result


def review(layout_file, observation_file, image=None, report=None):
    meta = json.loads(Path(layout_file).read_text(encoding="utf-8-sig"))
    rows = meta["labels"]
    read = json.loads(
        Path(observation_file).read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys
    )
    if image:
        check(
            file_hash(image) == meta["figure_sha256"],
            "figure changed after layout; read the final figure again",
        )
    check(not report or image, "report requires --image with the actual final PNG")
    check(rows and len({r["id"] for r in rows}) == len(rows), "ambiguous layout IDs")
    check(set(read) == {r["id"] for r in rows}, "read-back ID set differs from the plan")
    failed = []
    checks = []
    for row in rows:
        actual = read[row["id"]]
        checks.append(
            {
                "id": row["id"],
                "box": row["box"],
                "action": "replace" if row["requested"] else "delete",
                "requested": row["requested"],
                "observed": actual,
                "agrees": actual == row["requested"],
            }
        )
        if actual != row["requested"]:
            failed.append({"id": row["id"], "expected": row["requested"], "observed": actual})
    if failed:
        raise ValueError("read-back mismatch " + json.dumps(failed, ensure_ascii=False))
    if report:
        data = {
            "figure_sha256": meta["figure_sha256"],
            "language": meta["language"],
            "labels": checks,
            "outside_changes": meta["outside_changes"],
            "scope": "Comparison with supplied transcription only. Visual quality requires separate review.",
        }
        with Path(report).open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    print(
        f"{len(rows)} transcriptions agree with their targets; check pixel-level legibility separately"
    )


if __name__ == "__main__":
    import sys

    if sys.argv[1:2] == ["review"]:
        p = argparse.ArgumentParser(
            description="Compare a fresh transcription to requested strings"
        )
        p.add_argument("layout")
        p.add_argument("observed")
        p.add_argument("--image")
        p.add_argument("--report")
        a = p.parse_args(sys.argv[2:])
        review(a.layout, a.observed, a.image, a.report)
        sys.exit(0)
    p = argparse.ArgumentParser(description=__doc__)
    for a in ["source", "clean_plate", "plan", "output"]:
        p.add_argument(a)
    a = p.parse_args()
    run(a.source, a.clean_plate, a.plan, a.output)
