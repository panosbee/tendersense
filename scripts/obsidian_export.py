"""📓 Obsidian Export (CLI) — thin wrapper του core (obsidian_vault.py!).

Χρήση:
    python scripts/obsidian_export.py --email demo@novaict.gr --out ./vault-nova --zip
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def main() -> None:
    ap = argparse.ArgumentParser(description="TenderSense → Obsidian vault")
    ap.add_argument("--email", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--zip", action="store_true")
    args = ap.parse_args()

    from backend.core.obsidian_vault import build_vault  # noqa: E402
    from backend.db.mongo import get_db  # noqa: E402

    db = get_db()
    user = await db["users"].find_one(
        {"email": args.email},
        {"_id": 1, "company_name": 1, "email": 1})
    if not user:
        print(f"Δεν βρέθηκε χρήστης: {args.email}")
        return

    out = await build_vault(db, user)
    out_dir = Path(args.out or f"vault_{args.email.split('@')[0]}")
    out_dir.mkdir(parents=True, exist_ok=True)
    for path, content in (out.get("files") or {}).items():
        p = out_dir / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    print({"ok": True, "company": out.get("company"),
           **out.get("stats", {}), "dir": str(out_dir)})

    if args.zip:
        zpath = Path(str(out_dir) + ".zip")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for f in out_dir.rglob("*.md"):
                z.write(f, f.relative_to(out_dir.parent))
        print(f"ZIP: {zpath}")


if __name__ == "__main__":
    asyncio.run(main())
