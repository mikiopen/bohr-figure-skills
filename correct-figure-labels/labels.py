"""Exact labels on a model-cleaned plate. Boxes are integer, right/bottom exclusive."""

import argparse
import hashlib
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageFont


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


def languages(lang):
    keys = {
        "zh": ["zh"],
        "en": ["en"],
        "zh-en": ["zh", "en"],
        "en-zh": ["en", "zh"],
        "exact": ["text"],
    }
    check(lang in keys, "unknown output language")
    return keys[lang]


def paragraphs(item, lang):
    vals = [item[k] for k in languages(lang)]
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


def layout(texts, item, fonts, px):
    x, y, u, v = item["box"]
    pad = int(item.get("pad", 3))
    if pad < 0:
        raise ValueError("negative padding")
    w = u - x - 2 * pad
    h = v - y - 2 * pad
    if w <= 0 or h <= 0:
        return
    lines = []
    for t, font in zip(texts, fonts, strict=True):
        for para in t.split("\n"):
            part = wrap(para, font, w, item.get("keep_together", []))
            if not part:
                return
            lines.extend((line, font) for line in part)
    gap = item.get("gap_px", max(2, round(px * 0.23)))
    check(type(gap) == int and gap >= 0, "invalid vertical line gap")
    bounds = [font.getbbox(t) for t, font in lines]
    height = sum(b - t for l, t, r, b in bounds) + gap * (len(lines) - 1)
    if height > h:
        return
    y0 = y + pad + (h - height) // 2
    placed = []
    for (t, font), (l, a, r, b) in zip(lines, bounds):
        x0 = (
            x
            + pad
            + round(
                (w - (r - l))
                * {"left": 0, "center": 0.5, "right": 1}[item.get("align", "center")]
            )
        )
        placed.append((t, x0 - l, y0 - a, [x0, y0, x0 + r - l, y0 + b - a], font))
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


def binary(path, size):
    with Image.open(path) as mask:
        check(
            mask.size == size and mask.mode in ("L", "1"), "mask needs aligned grayscale pixels"
        )
        plane = mask.convert("L")
        check(not any(plane.histogram()[1:255]), "mask must be binary (0 or 255)")
        check(plane.getbbox(), "empty mask")
        return plane


def fit(item, texts, fonts, size, locked):
    """Choose the least displacement that keeps the *actual* glyph ink off protected pixels."""
    lines = layout(texts, item, fonts, size)
    if not lines:
        return
    x, y, r, b = item["box"]
    pad = int(item.get("pad", 3))
    bound = (
        min(t[3][0] for t in lines),
        min(t[3][1] for t in lines),
        max(t[3][2] for t in lines),
        max(t[3][3] for t in lines),
    )
    ink = Image.new("L", (bound[2] - bound[0], bound[3] - bound[1]), 0)
    draw = ImageDraw.Draw(ink)
    for s, u, v, _, f in lines:
        draw.text((u - bound[0], v - bound[1]), s, font=f, fill=255)
    if not ink.getbbox():
        return
    move = item.get("max_move", 0)
    check(type(move) == int and 0 <= move <= 48, "max_move must be 0..48 pixels")
    left = max(-move, x + pad - bound[0])
    right = min(move, r - pad - bound[2])
    top = max(-move, y + pad - bound[1])
    bottom = min(move, b - pad - bound[3])
    offsets = (
        (dx, dy)
        for dy in range(top, bottom + 1)
        for dx in range(left, right + 1)
        if dx * dx + dy * dy <= move**2
    )
    # Reuse the same text raster for all offsets at this size.
    for dx, dy in sorted(offsets, key=lambda p: (p[0] ** 2 + p[1] ** 2, abs(p[0]))):
        area = (bound[0] + dx, bound[1] + dy, bound[2] + dx, bound[3] + dy)
        if locked is not None and ImageChops.multiply(locked.crop(area), ink).getbbox():
            continue
        shifted = [
            (s, [a + dx, c + dy, d + dx, e + dy], f) for s, _, _, (a, c, d, e), f in lines
        ]
        return shifted, area, ink, [dx, dy]


def render_group(style, items, group, lang, guard):
    lo, hi = style["min_px"], style["max_px"]
    check(1 <= lo <= hi <= 2048, "font size range")
    strings = [paragraphs(z, lang) for z in items]
    for size in range(hi, lo - 1, -1):
        fonts = [
            ImageFont.truetype(
                style.get(k + "_font") or style["font"],
                size,
                index=style.get(k + "_index", style.get("index", 0)),
            )
            for k in languages(lang)
        ]
        if size == hi:
            for i, f in enumerate(fonts):
                check_font(f, [s[i] for s in strings])
        layouts = []
        for z, texts in zip(items, strings):
            result = fit(z, texts, fonts, size, guard)
            if not result:
                break
            layouts.append(result)
        else:
            return size, fonts, layouts
    raise ValueError(
        f"{group}: no shared readable size clear of protected ink; adjust safe boxes or breaks"
    )


def run(src, plate, plan, out):
    cfg = json.loads(Path(plan).read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    base = Image.open(src).convert("RGBA")
    clean = Image.open(plate).convert("RGBA")
    check(base.size == clean.size, "align model plate to source dimensions before use")
    labels = cfg["labels"]
    lang = cfg["language"]
    languages(lang)
    check(labels and len({z["id"] for z in labels}) == len(labels), "empty or duplicate id")
    busy = [box(b, base.size) for b in cfg.get("protected", [])]
    mask = Image.new("L", base.size, 0)
    inputs = [Path(src), Path(plate), Path(plan)]

    def optional_mask(name):
        if name in cfg:
            path = Path(plan).parent / cfg[name]
            inputs.append(path)
            return binary(path, base.size)

    locked = optional_mask("preserve_mask")
    erase = optional_mask("erase_mask")
    guard = locked
    if locked is not None:
        clearance = cfg.get("guard_px", 1)
        check(type(clearance) == int and 0 <= clearance <= 8, "guard_px must be 0..8")
        if clearance:
            guard = locked.filter(ImageFilter.MaxFilter(1 + 2 * clearance))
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
        check(
            all(type(z.get(k, False)) == bool for k in ("delete", "use_model")),
            "actions must be boolean",
        )
        if z.get("delete") is True:
            check(
                not z.get("use_model") and not any(z.get(k) for k in ("text", "zh", "en")),
                "deletion must have no replacement text",
            )
        elif not z.get("use_model", False):
            groups.setdefault(z.get("style", "body"), []).append(z)
        else:
            check(z["use_model"] is True, "use_model must be a boolean")

    if erase is not None:
        check(
            not ImageChops.subtract(erase, mask).getbbox(),
            "erase mask outside the allowed boxes",
        )
        mask = erase
    if locked is not None:
        mask = ImageChops.subtract(mask, locked)
    result = Image.composite(clean, base, mask)
    for z in labels:
        b = z["box"]
        if z.get("delete") or z.get("use_model"):
            delete = z.get("delete") is True
            check(
                ink_delta(base.crop(b), result.crop(b)) > 0,
                f"{z['id']}: "
                + ("deletion" if delete else "model edit")
                + " has no visible effect",
            )
            audit.append(
                {
                    "id": z["id"],
                    "box": b,
                    "requested": [] if delete else paragraphs(z, lang),
                    "lines": [],
                    "method": "delete" if delete else "model",
                    "review": "check actual image, background and scientific notation",
                }
            )

    for group, items in groups.items():
        style = cfg["styles"][group]
        size, fonts, layouts = render_group(style, items, group, lang, guard)
        for z, (lines, area, ink, shift) in zip(items, layouts, strict=True):
            minimum = z.get("min_delta", style.get("min_delta", 1))
            check(type(minimum) == int and 1 <= minimum <= 255, "min_delta must be 1..255")
            color = ImageColor.getrgb(z.get("color", style.get("color", "#14273C")))
            check(len(color) == 3, "use opaque text colors")
            before = result.crop(area)
            text_layer = Image.new("RGBA", ink.size, color)
            text_layer.putalpha(ink)
            after = Image.alpha_composite(before, text_layer)
            result.paste(after, area)
            ink_mask = ink.point(lambda p: 255 if p else 0)
            mask.paste(255, area, ink_mask)
            deltas = []
            for _, (x, y, u, v), _ in lines:
                rect = (x - area[0], y - area[1], u - area[0], v - area[1])
                strength = ink_delta(before.crop(rect), after.crop(rect))
                check(strength >= minimum, f"{z['id']}: invisible or insufficient contrast")
                deltas.append(strength)
            expected = paragraphs(z, lang)

            def compact(s):
                return re.sub(r"[ \n]", "", s)

            check(
                compact("".join(expected)) == compact("".join(a[0] for a in lines)),
                "glyph sequence changed",
            )
            audit.append(
                {
                    "id": z["id"],
                    "box": z["box"],
                    "requested": expected,
                    "method": "typeset",
                    "font": fonts[0].getname(),
                    "fonts": [f.getname() for f in fonts],
                    "px": size,
                    "shift": shift,
                    "peak_deltas": deltas,
                    "lines": [{"text": t, "ink": b, "font": f.getname()} for t, b, f in lines],
                    "review": "needs visual verification",
                }
            )

    altered = Image.new("L", base.size, 0)
    for band in ImageChops.difference(result, base).split():
        altered = ImageChops.lighter(altered, band)
    check(
        not ImageChops.subtract(altered, mask).getbbox(),
        "pixel changed outside permitted patch or ink",
    )
    if locked is not None:
        check(not ImageChops.multiply(altered, locked).getbbox(), "protected pixel changed")
    for row in audit:
        changes = altered.crop(row["box"])
        row["changed_pixels"] = changes.width * changes.height - changes.histogram()[0]
        check(
            ink_delta(base.crop(row["box"]), result.crop(row["box"])) > 0,
            f"{row['id']}: unchanged target",
        )
    dest = Path(out)
    check(
        all(
            (dest / f).resolve() != p.resolve()
            for p in inputs
            for f in ("labeled.png", "layout.json")
        ),
        "refuse to overwrite input",
    )
    dest.mkdir(parents=True, exist_ok=True)
    result.save(dest / "labeled.png")
    seq = {z["id"]: i for i, z in enumerate(labels)}
    audit.sort(key=lambda row: seq[row["id"]])
    manifest = {
        "language": lang,
        "outside_changes": 0,
        "protected_pixels": locked.histogram()[255] if locked is not None else 0,
        "labels": audit,
        "figure_sha256": file_hash(dest / "labeled.png"),
        "source_sha256": file_hash(src),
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


def inspect(src, figure, plan, folder):
    """Read-only before/after comparison, also useful for model-only candidates."""
    info = json.loads(Path(plan).read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    base = Image.open(src).convert("RGBA")
    final = Image.open(figure).convert("RGBA")
    check(base.size == final.size, "cannot compare different canvases")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    allowed = Image.new("L", base.size, 0)
    changed = Image.new("L", base.size, 0)
    for band in ImageChops.difference(base, final).split():
        changed = ImageChops.lighter(changed, band)

    def count(m):
        return m.width * m.height - m.histogram()[0]

    def clip(v, a, b):
        return max(a, min(b, v))

    rows = []
    ids = set()
    for i, z in enumerate(info["labels"], 1):
        check(
            isinstance(z["id"], str) and z["id"].strip() and z["id"] not in ids,
            "bad or duplicate id",
        )
        ids.add(z["id"])
        rect = box(z["box"], base.size)
        check(not allowed.crop(rect).getbbox(), "overlapping edit boxes")
        allowed.paste(255, rect)
        rect_pad = tuple(
            clip(c + d, 0, n) for c, d, n in zip(rect, (-10, -10, 10, 10), base.size * 2)
        )
        for name, img in [("after", final), ("before", base)]:
            piece = img.crop(rect_pad)
            scale = 3 if piece.width * piece.height < 1500000 else 1
            piece.resize(
                (piece.width * scale, piece.height * scale), Image.Resampling.NEAREST
            ).save(folder / f"{i:03}-{name}.png")
        rows.append(
            {
                "id": z["id"],
                "box": rect,
                "requested": [] if z.get("delete") is True else paragraphs(z, info["language"]),
                "changed_pixels": count(changed.crop(rect)),
                "visible_delta": ink_delta(base.crop(rect), final.crop(rect)),
            }
        )
    check(rows, "empty plan")
    locks = Image.new("L", base.size, 0)
    if info.get("preserve_mask"):
        locks = binary(Path(plan).parent / info["preserve_mask"], base.size)
    for r in info.get("protected", []):
        locks.paste(255, box(r, base.size))
    outside = ImageChops.subtract(changed, allowed)
    protected = ImageChops.multiply(changed, locks)
    data = {
        "source_sha256": file_hash(src),
        "figure_sha256": file_hash(figure),
        "language": info["language"],
        "labels": rows,
        "outside_changes": count(outside),
        "outside_bounds": outside.getbbox(),
        "protected_changes": count(protected),
        "unchanged": [z["id"] for z in rows if not z["visible_delta"]],
    }
    (folder / "inspect.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return data


def review(layout_file, observation_file, image=None, report=None):
    meta = json.loads(
        Path(layout_file).read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys
    )
    check(
        not meta["outside_changes"]
        and not meta.get("protected_changes")
        and not meta.get("unchanged"),
        "inspect unchanged targets or unauthorized changes before review",
    )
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

    if sys.argv[1:2] == ["inspect"]:
        p = argparse.ArgumentParser(
            description="Generate separate before/after crops and count edits"
        )
        for k in ("source", "figure", "plan", "folder"):
            p.add_argument(k)
        a = p.parse_args(sys.argv[2:])
        data = inspect(a.source, a.figure, a.plan, a.folder)
        print(
            json.dumps(
                {k: data[k] for k in ("outside_changes", "protected_changes", "unchanged")},
                ensure_ascii=False,
            )
        )
        sys.exit(
            2
            if data["outside_changes"] or data["protected_changes"] or data["unchanged"]
            else 0
        )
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
