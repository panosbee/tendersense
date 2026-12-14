"""Post-deploy verification (Φ0–Φ2) — API + UI smoke με token demo χρήστη.

Τρέχει ΜΕΤΑ το deploy/restart, πάνω στον production server:
    cd /var/www/tendersense && .venv/bin/python -m scripts.verify_phase2

Ελέγχει:
- Νέα APIs: capabilities, φίλτρα opportunities/matches, today, partner-suggestions
- Νέα UI: /capabilities, /projects, φίλτρα στο /opportunities, /today
- Μηδέν JS console errors στις νέες σελίδες
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

BASE = "http://127.0.0.1:8300"
EMAIL = "demo@novaict.gr"

passed: list[str] = []
failed: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    if condition:
        passed.append(label)
        print(f"  ✓ {label}")
    else:
        failed.append(label)
        print(f"  ✗ {label} {detail}")


def mint_token() -> str:
    import pymongo

    from backend.security import create_access_token

    env = {}
    with open("/var/www/tendersense/.env", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    uri = next(v for k, v in env.items() if "MONGO" in k.upper() and v)
    doc = pymongo.MongoClient(uri)["tendersense"].users.find_one({"email": EMAIL}, {"_id": 1})
    if not doc:
        raise SystemExit(f"user {EMAIL} not found")
    token, _ = create_access_token(str(doc["_id"]))
    return token


def api_checks(token: str) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=BASE, headers=headers, timeout=30) as c:
        r = c.get("/api/health")
        check("health", r.status_code == 200)

        r = c.get("/api/capabilities")
        check("GET /api/capabilities", r.status_code == 200 and "services" in r.json(), f"-> {r.status_code}")

        r = c.get("/api/capabilities/partner-suggestions")
        check("GET partner-suggestions", r.status_code == 200 and "items" in r.json(), f"-> {r.status_code}")

        r = c.get("/api/opportunities", params={"limit": 5, "sort": "value"})
        check("opportunities sort=value", r.status_code == 200 and "items" in r.json(), f"-> {r.status_code}")

        r = c.get("/api/opportunities", params={"region": "Κρήτη", "limit": 50})
        ok = r.status_code == 200
        if ok:
            items = r.json().get("items") or []
            bad = [i for i in items if (i.get("tender_region") or "") != "Κρήτη"]
            ok = not bad
        check("opportunities region filter", ok, f"-> {r.status_code}")

        r = c.get("/api/opportunities", params={"product_kind": "service", "limit": 50})
        ok = r.status_code == 200
        if ok:
            bad = [i for i in (r.json().get("items") or []) if (i.get("product_kind") or "product") != "service"]
            ok = not bad
        check("opportunities product_kind=service", ok, f"-> {r.status_code}")

        r = c.get("/api/opportunities", params={
            "cpv_prefix": "72", "value_min": 1000, "deadline_days": 730, "limit": 20,
        })
        check("opportunities cpv/value/deadline filters", r.status_code == 200, f"-> {r.status_code}")

        r = c.get("/api/matches", params={"product_kind": "service", "limit": 20})
        check("matches product_kind=service", r.status_code == 200, f"-> {r.status_code}")

        r = c.get("/api/today")
        ok = r.status_code == 200 and "services" in (r.json() or {}) and "capabilities" in (r.json() or {})
        check("today services+capabilities keys", ok, f"-> {r.status_code}")


def ui_checks(token: str) -> None:
    from playwright.sync_api import sync_playwright

    pages = [
        ("/capabilities", "#qual-tender"),
        ("/projects", "#prj-stats"),
        ("/opportunities", "input[placeholder*='Φορέας']"),
        ("/today", "#today-greeting"),
    ]
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        for path, selector in pages:
            errors: list[str] = []
            ctx = browser.new_context()
            ctx.add_init_script("localStorage.setItem('ts_token', %r)" % token)
            page = ctx.new_page()
            page.on("console", lambda msg, errs=errors: errs.append(msg.text) if msg.type == "error" else None)
            page.goto(BASE + path, wait_until="domcontentloaded")
            try:
                page.wait_for_selector(selector, timeout=15000)
                found = True
            except Exception:
                found = False
            page.wait_for_timeout(1500)
            check(f"UI {path} selector {selector}", found)
            check(f"UI {path} 0 console errors", len(errors) == 0, f"errors={errors[:2]}")
            ctx.close()
        browser.close()


def main() -> int:
    print("== API checks ==")
    token = mint_token()
    api_checks(token)
    print("== UI checks ==")
    ui_checks(token)
    print()
    print(f"PASS: {len(passed)}  FAIL: {len(failed)}")
    if failed:
        print("ΑΠΟΤΥΧΙΕΣ:")
        for f in failed:
            print(" -", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
