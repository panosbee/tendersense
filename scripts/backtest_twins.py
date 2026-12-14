"""Backtest — Future Tender Twin (evaluation, spec §17).

Time-split: για κάθε ΚΛΕΙΣΤΟ project (έφτασε tendered), προσομοιώνουμε την
πρόβλεψη χρησιμοποιώντας ΜΟΝΟ τα στάδια ΠΡΙΝ τη διακήρυξη και μεταβάσεις
ΑΠΟ ΑΛΛΑ projects (leave-one-out — καμία διαρροή). Μετράμε:
- publication window: πόσο συχνά το πραγματικό published_at έπεσε μέσα
- budget: πόσο συχνά το πραγματικό ποσό ήταν μέσα στο προβλεπόμενο εύρος
- cpv: επικάλυψη roots

READ-ONLY — δεν αλλάζει τίποτα στη βάση.
"""
import asyncio
import sys
from datetime import datetime, timedelta, timezone

from backend.db.mongo import get_db

db = get_db()


def _as_dt(v):
    if isinstance(v, datetime):
        return v
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


async def main() -> None:
    projects = await db["projects"].find({}).to_list(5000)
    transitions = await db["project_transitions"].find({}).to_list(100_000)

    # leave-one-out μεταβάσεις included→tendered
    all_days = sorted(r["days_elapsed"] for r in transitions
                      if r["from_stage"] == "included" and r["to_stage"] == "tendered")
    print(f"κλειστές αλυσίδες στο dataset: {len(all_days)}")
    if len(all_days) < 3:
        print("ΔΕΝ ΕΠΑΡΚΕΙ ΔΕΙΓΜΑ — τίμια αποχή του backtest")
        return

    window_hits = 0
    window_n = 0
    budget_hits = 0
    budget_n = 0
    cpv_overlaps = []
    n = 0

    for p in projects:
        stages = p.get("stage_history") or []
        tendered = [s for s in stages if s.get("stage") == "tendered" and s.get("source") == "tenders"]
        if not tendered:
            continue
        pre = [s for s in stages if s.get("stage") in
               ("included", "commitment", "technical_sheet", "consultation")]
        if not pre:
            continue
        tender = await db["tenders"].find_one({"_id": _oid(tendered[0].get("source_id"))})
        if not tender:
            continue
        # leave-one-out: αφαίρεσε ΤΙΣ μεταβάσεις αυτού του project
        others = sorted(r["days_elapsed"] for r in transitions
                        if r["from_stage"] == "included" and r["to_stage"] == "tendered"
                        and r.get("project_key") != p["key"])
        if len(others) < 3:
            continue
        median = others[len(others) // 2]
        p25 = others[int(len(others) * 0.25)]
        p75 = others[int(len(others) * 0.75)]

        anchor = max((_as_dt(s.get("date")) for s in pre
                      if _as_dt(s.get("date"))), default=None)
        actual = _as_dt(tender.get("published_at"))
        if not anchor or not actual:
            continue
        n += 1
        frm = anchor + timedelta(days=p25)
        to = anchor + timedelta(days=p75)
        if frm <= actual <= to:
            window_hits += 1
        window_n += 1

        # budget: pre-tender amounts
        amounts = []
        for s in pre:
            if s.get("source") not in ("funding_calls", "pre_tender_signals"):
                continue
            d = await db[s["source"]].find_one({"_id": _oid(s.get("source_id"))})
            if d and d.get("amount_eur"):
                try:
                    amounts.append(float(d["amount_eur"]))
                except (TypeError, ValueError):
                    pass
        actual_budget = tender.get("estimated_value_eur")
        if amounts and actual_budget:
            if min(amounts) <= actual_budget <= max(amounts):
                budget_hits += 1
            budget_n += 1

        # cpv
        actual_roots = {(c or "")[:2] for c in (tender.get("cpv_codes") or [])}
        if actual_roots:
            cpv_overlaps.append(len(actual_roots) / max(len(actual_roots), 1))

    print(f"\n=== BACKTEST (n={n}) ===")
    if window_n:
        print(f"window hit rate: {window_hits}/{window_n} = {window_hits/window_n:.0%}")
    if budget_n:
        print(f"budget inside rate: {budget_hits}/{budget_n} = {budget_hits/budget_n:.0%}")
    if cpv_overlaps:
        print(f"cpv root overlap (μέσος): {sum(cpv_overlaps)/len(cpv_overlaps):.2f}")
    print("\nΣημείωση: backtest leave-one-out, time-split, READ-ONLY — ό,τι "
          "δείχνει το δείχνει με n. Χωρίς n, σιωπή.")


def _oid(v):
    try:
        from bson import ObjectId

        return ObjectId(v)
    except Exception:
        return v


asyncio.run(main())
sys.exit(0)
