"""Ξεπάγωμα AI + ΠΛΗΡΕΣ catch-up — για όταν ανοίγει το AI (π.χ. Πέμπτη).

Χρήση στον server:
    cd /var/www/tendersense && .venv/bin/python scripts/thaw_ai.py

Τι κάνει:
  1. .env: LLM_PAUSED=false (και έλεγχος ότι γράφτηκε)
  2. systemctl restart tendersense + tendersense-scheduler
  3. REMATCH για κάθε χρήστη με ενεργή άδεια — καλύπτει το backlog των
     matches που δεν τρέξαν όσο το AI ήταν σε παύση (τα «changed tenders»
     μιας περιόδου ΔΕΝ ξαναπερνούν μόνα τους από τον matcher).
  4. Φρέσκο Market Pulse + Hypothesis (αν δεν έχει βγει σήμερα).
"""
from __future__ import annotations

import asyncio
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ENV = Path("/var/www/tendersense/.env")


def _unpause_env() -> None:
    t = ENV.read_text(encoding="utf-8")
    if "LLM_PAUSED=true" not in t:
        print("[env] LLM_PAUSED=true δεν βρέθηκε — έλεγξέ το χειροκίνητα")
        return
    t = t.replace("LLM_PAUSED=true", "LLM_PAUSED=false")
    ENV.write_text(t, encoding="utf-8")
    print("[env] LLM_PAUSED=false ✓")


def _restart() -> None:
    subprocess.run(["systemctl", "restart", "tendersense.service",
                    "tendersense-scheduler.service"], check=False)
    print("[svc] restart ✓")


async def _catch_up() -> None:
    from bson import ObjectId

    from backend.core.agent import predictions as pr
    from backend.core.agent.market_pulse import build_market_pulse_for_user
    from backend.core.matching import service as ms
    from backend.db.mongo import get_db

    db = get_db()
    now = datetime.now(timezone.utc)
    users = []
    async for u in db.users.find(
        {"license_status": "active",
         "$or": [{"license_expires_at": {"$gt": now}}, {"license_expires_at": None}]},
        {"_id": 1, "company_name": 1, "email": 1},
    ):
        users.append(u)

    # 1) REMATCH — το backlog των matches (χωρίς login gate: ρητό catch-up)
    for u in users:
        try:
            n_prod = await db.catalogs.count_documents(
                {"user_id": u["_id"], "active": True, "deleted_at": None})
            if n_prod == 0:
                print(f"[rematch] {u.get('email')}: χωρίς κατάλογο — skip")
                continue
            stats = await ms.rematch_user(u["_id"])
            print(f"[rematch] {u.get('email')}: {stats}")
        except Exception as exc:  # noqa: BLE001
            print(f"[rematch] {u.get('email')} FAILED: {exc}")

    # 2) Φρέσκοι πράκτορες — μόνο αν δεν υπάρχει σημερινό
    for u in users:
        try:
            ok = await build_market_pulse_for_user(u["_id"])
            print(f"[pulse] {u.get('email')}: {'νέο' if ok else 'υπάρχει σήμερα'}")
        except Exception as exc:  # noqa: BLE001
            print(f"[pulse] {u.get('email')} FAILED: {exc}")
    try:
        out = await pr.sweep_hypotheses()
        print(f"[hypotheses] {out}")
    except Exception as exc:  # noqa: BLE001
        print(f"[hypotheses] FAILED: {exc}")


if __name__ == "__main__":
    _unpause_env()
    _restart()
    # Δώσε στα services λίγα δευτερόλεπτα να σηκωθούν
    import time

    time.sleep(8)
    asyncio.run(_catch_up())
    print("=== THAW + CATCH-UP ΟΛΟΚΛΗΡΩΘΗΚΕ ===")
    sys.exit(0)
