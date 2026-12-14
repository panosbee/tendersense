"""Predictions + Brier — το «ταμπλό επιδόσεων» του Πράκτορα Πελάτη.

Κάθε HYPOTHESIS καταγράφεται με πιθανότητα και ορίζοντα. Νυχτερινό job
επιλύει όσες ωρίμασαν και υπολογίζει Brier score: (p − outcome)².
Χαμηλότερο = καλύτερο· 0.25 = τυχαίο.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import NO_THINKING, get_llm_client
from backend.db.mongo import get_db

COLLECTION = "predictions"

# Μετρήσιμες κατηγορίες υποθέσεων — το νυχτερινό job ξέρει να τις επιλύει
# ντετερμινιστικά. Καθεμία έχει metric + πώς υπολογίζεται το outcome.
_RESOLVABLE_METRICS = {"brent_stayed_elevated"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index([("user_id", 1), ("created_at", -1)])
    await db[COLLECTION].create_index([("resolution_date", 1), ("outcome", 1)])
    # Dedup: μία υπόθεση ανά (χρήστης, category) ανά περίοδο
    await db[COLLECTION].create_index([("user_id", 1), ("category", 1), ("created_at", -1)])


async def create_prediction(
    *,
    user_id: ObjectId,
    category: str,
    statement: str,
    probability: float,
    horizon_days: int,
    metric: str | None = None,
    metric_target: Any = None,
    evidence: list[dict[str, str]] | None = None,
    allow_recent_duplicate: bool = False,
) -> bool:
    db = get_db()
    if not allow_recent_duplicate:
        # Μία υπόθεση ανά κατηγορία ανά 7 μέρες (φιξ 15/9 — πριν 30 μέρες
        # κρατούσε την ίδια πρόβλεψη sticky· ο χρήστης ζήτησε φρέσκια
        # ανάλυση όταν το σήμα παραμένει). Ο πράκτορας δεν σπαμάρει.
        recent = await db[COLLECTION].find_one(
            {"user_id": user_id, "category": category,
             "created_at": {"$gte": _now() - timedelta(days=7)}}
        )
        if recent:
            return False
    now = _now()
    resolution = now + timedelta(days=horizon_days)
    doc = {
        "user_id": user_id,
        "category": category,
        "statement": statement,
        "probability": round(min(1.0, max(0.0, probability)), 3),
        "horizon_days": horizon_days,
        "resolution_date": resolution,
        "metric": metric,
        "metric_target": metric_target,
        "evidence": evidence or [],
        "outcome": None,
        "brier_score": None,
        "created_at": now,
        "resolved_at": None,
    }
    await db[COLLECTION].insert_one(doc)
    return True


async def _resolve_brent_stayed_elevated(target: float) -> bool | None:
    """outcome = True αν το Brent στο resolution date παρέμεινε κοντά/πάνω
    από το επίπεδο δημιουργίας (≥98%)."""
    from backend.core.agent.market_pulse import fetch_brent

    try:
        brent = await fetch_brent(days=1)
    except Exception as exc:  # noqa: BLE001
        logger.warning("prediction resolve: brent fetch failed: {}", exc)
        return None
    if not brent:
        return None
    return float(brent["latest"]) >= float(target) * 0.98


async def resolve_matured() -> int:
    """Νυχτερινό job: επιλύει ώριμες προβλέψεις + υπολογίζει Brier."""
    db = get_db()
    now = _now()
    cursor = db[COLLECTION].find(
        {"resolution_date": {"$lte": now}, "outcome": None},
        {"_id": 1, "metric": 1, "metric_target": 1, "probability": 1},
    )
    resolved = 0
    async for doc in cursor:
        outcome: bool | None = None
        if doc.get("metric") == "brent_stayed_elevated":
            outcome = await _resolve_brent_stayed_elevated(doc.get("metric_target"))
        if outcome is None:
            continue  # δεν μπορεί να επιλυθεί αυτόματα ακόμα
        p = float(doc.get("probability") or 0.5)
        brier = round((p - (1.0 if outcome else 0.0)) ** 2, 4)
        await db[COLLECTION].update_one(
            {"_id": doc["_id"]},
            {"$set": {"outcome": outcome, "brier_score": brier, "resolved_at": now}},
        )
        resolved += 1
    if resolved:
        logger.info("predictions: resolved {} matured hypotheses", resolved)
    return resolved


async def stats() -> dict[str, Any]:
    """Δημόσιο ταμπλό: n + μέσο Brier (το νούμερο που ενδιαφέρει επενδυτή)."""
    db = get_db()
    n = await db[COLLECTION].count_documents({"outcome": {"$ne": None}})
    total = await db[COLLECTION].count_documents({})
    if n == 0:
        return {"total": total, "resolved": 0, "mean_brier": None}
    pipeline = [
        {"$match": {"outcome": {"$ne": None}}},
        {"$group": {"_id": None, "mean_brier": {"$avg": "$brier_score"}}},
    ]
    row = await db[COLLECTION].aggregate(pipeline).to_list(1)
    mean = round(row[0]["mean_brier"], 3) if row else None
    return {"total": total, "resolved": n, "mean_brier": mean}


async def sweep_hypotheses() -> dict[str, int]:
    """Event-driven engine: εξετάζει σήματα → παράγει ΥΠΟΘΕΣΕΙΣ για τους
    χρήστες ΜΟΝΟ όταν περνάνε τα 3 κριτήρια (σύντομη αλυσίδα, ασύμμετρη
    σύσταση, ρητός ορίζοντας+βεβαιότητα). Όριο: 1/κατηγορία/30μέρες.

    ΦΙΞ (15/9): φίλτρο license_status αντί {"active": True} (που δεν
    υπάρχει στα user docs — το sweep δεν έτρεχε ποτέ → sticky πρόβλεψη).
    Το prompt εμπλουτίστηκε με πρώτες ύλες + γεωπολιτικό πλαίσιο.
    """
    s = get_settings()
    if not s.perception_enabled:
        return {"skipped": 1}
    from backend.core.agent.market_pulse import (
        fetch_brent,
        fetch_fred_basket,
        fetch_geopolitics,
    )

    brent = await fetch_brent(days=31)
    if not brent or abs(float(brent["change_pct_30d"])) < 15.0:
        return {"no_signal": 1}  # χωρίς ισχυρό σήμα ο πράκτορας σιωπά

    basket = await fetch_fred_basket() if s.fred_api_key else []
    geopolitics = await fetch_geopolitics() if s.brave_search_api_key else []

    macro_facts = [
        f"Brent {brent['latest']:.2f} $/bbl στις {brent.get('last_date', '?')} "
        f"({brent.get('change_1d_pct', 0):+.2f}% ημέρας, {brent['change_pct_30d']:+.1f}% 30ημ.)"
    ]
    if basket:
        macro_facts.append(
            "Πρώτες ύλες: "
            + "; ".join(f"{i['label']} {i['change_pct_30d']:+.1f}% 30ημ."
                        for i in basket[:6])
        )
    if geopolitics:
        macro_facts.append(
            "Γεωπολιτικά 24ώρου: "
            + "; ".join(f"[{g['zone']}] {g['title']}" for g in geopolitics[:5])
        )

    db = get_db()
    client = get_llm_client()
    now = _now()
    created = 0
    async for u in db.users.find(
        {
            "license_status": "active",
            "$or": [
                {"license_expires_at": {"$gt": now}},
                {"license_expires_at": None},
            ],
        },
        {"_id": 1, "company_name": 1},
    ):
        domain = (u.get("company_name") or "ο κλάδος σου")[:60]
        prompt = (
            "Είσαι ο Πράκτορας Πελάτη του TenderSense. Δεδομένα αγοράς:\n"
            + "\n".join(macro_facts)
            + f"\n\nΓράψε ΜΙΑ σύντομη υπόθεση για τον πελάτη ({domain}) που "
            "αφορά τον αντίκτυπο σε δημόσιες προμήθειες. ΣΚΕΨΟΥ έτσι: αν "
            "συνεχιστεί αυτή η τάση (τιμές + γεωπολιτικά), ποιες κατηγορίες "
            "διαγωνισμών ενδέχεται να ενισχυθούν ή να ακριβύνουν για τον "
            "κλάδο (π.χ. άμυνα/ασφάλεια, ενέργεια, υγεία, τεχνολογία) και τι "
            "πρακτικό να κάνει ο πωλητής τώρα. ΚΡΙΤΗΡΙΑ: (1) σύντομη αιτιακή "
            "αλυσίδα, (2) ασύμμετρη σύσταση — να ωφελεί ακόμα κι αν η υπόθεση "
            "αστοχήσει, (3) ρητός ορίζοντας 90 ημέρες. Απάντησε ΜΟΝΟ JSON: "
            '{"statement": "...", "probability": 0.0-1.0} — η probability '
            "είναι η ειλικρινής βεβαιότητά σου ότι η κατεύθυνση θα "
            "διατηρηθεί."
        )
        try:
            resp = await client.chat.completions.create(
                model=s.llm_model_reasoner,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.2,
                max_tokens=500,
                extra_body=NO_THINKING,
            )
            import json as _json

            data = _json.loads(resp.choices[0].message.content or "{}")
            statement = str(data.get("statement") or "").strip()
            probability = float(data.get("probability") or 0.5)
        except Exception as exc:  # noqa: BLE001
            logger.warning("hypothesis engine: LLM failed for {}: {}", u["_id"], exc)
            continue
        if not statement:
            continue
        evidence = [{"type": "url", "ref": brent["url"]}]
        evidence += [{"type": "url", "ref": g["url"]} for g in geopolitics[:2]]
        ok = await create_prediction(
            user_id=u["_id"],
            category="brent_pressure",
            statement=statement,
            probability=probability,
            horizon_days=90,
            metric="brent_stayed_elevated",
            metric_target=brent["latest"],
            evidence=evidence,
        )
        if ok:
            # Και event hypothesis στο feed του χρήστη (Ροή Β)
            from backend.core.agent import agent_events

            await agent_events.create_event(
                user_id=u["_id"],
                kind="hypothesis_brent",
                level="hypothesis",
                text=f"🔮 Πρόβλεψη: {statement}",
                evidence=evidence,
                confidence=probability,
                horizon_days=90,
            )
            created += 1
    return {"created": created}
