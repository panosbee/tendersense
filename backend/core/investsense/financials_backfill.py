"""📊 Financials Backfill — ΟΛΟΣ ο γράφος, incremental & production!

Κάθε run: τις επόμενες N εταιρείες (priorιty: decayed_eur desc — οι πιο
σημαντικές πρώτα) που ΔΕΝ έχουν financials doc και ΔΕΝ έχουν σημειωθεί ως
«χωρίς ισολογισμό» πρόσφατα. Cursor-based (resumable, χωρίς επαναλήψεις)·
όταν τελειώσει ο γύρος → reset (νέες εταιρείες / retry μετά από 90 ημέρες).

Throttle: το GEMI client έχει ήδη 7/min. Per-company timeout 150s.
Ο scheduler το τρέχει κάθε 30' — καλύπτει σιγά-σιγά ΟΛΟΝ τον γράφο.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

FINANCIALS = "invest_financials"
META = "invest_financials_meta"
CURSOR_ID = "cursor"
BATCH = 20
EXAMINE_MULT = 5
BUDGET_SEC = 1500.0  # internal budget < heavy-job timeout (1800s)
COMPANY_TIMEOUT_SEC = 150.0
RETRY_DAYS = 90
RETRY_DAYS_SOFT = 3  # download/timeout → σύντομη επανάληψη

_SOFT_STATUS = {"download_failed", "timeout", "error", "no_gemi"}
# © no_gemi σε soft retry: το «Δεν βρέθηκε» μπορεί να είναι 429 (rate limit)
# όταν έτρεξαν ΠΑΡΑΛΛΗΛΑ processes — ΠΟΤΕ 90 μέρες τιμωρία για αυτό!


async def _cursor(db: Any) -> dict[str, Any] | None:
    try:
        doc = await db[META].find_one({"_id": CURSOR_ID})
        return doc if doc else None
    except Exception:  # noqa: BLE001
        return None


async def _save_cursor(db: Any, doc: dict[str, Any] | None) -> None:
    try:
        if doc is None:
            await db[META].delete_one({"_id": CURSOR_ID})
        else:
            await db[META].update_one(
                {"_id": CURSOR_ID},
                {"$set": {**doc, "_id": CURSOR_ID}}, upsert=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("financials cursor save skipped: %s", exc)


async def _targets(
    db: Any, limit: int = BATCH,
) -> tuple[list[str], int, set[str]]:
    """Επόμενα ΑΦΜ + examined + afms με ΚΕΝΑ docs (χρειάζονται force!)."""
    now = datetime.now(timezone.utc)
    soft_cut = now - timedelta(days=RETRY_DAYS_SOFT)
    hard_cut = now - timedelta(days=RETRY_DAYS)
    done: set[str] = set()
    empty: set[str] = set()  # docs χωρίς revenue → force retry (BYTE case!)
    try:
        async for f in db[FINANCIALS].find(
                {}, {"afm": 1, "statements.income.revenue": 1}):
            afm = str(f.get("afm") or "")
            rev = (((f.get("statements") or {}).get("income") or {})
                   .get("revenue"))
            if not afm:
                continue
            if rev is not None:
                done.add(afm)
            else:
                empty.add(afm)
    except Exception:  # noqa: BLE001
        done = set()
    skip: set[str] = set()
    try:
        async for m in db[META].find(
                {"_id": {"$ne": CURSOR_ID}},
                {"afm": 1, "status": 1, "checked_at": 1}):
            afm = str(m.get("afm") or "")
            if not afm:
                continue
            status = str(m.get("status") or "")
            cut = soft_cut if status in _SOFT_STATUS else hard_cut
            ts = m.get("checked_at")
            if isinstance(ts, datetime):
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if ts > cut:
                    skip.add(afm)
            else:
                skip.add(afm)
    except Exception:  # noqa: BLE001
        pass

    cur = await _cursor(db)
    base_q: dict[str, Any] = {"vat": {"$regex": "^[0-9]{9}$"}}
    q = dict(base_q)
    if cur:
        q = {"$and": [base_q, {"$or": [
            {"decayed_eur": {"$lt": cur.get("decayed_eur") or 0}},
            {"decayed_eur": cur.get("decayed_eur") or 0,
             "vat": {"$gt": str(cur.get("vat") or "")}}]}]}
    examine = limit * EXAMINE_MULT
    rows: list[dict[str, Any]] = []
    try:
        async for c in db["market_companies"].find(
                q, {"vat": 1, "decayed_eur": 1},
        ).sort([("decayed_eur", -1), ("vat", 1)]).limit(examine):
            rows.append(c)
    except Exception as exc:  # noqa: BLE001
        logger.warning("financials targets skipped: %s", exc)
        return [], 0, set()

    picked: list[str] = []
    for c in rows:
        vat = str(c.get("vat") or "")
        if not vat or vat in done or vat in skip:
            continue
        picked.append(vat)
        if len(picked) >= limit:
            break
    # Cursor → τελευταίο ΕΞΕΤΑΣΘΕΝ (όχι μόνο picked) ώστε να προχωρά πάντα
    if rows:
        last = rows[-1]
        await _save_cursor(db, {
            "decayed_eur": float(last.get("decayed_eur") or 0.0),
            "vat": str(last.get("vat") or ""),
        })
    return picked, len(rows), empty


async def backfill_batch(db: Any, *, limit: int = BATCH) -> dict[str, Any]:
    """Ένα batch: extraction για τα επόμενα N ΑΦΜ (fail-safe παντού)."""
    import asyncio as _asyncio
    import time as _time

    from backend.core.investsense.financials import analyze_company_financials

    targets, examined, empty = await _targets(db, limit)
    stats = {"targets": len(targets), "ok": 0, "no_gemi": 0,
             "no_docs": 0, "failed": 0, "round_done": examined < limit * EXAMINE_MULT}
    now = datetime.now(timezone.utc)
    started = _time.monotonic()

    async def _meta(afm: str, status: str, reason: str = "") -> None:
        try:
            await db[META].update_one(
                {"afm": afm},
                {"$set": {"afm": afm, "status": status,
                          "reason": reason[:200], "checked_at": now}},
                upsert=True)
        except Exception:  # noqa: BLE001
            pass

    for afm in targets:
        if _time.monotonic() - started > BUDGET_SEC:
            stats["budget_stop"] = True
            break
        try:
            out = await _asyncio.wait_for(
                analyze_company_financials(db, afm, force=afm in empty),
                timeout=COMPANY_TIMEOUT_SEC)
        except _asyncio.TimeoutError:
            stats["failed"] += 1
            await _meta(afm, "timeout")
            continue
        except Exception as exc:  # noqa: BLE001
            stats["failed"] += 1
            await _meta(afm, "error", str(exc))
            logger.warning("financials backfill %s: %s", afm, exc)
            continue
        revenue = (((out.get("statements") or {}).get("income")
                    or {}).get("revenue"))
        if out.get("found") is False:
            stats["no_gemi"] += 1
            await _meta(afm, "no_gemi", out.get("reason") or "")
        elif out.get("has_financials") is False:
            stats["no_docs"] += 1
            await _meta(afm, "no_docs", out.get("reason") or "")
        elif revenue is None and not (out.get("computed") or 0):
            stats["failed"] += 1
            await _meta(afm, "not_financial", out.get("reason") or "")
        elif revenue is None:
            stats["failed"] += 1
            await _meta(afm, "extract_failed", out.get("reason") or "")
        else:
            stats["ok"] += 1
            await _meta(afm, "done")

    if stats["round_done"]:
        await _save_cursor(db, None)
        stats["reset"] = True
    return stats
