"""📌 Πριν την κίνηση — events 3ημ ΧΩΡΙΣ ακόμα κίνηση τιμής (early warning!).

Deterministic: νέες συμβάσεις (material!), ειδήσεις που ΑΝΑΦΕΡΟΥΝ την
εταιρεία, κυρώσεις. Αν η μετοχή ΔΕΝ έχει ήδη κινηθεί (|z|<1.5) → warning
+ PREDICTION (prior ανά event kind) με horizon 10 ημέρες → Brier
accountability (xdart pattern — «απολογισμός, όχι μάντεμα!»).

Resolve: στο horizon, αν |z20|>=2 έστω ΜΙΑ μέρα του window → outcome 1.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

WARNINGS_COLLECTION = "market_early_warnings"
PREDICTIONS_COLLECTION = "market_move_predictions"
WINDOW_DAYS = 3
HORIZON_DAYS = 10
MOVED_Z = 1.5          # αν κινήθηκε ήδη → όχι early warning
RESOLVE_Z = 2.0        # ορισμός «κινήθηκε» για Brier
EVENT_PRIORS = {"contract": 0.35, "news": 0.30, "sanctions": 0.60}
MAX_WARNINGS = 12


def _fmt_eur(v: Any) -> str:
    try:
        return f"€{float(v):,.0f}"
    except (TypeError, ValueError):
        return "€—"


async def build_warnings(
    db: Any, *, days: int = WINDOW_DAYS,
) -> list[dict[str, Any]]:
    """Σάρωσε τις verified εισηγμένες για events χωρίς κίνηση τιμής."""
    from backend.core.market.explained import mentions_any
    from backend.core.market.prices import load_listing

    listing = load_listing()
    if not listing:
        return []
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    warnings: list[dict[str, Any]] = []

    for row in listing:
        vat = str(row.get("afm") or "")
        ticker = str(row.get("ticker") or "")
        if not vat:
            continue
        quote = await db["market_quotes"].find_one(
            {"afm": vat}, {"z20": 1, "pct_5d": 1, "last_close": 1})
        z = (quote or {}).get("z20")
        if z is not None and abs(float(z)) >= MOVED_Z:
            continue  # ήδη κινήθηκε → όχι early warning (τότε είναι explained!)

        mc = await db["market_companies"].find_one(
            {"vat": vat},
            {"name": 1, "aliases": 1, "decayed_eur": 1,
             "sanctions": 1})
        if not mc:
            continue

        events: list[dict[str, Any]] = []
        score = 0.0

        # 1) Νέες συμβάσεις (material!)
        try:
            contract_eur = 0.0
            contract_n = 0
            async for c in db["kimdis_contracts"].find(
                {"contract_signed_date": {"$gte": cutoff},
                 "contractors.vat_number": {
                     "$regex": __import__("re").escape(vat[-9:]) + "$"}},
                {"title": 1, "contract_budget": 1,
                 "total_cost_without_vat": 1, "contract_signed_date": 1},
            ).sort("contract_signed_date", -1).limit(5):
                val = (c.get("contract_budget")
                       or c.get("total_cost_without_vat") or 0)
                contract_eur += float(val or 0)
                contract_n += 1
                events.append({
                    "kind": "contract",
                    "text": (f"Σύμβαση {str(c.get('contract_signed_date'))[:10]}"
                             f": {str(c.get('title') or '')[:110]} "
                             f"({_fmt_eur(val)})"),
                    "url": None,
                })
            if contract_n:
                decayed = float(mc.get("decayed_eur") or 0)
                score += math.log10(max(contract_eur, 1.0))
                if decayed and contract_eur / decayed >= 0.05:
                    score += 1.0  # material: >=5% του decayed pipeline!
        except Exception as exc:  # noqa: BLE001
            logger.warning("early warning contracts skipped: %s", exc)

        # 2) Ειδήσεις 3ημ που αναφέρουν την εταιρεία
        try:
            names = [str(mc.get("name") or "")] + [
                str(a) for a in (mc.get("aliases") or [])][:4]
            names = [n for n in names if n]
            hits = 0
            async for s in db["invest_signals"].find(
                {"observed_at": {"$gte": cutoff}},
                {"title": 1, "authority": 1, "source_url": 1,
                 "observed_at": 1},
            ).sort("observed_at", -1).limit(800):
                text = (f"{s.get('title') or ''} "
                        f"{s.get('authority') or ''}")  # issuer στο authority!
                if not mentions_any(text, names):
                    continue
                events.append({
                    "kind": "news",
                    "text": (f"Είδηση {str(s.get('observed_at'))[:10]} "
                             f"({s.get('authority') or ''}): "
                             f"{text[:110]}"),
                    "url": s.get("source_url") or None,
                })
                hits += 1
                if hits >= 3:
                    break
            score += 0.5 * hits
        except Exception as exc:  # noqa: BLE001
            logger.warning("early warning news skipped: %s", exc)

        # 3) Κυρώσεις
        if (mc.get("sanctions") or {}).get("hit"):
            events.append({"kind": "sanctions",
                           "text": "⚠️ Αναφορά σε λίστα κυρώσεων.",
                           "url": None})
            score += 10.0

        if not events:
            continue
        kind = ("sanctions" if any(e["kind"] == "sanctions" for e in events)
                else ("contract" if any(e["kind"] == "contract"
                                        for e in events) else "news"))
        warnings.append({
            "vat": vat, "ticker": ticker,
            "display_ticker": row.get("display_ticker") or ticker,
            "name": mc.get("name"), "score": round(score, 2),
            "primary_kind": kind, "probability": EVENT_PRIORS[kind],
            "z20": z, "events": events[:4],
        })

    warnings.sort(key=lambda w: -w["score"])
    return warnings[:MAX_WARNINGS]


async def sweep_early_warnings(db: Any) -> dict[str, Any]:
    """Job 18:30: warnings ημέρας + PREDICTIONS (Brier accountability!)."""
    now = datetime.now(timezone.utc)
    day = now.strftime("%Y-%m-%d")
    items = await build_warnings(db)
    await db[WARNINGS_COLLECTION].update_one(
        {"date": day},
        {"$set": {"date": day, "items": items, "created_at": now}},
        upsert=True)
    made = 0
    for w in items:
        key = f"{w['vat']}:{w['primary_kind']}:{day}"
        try:
            res = await db[PREDICTIONS_COLLECTION].update_one(
                {"key": key},
                {"$setOnInsert": {
                    "key": key, "vat": w["vat"], "ticker": w["ticker"],
                    "name": w["name"], "event_kind": w["primary_kind"],
                    "probability": w["probability"],
                    "made_at": now,
                    "resolve_by": now + timedelta(days=HORIZON_DAYS),
                    "outcome": None, "brier": None, "resolved_at": None,
                }},
                upsert=True)
            if res.upserted_id:
                made += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("early warning prediction skipped: %s", exc)
    return {"date": day, "warnings": len(items), "predictions": made}


async def resolve_move_predictions(db: Any) -> dict[str, Any]:
    """Ληγμένες προβλέψεις → outcome (|z|>=2 σε 10ημ window;) + Brier."""
    from backend.core.market.prices import compute_metrics

    now = datetime.now(timezone.utc)
    stats = {"checked": 0, "resolved": 0, "hits": 0}
    async for p in db[PREDICTIONS_COLLECTION].find(
            {"outcome": None, "resolve_by": {"$lte": now}}).limit(100):
        stats["checked"] += 1
        outcome = 0
        try:
            bars = await db["market_price_bars"].find(
                {"ticker": p["ticker"]},
                {"date": 1, "close": 1, "_id": 0},
            ).sort("date", 1).to_list(200)
            made_day = str(p.get("made_at"))[:10]
            series: list[float] = []
            for b in bars:
                series.append(float(b["close"]))
                if len(series) < 22:
                    continue
                if str(b.get("date") or "")[:10] < made_day:
                    continue
                m = compute_metrics(series)
                if m and m.get("z20") is not None \
                        and abs(float(m["z20"])) >= RESOLVE_Z:
                    outcome = 1
                    break
        except Exception as exc:  # noqa: BLE001
            logger.warning("move resolve bars skipped: %s", exc)
        prob = float(p.get("probability") or 0.0)
        brier = round((prob - outcome) ** 2, 4)
        await db[PREDICTIONS_COLLECTION].update_one(
            {"_id": p["_id"]},
            {"$set": {"outcome": outcome, "brier": brier,
                      "resolved_at": now}})
        stats["resolved"] += 1
        stats["hits"] += outcome
    return stats


async def prediction_stats(db: Any) -> dict[str, Any]:
    """Brier + calibration ανά 20% bin (όπως risk_bayes — xdart pattern)."""
    preds: list[dict[str, Any]] = []
    async for p in db[PREDICTIONS_COLLECTION].find({}).sort(
            "made_at", -1).limit(200):
        preds.append({
            "key": p.get("key"), "ticker": p.get("ticker"),
            "name": p.get("name"), "event_kind": p.get("event_kind"),
            "probability": p.get("probability"),
            "outcome": p.get("outcome"), "brier": p.get("brier"),
            "made_at": str(p.get("made_at"))[:10],
            "resolved_at": str(p.get("resolved_at"))[:10]
            if p.get("resolved_at") else None,
        })
    resolved = [p for p in preds if p.get("outcome") is not None]
    mean_brier = (round(sum(float(p["brier"]) for p in resolved)
                        / len(resolved), 4) if resolved else None)
    bins: dict[str, dict[str, int]] = {}
    for p in resolved:
        b = int(float(p.get("probability") or 0) * 5)
        key_b = f"{b * 20}-{(b + 1) * 20}%"
        bins.setdefault(key_b, {"n": 0, "hits": 0})
        bins[key_b]["n"] += 1
        bins[key_b]["hits"] += int(p["outcome"])
    return {
        "total": len(preds), "resolved": len(resolved),
        "mean_brier": mean_brier, "calibration": bins,
        "note": ("Brier <0.25 = καλύτερο από αβοήθητο. Early warnings με "
                 "contract/news/sanctions → P(κίνηση |z|>=2 σε 10ημ)."),
    }
