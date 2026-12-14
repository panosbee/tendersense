"""📓 Auto-build Quartz vaults — για ΟΛΟΥΣ τους eligible (Enterprise/+/institution!).

Τρέχει νυχτερινά (cron 04:30): για κάθε χρήστη με Enterprise plan,
fundsense_beta (FundSense!) ή segment=institution → χτίζει το vault του
(Quartz site!) → /var/www/tendersense/vaults/<slug>/ → LIVE αυτόματα
(το nginx location /vault/ το σερβίρει!).

Pg:  python scripts/vault_build_all.py
"""
from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

QUARTZ = Path("/opt/quartz")
VAULTS = Path("/var/www/tendersense/vaults")


def slug_for(email: str, company: str) -> str:
    """Shared με core.obsidian_vault.vault_slug (consistency!)."""
    from backend.core.obsidian_vault import vault_slug

    return vault_slug(email, company)


async def main() -> None:
    from backend.core.obsidian_vault import build_vault
    from backend.db.mongo import get_db

    db = get_db()
    q = {
        "$or": [
            {"plan": "enterprise"},
            {"fundsense_beta": True},
            {"segment": "institution"},
        ],
        "is_active": {"$ne": False},
    }
    users = await db["users"].find(
        q, {"_id": 1, "email": 1, "company_name": 1}).to_list(50)
    print(f"eligible: {len(users)} users")

    built = 0
    for u in users:
        slug = slug_for(u.get("email"), u.get("company_name"))
        company = (u.get("company_name") or "").split("(")[0].strip()[:40]
        try:
            out = await build_vault(db, u)
            files = out.get("files") or {}
            if not files:
                print(f"  {slug}: 0 files — skip")
                continue
            content = QUARTZ / "content"
            if content.exists():
                shutil.rmtree(content)
            content.mkdir(parents=True)
            for path, text in files.items():
                p = content / path
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
            today = content / "00-Σήμερα.md"
            if today.exists():
                shutil.copy(today, content / "index.md")
            # per-user config (title + baseUrl!)
            cfg = QUARTZ / "quartz.config.yaml"
            s = cfg.read_text(encoding="utf-8")
            s = re.sub(r'pageTitle: ".*?"',
                       f'pageTitle: "TenderSense — {company}"', s, count=1)
            s = re.sub(r"baseUrl: tendersense\.gr/vault/\w+",
                       f"baseUrl: tendersense.gr/vault/{slug}", s, count=1)
            cfg.write_text(s, encoding="utf-8")
            # build!
            site = Path(f"/tmp/vsite_{slug}")
            if site.exists():
                shutil.rmtree(site)
            r = subprocess.run(
                ["npx", "quartz", "build", "-o", str(site)],
                cwd=str(QUARTZ), capture_output=True, text=True, timeout=420)
            if r.returncode != 0:
                print(f"  {slug}: BUILD FAIL — {r.stderr[-150:]}")
                continue
            dest = VAULTS / slug
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(site, dest)
            print(f"  ✓ {slug}: {len(files)} files → /vault/{slug}/")
            built += 1
        except Exception as exc:  # noqa: BLE001
            print(f"  {slug}: ERROR {exc}")

    subprocess.run(["chown", "-R", "www-data:www-data", str(VAULTS)])
    print(f"DONE — {built} vaults built")


if __name__ == "__main__":
    asyncio.run(main())
