"""TED→ΕΣΗΔΗΣ lead-time — από τα ΔΙΚΑ ΜΑΣ δεδομένα.

Για κάθε ελληνικό TED notice ψάχνουμε το αντίστοιχο tender στο ΕΣΗΔΗΣ
(token overlap στον τίτλο + ίδιο CPV root) και μετράμε πόσες μέρες μεσολάβησαν
από τη δημοσίευση στο TED μέχρι την εμφάνισή του στο εθνικό portal.

Αυτό είναι το lead-time dataset του forecast engine: «Δημοσιεύτηκε TED →
αναμένεται ΕΣΗΔΗΣ σε ~Χ μέρες (n=…)».
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from backend.db.mongo import get_db

_WORD_RE = re.compile(r"[α-ωΑ-Ωa-zA-Z0-9]{3,}")


def _tokens(title: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(title or "")}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


async def compute_ted_lead_time() -> dict[str, Any]:
    """Υπολόγισε το lead-time TED→ΕΣΗΔΗΣ από ιστορικά ζεύγη.

    Επιστρέφει None-friendly stats — αν δεν υπάρχουν ζεύγη ακόμα,
    γυρνάμε σιωπηλά (αναγκαστική σιωπή, όχι ψέματα).
    """
    db = get_db()
    now = datetime.now(timezone.utc)
    cached = await db["ted_lead_time_cache"].find_one({"_id": "latest"})
    if cached and cached.get("computed_at"):
        age = (now - cached["computed_at"]).total_seconds()
        if age < 6 * 3600:
            return {k: v for k, v in cached.items() if k != "_id"}

    ted = await db["ted_notices"].find(
        {"country": {"$in": ["GRC", "GR", "EL"]}, "cpv_codes.0": {"$exists": True}}
    ).to_list(500)

    tenders = await db["tenders"].find(
        {"published_at": {"$exists": True}},
        {"title": 1, "published_at": 1, "cpv_codes": 1, "source": 1, "_id": 0},
    ).sort("published_at", -1).limit(4000).to_list(4000)

    samples: list[int] = []
    for t in ted:
        pd_raw = t.get("publication_date")
        try:
            ted_pd = datetime.fromisoformat(pd_raw.replace("Z", "+00:00"))
        except (AttributeError, TypeError, ValueError):
            continue
        if ted_pd.tzinfo is None:
            ted_pd = ted_pd.replace(tzinfo=timezone.utc)
        t_tokens = _tokens(t.get("title") or "")
        if len(t_tokens) < 4:
            continue
        t_roots = {(c or "")[:2] for c in (t.get("cpv_codes") or [])}
        best_days: int | None = None
        for d in tenders:
            pub_raw = d.get("published_at")
            try:
                pub = datetime.fromisoformat(str(pub_raw).replace("Z", "+00:00"))
            except (AttributeError, TypeError, ValueError):
                continue
            if pub.tzinfo is None:
                pub = pub.replace(tzinfo=timezone.utc)
            days = (pub - ted_pd).days
            if not (-7 <= days <= 120):
                continue
            d_tokens = _tokens(d.get("title") or "")
            if len(d_tokens) < 4:
                continue
            d_roots = {(c or "")[:2] for c in (d.get("cpv_codes") or [])}
            root_match = bool(t_roots & d_roots)
            jac = _jaccard(t_tokens, d_tokens)
            if jac >= 0.6 and (root_match or jac >= 0.75):
                best_days = days
                break
        if best_days is not None:
            samples.append(best_days)

    if not samples:
        result = {"n": 0, "median_days": None, "mean_days": None,
                  "min": None, "max": None, "computed_at": now}
        await db["ted_lead_time_cache"].update_one(
            {"_id": "latest"}, {"$set": result}, upsert=True)
        return result

    s = sorted(samples)
    n = len(s)
    median = s[n // 2] if n % 2 else round((s[n // 2 - 1] + s[n // 2]) / 2, 1)
    mean = round(sum(s) / n, 1)
    result = {
        "n": n,
        "median_days": median,
        "mean_days": mean,
        "min": s[0],
        "max": s[-1],
        "computed_at": now,
    }
    await db["ted_lead_time_cache"].update_one(
        {"_id": "latest"}, {"$set": result}, upsert=True)
    return result
