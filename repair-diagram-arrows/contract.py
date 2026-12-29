"""Check case-specific output files. Optionally assemble an index from required paths."""

import argparse
import hashlib
import json
from pathlib import Path


def read(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def path_contract(con):
    return (
        bool(con)
        and isinstance(con, dict)
        and all(
            isinstance(d, dict) and d.get("type") == "path" and isinstance(d.get("value"), str)
            for d in con.values()
        )
    )


def validate(case_file, result_file, files, assemble=False):
    case = read(case_file)
    con = case.get("output_contract")
    if assemble:
        if not path_contract(con) or "case_id" not in case:
            raise ValueError("not a simple path contract")
        if Path(result_file).exists():
            raise FileExistsError("do not overwrite a prior result")
        result = {"case_id": case["case_id"]}
        result.update({key: d["value"] for key, d in con.items() if d.get("required", True)})
    else:
        result = read(result_file)
    errors = []
    notes = []
    files = list(files)
    if not isinstance(result, dict):
        raise TypeError("result.json must be an object")
    if (
        "case_id" not in case
        or "case_id" not in result
        or type(result["case_id"]) is not type(case["case_id"])
        or result.get("case_id") != case["case_id"]
    ):
        errors.append("case_id mismatch or missing")
    if path_contract(con):
        for field, spec in con.items():
            if not spec.get("required", True) and field not in result:
                continue
            if result.get(field) != spec["value"]:
                errors.append("wrong or missing path: " + field)
            files.append(spec["value"])
    elif isinstance(con, dict):
        required = con.get("required", con.get("required_fields"))
        if isinstance(required, list) and all(isinstance(k, str) for k in required):
            for field in required:
                if field not in result:
                    errors.append("missing " + field)
        else:
            notes.append("read the case's actual field list manually")
        if con.get("type") == "object" and isinstance(con.get("properties"), dict):
            try:
                from jsonschema import Draft202012Validator
            except ImportError:
                notes.append("no jsonschema; review nested fields manually")
            else:
                # Use only local primitive constraints. No remote references.
                if '"$ref"' in json.dumps(con):
                    notes.append("schema with references requires manual review")
                else:
                    for e in Draft202012Validator(con).iter_errors(result):
                        errors.append(e.message)
    else:
        notes.append("check output_contract manually, no object schema supplied")
    out = Path(result_file).resolve().parent
    verified = {}
    for name in dict.fromkeys(files):
        p = (out / name).resolve()
        if out not in p.parents or not p.is_file() or not p.stat().st_size:
            errors.append("missing, unsafe or empty file " + name)
            continue
        verified[name] = p
        if p.suffix.lower() in [".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif"]:
            try:
                from PIL import Image

                with Image.open(p) as img:
                    img.load()
                    if p.suffix.lower() == ".png" and img.format != "PNG":
                        errors.append("not actually a PNG: " + name)
                    if not img.convert("RGBA").getchannel("A").getbbox():
                        errors.append("fully transparent image: " + name)
                    notes.append(f"{name}: {img.format} {img.width}x{img.height}")
            except ImportError:
                notes.append("Pillow unavailable; view manually " + name)
            except OSError:
                errors.append("unreadable image " + name)
        elif p.suffix.lower() == ".json":
            content = read(p)
            if not content or (isinstance(content, str) and not content.strip()):
                errors.append("empty JSON content: " + name)
        elif (
            p.suffix.lower() in (".md", ".txt")
            and not p.read_text(encoding="utf-8-sig").strip()
        ):
            errors.append("blank text: " + name)
    if not errors and path_contract(con) and "figure" in con:
        figure = verified.get(result.get("figure"))
        if figure is not None:
            if "comparison" in con and "comparison" in result:
                other = verified.get(result["comparison"])
                if other is not None and other.read_bytes() == figure.read_bytes():
                    errors.append("comparison is identical to the finished figure")
            if "labels_check" in con and "labels_check" in result:
                detail = read(verified[result["labels_check"]])
                if (
                    isinstance(detail, dict)
                    and "figure_sha256" in detail
                    and detail["figure_sha256"]
                    != hashlib.sha256(figure.read_bytes()).hexdigest()
                ):
                    errors.append("review points to a different image")
    if not files:
        notes.append("no associated files checked")
    if assemble and not errors:
        with Path(result_file).open("x", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    return {
        "errors": errors,
        "notes": notes,
        "scope": "Structural checks only. Verify case requirements, semantics and actual images separately.",
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--assemble",
        action="store_true",
        help="index existing required files for a simple path contract",
    )
    p.add_argument("case")
    p.add_argument("result")
    p.add_argument("files", nargs="*")
    a = p.parse_args()
    z = validate(a.case, a.result, a.files, a.assemble)
    print(json.dumps(z, ensure_ascii=False, indent=2))
    raise SystemExit(2 if z["errors"] else 0)
