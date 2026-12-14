"""Demo journey — ΟΛΟ το ταξίδι χρήστη από το 0, με έλεγχο κάθε σταδίου.

Τρέχει ως demo@novaict.gr — αναφέρει status + τυχόν τρύπες σε ροή/ειρμό.
"""
import asyncio
import sys

import httpx

BASE = "http://127.0.0.1:8300"


async def main():
    issues = []

    def report(stage, ok, detail=""):
        print(f"{'✅' if ok else '❌'} {stage}" + (f" — {detail}" if detail else ""))
        if not ok:
            issues.append(stage)

    async with httpx.AsyncClient(timeout=60, base_url=BASE) as c:
        # 1. login
        r = await c.post("/api/auth/login",
                         data={"username": "demo@novaict.gr", "password": "NovaDemo2026!"})
        report("login", r.status_code == 200, f"{r.status_code}")
        tok = r.json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}

        # 2. me
        r = await c.get("/api/auth/me", headers=h)
        me = r.json()
        report("me", r.status_code == 200 and me.get("email"),
               f"{me.get('email')} license={me.get('license_status')}")

        # 3. κατάλογος
        r = await c.get("/api/catalogs", headers=h)
        cats = r.json()
        n = len(cats) if isinstance(cats, list) else len(cats.get("products", []))
        report("κατάλογος", r.status_code == 200, f"{n} προϊόντα")

        # 4. profile
        r = await c.get("/api/catalogs/profile", headers=h)
        p = r.json().get("profile") or {}
        report("catalog profile", r.status_code == 200,
               f"roots={p.get('cpv_roots')} manual={p.get('manual_cpv_roots')}")

        # 5. matches
        r = await c.get("/api/matches?limit=5", headers=h)
        ms = r.json()
        items = ms.get("items") or ms.get("matches") or []
        report("matches", r.status_code == 200, f"{len(items)}")

        # 6. tenders λίστα
        r = await c.get("/api/tenders?limit=3", headers=h)
        ts = r.json()
        t_items = ts.get("items") or ts.get("tenders") or []
        report("tenders", r.status_code == 200, f"{len(t_items)}")
        tender_id = None
        if t_items:
            tender_id = t_items[0].get("id") or t_items[0].get("_id")

        # 7. tender detail
        if tender_id:
            r = await c.get(f"/api/tenders/{tender_id}", headers=h)
            report("tender detail", r.status_code == 200)

        # 8. opportunities
        r = await c.get("/api/opportunities?limit=5&min_score=0", headers=h)
        op = r.json()
        report("opportunities", r.status_code == 200, f"{len(op.get('items') or [])}")

        # 9. insights BI
        r = await c.get("/api/bi/recurring?limit=3", headers=h)
        report("BI recurring", r.status_code == 200)
        r = await c.get("/api/bi/payments?limit=3", headers=h)
        report("BI payments", r.status_code == 200)

        # 10. events (πράκτορας)
        r = await c.get("/api/agent/events?limit=5", headers=h)
        ev = r.json()
        report("πράκτορας events", r.status_code == 200,
               f"insights={len(ev.get('insights') or [])} events={len(ev.get('events') or [])}")

        # 11. radar
        r = await c.get("/api/agent/radar", headers=h)
        rd = r.json()
        report("radar", r.status_code == 200,
               f"ted={len(rd.get('ted') or [])} delib={len(rd.get('deliberations') or [])} twins={len(rd.get('twins') or [])} projects={len(rd.get('projects') or [])}")

        # 12. twins
        r = await c.get("/api/agent/twins?limit=5", headers=h)
        tw = r.json()
        report("twins", r.status_code == 200, f"{tw.get('total')}")

        # 13. supplier profile (declared)
        r = await c.get("/api/agent/supplier-profile", headers=h)
        sp = r.json()
        report("supplier profile", r.status_code == 200,
               f"vat={'✓' if sp.get('vat_number') else '—'} wins={sp.get('declared_wins')} bids={sp.get('declared_bids')} max={sp.get('max_contract_eur')}")

        # 14. project graph
        r = await c.get("/api/agent/projects?limit=3", headers=h)
        pg = r.json()
        report("γράφος", r.status_code == 200, f"{pg.get('total')}")

        # 15. funding
        r = await c.get("/api/awards/funding-calls?limit=3", headers=h)
        report("funding calls", r.status_code == 200)

        # 16. win plans
        r = await c.get("/api/agent/win-plans", headers=h)
        report("win plans", r.status_code == 200)

        # 17. guide
        r = await c.get("/guide.md")
        report("manual", r.status_code == 200, f"{len(r.text)} chars")

        # 18. settings notifications
        r = await c.get("/api/settings/notifications", headers=h)
        report("settings", r.status_code == 200)

        # 19. σελίδες HTML
        for page in ("/", "/login", "/app", "/matches", "/tenders", "/opportunities",
                     "/insights", "/command", "/radar", "/settings", "/awards",
                     "/knowledge", "/admin", "/guide"):
            r = await c.get(page)
            if r.status_code != 200:
                report(f"page {page}", False, f"{r.status_code}")

    print(f"\nΣΥΝΟΛΟ: {len(issues)} προβλήματα")
    for i in issues:
        print("  -", i)


asyncio.run(main())
sys.exit(0)
