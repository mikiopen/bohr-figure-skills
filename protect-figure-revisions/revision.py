"""Constrain a generated edit to an approved mask and record the parent/version lineage."""

import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def frame(p):
    return Image.open(p).convert("RGBA")


def raster(shape, size, root):
    if isinstance(shape, str):
        im = Image.open(root / shape).convert("L")
        require(im.size == size, "mask size mismatch")
        return im.point(lambda x: 255 if x >= 128 else 0)
    mask = Image.new("L", size)
    for region in shape:
        if isinstance(region, dict):
            pts = region["polygon"]
            require(
                len(pts) >= 3 and all(0 <= x < size[0] and 0 <= y < size[1] for x, y in pts),
                "bad polygon",
            )
            ImageDraw.Draw(mask).polygon([tuple(p) for p in pts], fill=255)
        else:
            x, y, u, v = region
            require(0 <= x < u <= size[0] and 0 <= y < v <= size[1], "bad box")
            mask.paste(255, (x, y, u, v))
    return mask


def changed(a, b):
    channels = ImageChops.difference(a, b).split()
    delta = channels[0]
    for band in channels[1:]:
        delta = ImageChops.lighter(delta, band)
    return delta.point(lambda p: 255 if p else 0)


def count(mask):
    return mask.histogram()[255]


def visible_difference(a, b):
    # Ignore invisible changes in RGB below fully transparent pixels.
    bg = Image.new("RGBA", a.size, (255, 255, 255, 255))
    visible = changed(Image.alpha_composite(bg, a), Image.alpha_composite(bg, b))
    opacity = changed(a.getchannel("A"), b.getchannel("A"))
    return ImageChops.lighter(visible, opacity)


def comparison(a, b):
    require(a.size == b.size, "comparison size mismatch")
    panel = Image.new("RGBA", (2 * a.width + 8, a.height), (220, 225, 230, 255))
    panel.paste(a, (0, 0))
    panel.paste(b, (a.width + 8, 0))
    return panel


def check_assets(root, v, r):
    f = root / v
    current = frame(f / "image.png")
    require(list(current.size) == r["size"], "size mismatch")
    if r["parent"] is None:
        require("source_sha256" in r and "parent_sha256" not in r, "invalid root")
        return
    parent = root / version(r["parent"]) / "image.png"
    require(digest(parent) == r["parent_sha256"], "parent file changed")
    before = frame(parent)
    require(digest(f / "editable.png") == r["mask_sha256"], "mask changed")
    allowed = Image.open(f / "editable.png").convert("L")
    require(current.size == before.size == allowed.size, "invalid mask or canvas dimensions")
    require(count(allowed) == r["editable_pixels"], "editable count mismatch")
    delta = changed(current, before)
    require(
        count(ImageChops.multiply(delta, ImageChops.invert(allowed))) == 0,
        "protected pixels changed",
    )
    require(
        r["changed_outside"] == 0 and count(delta) == r["changed_pixels"],
        "change count mismatch",
    )
    require(list(delta.getbbox() or ()) == r["bbox"], "difference bounds mismatch")
    require(digest(f / "changed.png") == r["delta_sha256"], "difference mask changed")
    require(
        not ImageChops.difference(delta, Image.open(f / "changed.png").convert("L")).getbbox(),
        "invalid difference mask",
    )
    require(digest(f / "before_after.png") == r["panel_sha256"], "comparison changed")
    require(
        not changed(comparison(before, current), frame(f / "before_after.png")).getbbox(),
        "wrong comparison parent",
    )
    require(
        count(visible_difference(before, current)) == r["visible_pixels"] > 0,
        "no visible change",
    )


def write(folder, d):
    (folder / "record.json").write_text(
        json.dumps(d, ensure_ascii=False, indent=2), encoding="utf8"
    )


def version(v):
    require(
        re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", v),
        "use a short alphanumeric version ID, - or _",
    )
    return v


def init(root, src, name):
    f = root / version(name)
    im = frame(src)
    f.mkdir(exist_ok=False, parents=True)
    im.save(f / "image.png")
    write(
        f,
        {
            "id": name,
            "parent": None,
            "origin": str(Path(src).name),
            "source_sha256": digest(src),
            "sha256": digest(f / "image.png"),
            "size": im.size,
            "verified": True,
        },
    )


def verify(root, v):
    seen = set()
    prev = None
    while v is not None:
        require(v not in seen, "cycle in version history")
        seen.add(v)
        f = root / version(v)
        r = load(f / "record.json")
        require(r["id"] == v and r["sha256"] == digest(f / "image.png"), f"{v}: file changed")
        if prev:
            require(prev["parent_sha256"] == r["sha256"], f"parent image changed at {v}")
        require(r["verified"] is True, f"{v}: review visual output before continuing")
        check_assets(root, v, r)
        prev = r
        v = r["parent"]
    require(seen, "missing version")


def apply(root, spec, candidate):
    cfg = load(spec)
    wd = Path(spec).resolve().parent
    name = version(cfg["id"])
    parent = version(cfg["parent"])
    f = root / name
    require(not f.exists(), "choose an unused revision name")
    verify(root, parent)
    basepath = root / parent / "image.png"
    record = load(root / parent / "record.json")
    if "parent_sha256" in cfg:
        require(
            cfg["parent_sha256"] == record["sha256"], "specified parent fingerprint differs"
        )
    if "source_sha256" in cfg:
        require(
            cfg["source_sha256"] == record.get("source_sha256"), "wrong supplied base version"
        )
    base = frame(basepath)
    new = frame(candidate)
    require(base.size == new.size, "unaligned proposal: register to parent before applying")
    target = raster(cfg["edit"], base.size, wd)
    keep = raster(cfg.get("protect", []), base.size, wd)
    allowed = ImageChops.subtract(target, keep)
    require(count(allowed) > 0, "target fully protected or empty")
    if not cfg.get("allow_entire_image", False):
        require(
            count(allowed) < base.width * base.height,
            "a local edit must leave a protected exterior",
        )
    strength = allowed
    feather = float(cfg.get("feather_px", 0))
    require(0 <= feather <= 32, "invalid inner feather width")
    if feather:
        # Blur inward only. No generated values may propagate across the hard boundary.
        strength = ImageChops.multiply(
            allowed, allowed.filter(ImageFilter.GaussianBlur(feather))
        )
    blended = Image.composite(new, base, strength)
    delta = changed(blended, base)
    outside = ImageChops.invert(allowed)
    spill = count(ImageChops.multiply(changed(new, base), outside))
    require(count(ImageChops.multiply(delta, outside)) == 0, "protected pixels changed")
    require(count(delta) > 0, "no change inside allowed region")
    visible = visible_difference(base, blended)
    require(count(visible) > 0, "no visible change in selected region")
    zones = {}
    for label, region in cfg.get("targets", {}).items():
        zone = raster(region, base.size, wd)
        zones[label] = count(ImageChops.multiply(zone, visible))
        require(zones[label] > 0, "missing target change: " + label)
    require(
        isinstance(cfg["request"], str) and cfg["request"].strip(),
        "describe the requested change",
    )
    f.mkdir()
    blended.save(f / "image.png")
    require(not changed(frame(f / "image.png"), blended).getbbox(), "lossy save")
    delta.save(f / "changed.png")
    allowed.save(f / "editable.png")
    panel = comparison(base, blended)
    panel.save(f / "before_after.png")
    write(
        f,
        {
            "id": name,
            "parent": parent,
            "request": cfg["request"],
            "parent_sha256": digest(basepath),
            "candidate_sha256": digest(candidate),
            "sha256": digest(f / "image.png"),
            "size": base.size,
            "mask_sha256": digest(f / "editable.png"),
            "editable_pixels": count(allowed),
            "changed_pixels": count(delta),
            "bbox": delta.getbbox(),
            "discarded_outside_pixels": spill,
            "visible_pixels": count(visible),
            "targets": zones,
            "delta_sha256": digest(f / "changed.png"),
            "panel_sha256": digest(f / "before_after.png"),
            "changed_outside": 0,
            "feather_px": feather,
            "verified": False,
        },
    )


def approve(root, v, note):
    f = root / version(v)
    r = load(f / "record.json")
    require(
        not r["verified"] and r["id"] == v and digest(f / "image.png") == r["sha256"],
        "not a fresh unchanged proposal",
    )
    require(note.strip(), "add actual review evidence")
    verify(root, r["parent"])
    require(
        r["parent_sha256"] == digest(root / r["parent"] / "image.png"), "parent digest mismatch"
    )
    require(digest(f / "editable.png") == r["mask_sha256"], "mask changed")
    check_assets(root, v, r)
    r.update(verified=True, review=note)
    write(f, r)


def compare(root, base, final, dest):
    """Compare to the named ancestor, which can precede the immediate parent."""
    verify(root, final)
    version(base)
    chain = []
    current = final
    while current != base:
        require(current is not None, "comparison base is not an ancestor")
        chain.append(current)
        current = load(root / current / "record.json")["parent"]
    require(chain, "identical version IDs")
    before = frame(root / base / "image.png")
    after = frame(root / final / "image.png")
    editable = Image.new("L", before.size, 0)
    for v in chain:
        editable = ImageChops.lighter(
            editable, Image.open(root / v / "editable.png").convert("L")
        )
    delta = changed(before, after)
    require(
        not ImageChops.multiply(delta, ImageChops.invert(editable)).getbbox(),
        "unexpected cumulative change",
    )
    out = Path(dest)
    out.mkdir(parents=True, exist_ok=False)
    comparison(before, after).save(out / "before_after.png")
    shutil.copyfile(root / final / "image.png", out / "figure.png")
    write(
        out,
        {
            "before": base,
            "after": final,
            "steps": chain[::-1],
            "changed_pixels": count(delta),
            "visible_pixels": count(visible_difference(before, after)),
            "changed_outside": 0,
            "before_sha256": digest(root / base / "image.png"),
            "after_sha256": digest(out / "figure.png"),
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    sub = parser.add_subparsers(dest="op", required=True)
    for name, fields in [
        ("init", ["image", "id"]),
        ("apply", ["plan", "candidate"]),
        ("approve", ["id", "note"]),
        ("check", ["id"]),
        ("compare", ["base", "final", "dest"]),
    ]:
        p = sub.add_parser(name)
        for field in fields:
            p.add_argument(field)
    a = parser.parse_args()
    if a.op == "init":
        init(a.root, a.image, a.id)
    if a.op == "apply":
        apply(a.root, a.plan, a.candidate)
    if a.op == "approve":
        approve(a.root, a.id, a.note)
    if a.op == "check":
        verify(a.root, a.id)
    if a.op == "compare":
        compare(a.root, a.base, a.final, a.dest)
