"""Parse the official EU CPV codelist (.gc XML) into JSON.

Source: https://github.com/OP-TED/eForms-SDK/blob/develop/codelists/cpv.gc

Produces JSON with shape compatible with scripts/load_cpv_taxonomy.py:
  [{"code": "33100000-1", "parent_code": "33000000-0",
    "description_el": "...", "description_en": "..."}, ...]

Usage:
    python scripts/parse_cpv_gc.py data/cpv_tmp/cpv.gc data/cpv.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET


GC_NS = "{http://docs.oasis-open.org/codelist/ns/genericode/1.0/}"


def parse(path: Path) -> list[dict]:
    tree = ET.parse(path)
    root = tree.getroot()
    out: list[dict] = []
    # Children don't carry the namespace prefix in this file (only root does).
    rows = root.find("SimpleCodeList")
    if rows is None:
        rows = root.find(f"{GC_NS}SimpleCodeList")
    if rows is None:
        raise SystemExit("No <SimpleCodeList> found")

    for row in rows.findall("Row") or rows.findall(f"{GC_NS}Row"):
        values: dict[str, str] = {}
        for v in list(row):
            col_ref = v.attrib.get("ColumnRef", "")
            simple = v.find("SimpleValue")
            if simple is None:
                simple = v.find(f"{GC_NS}SimpleValue")
            if simple is None:
                continue
            values[col_ref] = (simple.text or "").strip()

        code = values.get("code", "").strip()
        if not code:
            continue
        out.append({
            "code": code,
            "parent_code": values.get("parentCode", "").strip() or None,
            "description_el": values.get("ell_label", "").strip(),
            "description_en": values.get("eng_label", "").strip() or values.get("Name", "").strip(),
        })
    return out


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("Usage: parse_cpv_gc.py <cpv.gc> <output.json>")
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    items = parse(src)
    dst.write_text(json.dumps(items, ensure_ascii=False, indent=None), encoding="utf-8")
    print(f"Wrote {len(items)} CPV codes → {dst}")
    # quick sanity
    sample = next((x for x in items if x["code"] == "33100000-1"), None)
    if sample:
        print("Sample 33100000-1 (medical equipment):", sample)


if __name__ == "__main__":
    main()
