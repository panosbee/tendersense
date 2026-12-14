"""Target Radar — ντετερμινιστικό screening από τον γράφο (Deal Sourcing v0).

ΓΙΑΤΙ: εταιρείες που «ανεβαίνουν αλλά δεν φαίνονται» — αύξηση ΔΗΜΟΣΙΑΣ
δραστηριότητας, μεγάλοι φορείς, ΕΣΠΑ, ευαίσθητοι τομείς. ΚΑΘΕ κάρτα έχει
ΠΑΡΑΓΟΝΤΕΣ (γιατί βγήκε) — ΠΟΤΕ δεν λέει «αγόρασέ την»: δείχνει facts.

FDI: ΜΙΑ πηγή αλήθειας = backend/core/investsense/fdi.py (ν.5202/2025) —
εδώ μόνο γεφυρώνουμε το cpv2_name του γράφου με τους πίνακες του.
"""
from __future__ import annotations

from typing import Any


def fdi_flag(sector_text: str | None) -> dict[str, str] | None:
    """Ευαίσθητος τομέας κατά ν.5202/2025 — από τους ΠΙΝΑΚΕΣ του fdi.py."""
    try:
        from backend.core.investsense.fdi import (
            CRITICAL_SECTORS,
            SENSITIVE_SECTORS,
            _match_sector,
        )

        if not (sector_text or "").strip():
            return None
        ckey, clabel = _match_sector(sector_text, CRITICAL_SECTORS)
        if ckey:
            return {"level": "critical", "label": str(clabel)}
        skey, slabel = _match_sector(sector_text, SENSITIVE_SECTORS)
        if skey:
            return {"level": "sensitive", "label": str(slabel)}
    except Exception:  # noqa: BLE001
        return None
    return None


def score_target(company: dict[str, Any], *, espa: bool = False) -> dict[str, Any]:
    """Deterministic score + ΠΑΡΑΓΟΝΤΕΣ. Pure — 100% εξηγήσιμο."""
    score = 0.0
    factors: list[dict[str, Any]] = []

    g = company.get("growth_pct")
    if isinstance(g, (int, float)):
        if g >= 50:
            score += 30
            factors.append({"label": f"Ανάπτυξη +{g:.0f}% (24μ)", "points": 30})
        elif g >= 20:
            score += 18
            factors.append({"label": f"Ανάπτυξη +{g:.0f}% (24μ)", "points": 18})
        elif g >= 0:
            score += 6
            factors.append({"label": f"Σταθερή/ανοδική (+{g:.0f}%)", "points": 6})
        elif g < -20:
            score -= 12
            factors.append({"label": f"Πτώση {g:.0f}% (24μ)", "points": -12})

    d = float(company.get("decayed_eur") or 0.0)
    if d >= 5_000_000:
        score += 20
        factors.append({"label": "Μεγάλη δημόσια ροή (≥5 εκ.€ σταθμ.)",
                        "points": 20})
    elif d >= 1_000_000:
        score += 14
        factors.append({"label": "Σημαντική ροή (≥1 εκ.€)", "points": 14})
    elif d >= 300_000:
        score += 8
        factors.append({"label": "Ροή ≥300 χιλ.€", "points": 8})

    n_orgs = int(company.get("n_orgs") or 0)
    if n_orgs >= 5:
        score += 10
        factors.append({"label": f"Πολλοί φορείς ({n_orgs})", "points": 10})
    elif n_orgs >= 2:
        score += 5
        factors.append({"label": f"{n_orgs} φορείς", "points": 5})

    if espa:
        score += 12
        factors.append({"label": "Χρηματοδότηση ΕΣΠΑ", "points": 12})

    if int(company.get("n_suspect") or 0) > 0:
        score -= 5
        factors.append({"label": "⚠️ ύποπτα ποσά στην πηγή", "points": -5})

    if company.get("sanctions_hit"):
        factors.append({"label": "🚫 Αντιστοίχιση σε λίστες κυρώσεων "
                                 "(UN/OFAC) — απαιτείται έλεγχος", "points": 0})

    fdi = fdi_flag(company.get("cpv2_name"))
    if fdi:
        label = ("Ιδιαίτερα ευαίσθητος (FDI): " if fdi["level"] == "critical"
                 else "Ευαίσθητος τομέας (FDI): ") + fdi["label"]
        factors.append({"label": label, "points": 0})

    return {"score": round(score, 1), "factors": factors}


__all__ = ["fdi_flag", "score_target"]

