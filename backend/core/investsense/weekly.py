"""InvestSense — Weekly Radar (V2 §52-53): τι άλλαξε τις τελευταίες 7 ημέρες.

Deterministic aggregates από υπάρχοντα δεδομένα + προαιρετική 🤖 AI σύνοψη
(1 κλήση, cached/ημέρα, facts-only, abstention). Καμία αποστολή σε πελάτη —
evidence-first (#49).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

WINDOW_DAYS = 7


def _clean(doc: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in doc.items() if k != "_id"}
    for k, v in list(out.items()):
        if isinstance(v, datetime):
            out[k] = v.isoformat()
    return out


async def weekly_radar(db: Any, *, days: int = WINDOW_DAYS) -> dict[str, Any]:
    """Τι άλλαξε: νέα σήματα, αλλαγές σταδίου, M&A, νέες εταιρείες, surety."""
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=max(1, int(days)))

    sig_proj = {"title": 1, "stage": 1, "budget_eur": 1, "source": 1,
                "source_url": 1, "authority": 1, "first_seen": 1,
                "signal_type": 1}
    new_count = await db["invest_signals"].count_documents(
        {"first_seen": {"$gte": since}})
    top_signals = [s async for s in db["invest_signals"].find(
        {"first_seen": {"$gte": since}}, sig_proj)
        .sort([("budget_eur", -1), ("first_seen", -1)]).limit(8)]

    chg_proj = {"title": 1, "stage": 1, "source": 1, "source_url": 1,
                "updated_at": 1, "revision": 1}
    chg_q = {"revision": {"$gt": 1}, "updated_at": {"$gte": since}}
    chg_count = await db["invest_signals"].count_documents(chg_q)
    changes = [s async for s in db["invest_signals"].find(chg_q, chg_proj)
               .sort("updated_at", -1).limit(6)]

    ma_q = {"first_seen": {"$gte": since},
            "$or": [{"source": {"$regex": "epant", "$options": "i"}},
                    {"signal_type": {"$regex": "merg|acquis|ma[_ -]",
                                     "$options": "i"}}]}
    ma_count = await db["invest_signals"].count_documents(ma_q)
    ma = [s async for s in db["invest_signals"].find(ma_q, sig_proj)
          .sort("first_seen", -1).limit(5)]

    comp_proj = {"name": 1, "roles": 1, "signals_count": 1, "first_seen": 1}
    new_comp = await db["invest_companies"].count_documents(
        {"first_seen": {"$gte": since}})
    comps = [c async for c in db["invest_companies"].find(
        {"first_seen": {"$gte": since}}, comp_proj)
        .sort("signals_count", -1).limit(6)]

    surety = [s async for s in db["invest_surety_opportunities"].find(
        {}, {"contractor": 1, "guarantee_eur": 1, "contracts_count": 1,
             "contractor_afm": 1})
        .sort("guarantee_eur", -1).limit(5)]

    return {
        "days": int(days),
        "from": since.isoformat(), "to": now.isoformat(),
        "new_signals": {"count": int(new_count),
                        "top": [_clean(s) for s in top_signals]},
        "stage_changes": {"count": int(chg_count),
                          "top": [_clean(s) for s in changes]},
        "ma_activity": {"count": int(ma_count),
                        "top": [_clean(s) for s in ma]},
        "new_companies": {"count": int(new_comp),
                          "top": [_clean(c) for c in comps]},
        "surety_top": [_clean(s) for s in surety],
    }


def _is_quiet(data: dict[str, Any]) -> bool:
    """Καμία κίνηση στο παράθυρο → καμία AI κλήση (αποχή με ήσυχο τόνο)."""
    return not (
        (data.get("new_signals") or {}).get("count")
        or (data.get("stage_changes") or {}).get("count")
        or (data.get("ma_activity") or {}).get("count")
        or (data.get("new_companies") or {}).get("count")
    )


_WEEKLY_SYSTEM = """Είσαι senior investment analyst σε ελληνικό advisory firm. Σου δίνονται οι ΑΛΛΑΓΕΣ της τελευταίας εβδομάδας από το InvestSense (νέα σήματα, αλλαγές σταδίου, M&A, νέες εταιρείες, surety ευκαιρίες). Σύνθεσε 3-5 ΣΤΕΓΝΕΣ προτάσεις: 1) τι άλλαξε και τι σημαίνει, 2) ποια 1-2 θέματα αξίζουν δράση πρώτα και γιατί, 3) τι λείπει για πληρέστερη εικόνα. ΚΑΝΟΝΕΣ: ΜΟΝΟ από τα δεδομένα — ΠΟΤΕ επινόηση· αν υπάρχει έστω ένα στοιχείο, ΓΡΑΨΕ κανονικά τη σύνοψη· τη φράση INSUFFICIENT DATA μόνο ως ΟΛΟΚΛΗΡΗ απάντηση αν όλα μηδέν. Στεγνό επαγγελματικό ύφος. ΟΡΙΟ ΜΗΚΟΥΣ: ΑΥΣΤΗΡΑ έως 280 λέξεις ΣΥΝΟΛΙΚΑ — αν δεν χωρούν λεπτομέρειες, κόψε λεπτομέρειες (ΟΧΙ ενότητες): να ολοκληρώνεις ΠΑΝΤΑ όλες τις προτάσεις σου (ποτέ κομμένη λέξη/πρόταση!)."""


async def weekly_brief_llm(data: dict[str, Any]) -> dict[str, Any]:
    """🤖 AI σύνοψη εβδομάδας — 1 κλήση, cached, abstention-safe."""
    import asyncio as _asyncio

    from backend.core.ttl_cache import ttl_get, ttl_set

    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    key = f"weekly_brief:{day}"
    cached = ttl_get(key)
    if cached is not None:
        return cached

    if _is_quiet(data):
        out = {"brief_md": None,
               "reason": "Ήσυχη εβδομάδα — καμία αξιοσημείωτη αλλαγή."}
        ttl_set(key, out, 6 * 3600.0)
        return out

    facts = [f"Παράθυρο: {data.get('days')} ημέρες"]
    facts.append("Νέα σήματα: "
                 + str((data.get("new_signals") or {}).get("count", 0)))
    for s in ((data.get("new_signals") or {}).get("top") or [])[:8]:
        extra = f" · {s.get('stage')}" if s.get("stage") else ""
        if s.get("budget_eur"):
            extra += f" · €{float(s['budget_eur']):,.0f}"
        facts.append(f"- [νέο] {str(s.get('title') or '')[:150]}{extra}")
    facts.append("Αλλαγές (revision>1): "
                 + str((data.get("stage_changes") or {}).get("count", 0)))
    for s in ((data.get("stage_changes") or {}).get("top") or [])[:5]:
        extra = f" · στάδιο: {s.get('stage')}" if s.get("stage") else ""
        facts.append(f"- [άλλαξε] {str(s.get('title') or '')[:140]}{extra}")
    facts.append("Σήματα M&A: "
                 + str((data.get("ma_activity") or {}).get("count", 0)))
    for s in ((data.get("ma_activity") or {}).get("top") or [])[:4]:
        facts.append(f"- [M&A] {str(s.get('title') or '')[:140]}")
    facts.append("Νέες εταιρείες στο radar: "
                 + str((data.get("new_companies") or {}).get("count", 0)))
    for c in ((data.get("new_companies") or {}).get("top") or [])[:5]:
        roles = ", ".join((c.get("roles") or {}).keys())
        facts.append(f"- [εταιρεία] {c.get('name')}"
                     + (f" ({roles})" if roles else ""))
    for s in (data.get("surety_top") or [])[:5]:
        facts.append(f"- [surety] {s.get('contractor')} · εγγύηση "
                     f"€{float(s.get('guarantee_eur') or 0):,.0f} "
                     f"({s.get('contracts_count')} συμβάσεις)")

    try:
        from backend.config import get_settings
        from backend.core.ai.llm_client import NO_THINKING, get_llm_client

        client = get_llm_client()
        resp = await _asyncio.wait_for(
            client.chat.completions.create(
                model=get_settings().llm_model_flash,
                messages=[{"role": "system", "content": _WEEKLY_SYSTEM},
                          {"role": "user", "content": "\n".join(facts)}],
                temperature=0.2, max_tokens=1600, extra_body=NO_THINKING),
            timeout=90.0)
        text = (resp.choices[0].message.content or "").strip()
        if (not text) or (len(text) <= 60 and "INSUFFICIENT DATA" in text):
            out = {"brief_md": None,
                   "reason": "INSUFFICIENT DATA — τα δεδομένα δεν αρκούν."}
        else:
            out = {"brief_md": text,
                   "model": get_settings().llm_model_flash,
                   "disclaimer": ("AI draft από τα δεδομένα μας — απαιτείται "
                                  "κρίση αναλυτή.")}
        ttl_set(key, out, 6 * 3600.0)
        return out
    except Exception:  # noqa: BLE001 — ΠΟΤΕ δεν σπάει
        return {"brief_md": None,
                "reason": "Προσωρινά μη διαθέσιμο — δοκίμασε ξανά."}
