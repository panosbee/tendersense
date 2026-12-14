"""InvestSense — Mandate ↔ Signals matching (deterministic, μηδέν AI κόστος).

Mandate Fingerprint (sectors/ticket/geographies — υπάρχουν στο model) →
score σε κάθε invest_signal:
- sectors: stem overlap (greek_morph) με τίτλο/authority/τύπο signal
- ticket: budget_eur εντός [min, max]
- geography: stem overlap με περιοχή/φορέα signal
Score 0..1 + reasons. Καλείται από `GET /api/investsense/mandates/{id}/matches`.
"""
from __future__ import annotations

from typing import Any

from backend.utils.greek_morph import stem_set, stem_token
from backend.utils.greek_text import normalize as gnorm

W_SECTORS = 0.55
W_TICKET = 0.30
W_GEO = 0.15
_MIN_SECTOR_HITS = 1


def _tokens(text: str | None) -> set[str]:
    return stem_set(gnorm(str(text or "")))


def _overlap(a: set[str], b: set[str]) -> set[str]:
    """Stem overlap με prefix rule (≥4 χαρ.) — καλύπτει πληθυντικά/πτώσεις
    που ο ελαφρύς stemmer δεν ενοποιεί («νοσοκομεια» vs «νοσοκομειο»)."""
    out: set[str] = set()
    for x in a:
        if len(x) < 4:
            continue
        for y in b:
            if len(y) < 4:
                continue
            if x.startswith(y) or y.startswith(x):
                out.add(x if len(x) <= len(y) else y)
    return out


def score_mandate_signal(
    mandate: dict[str, Any], signal: dict[str, Any],
) -> tuple[float, list[str]]:
    """Score 0..1 + ανθρώπινα reasons. Deterministic, testable."""
    reasons: list[str] = []
    score = 0.0

    # 1) Τομείς: πόσα sector terms του mandate εμφανίζονται στο signal
    sector_terms = _tokens(" ".join(mandate.get("sectors") or []))
    if sector_terms:
        hay = _tokens(" ".join(str(x) for x in (
            signal.get("title"), signal.get("authority"),
            signal.get("signal_type"), signal.get("programme"),
            signal.get("fund")) if x))
        hits = _overlap(sector_terms, hay)
        if hits:
            score += W_SECTORS * min(1.0, len(hits) / 2.0)
            reasons.append("Τομέας: " + ", ".join(sorted(hits)[:4]))

    # 2) Ticket: budget εντός εύρους
    tmin = mandate.get("ticket_min_eur")
    tmax = mandate.get("ticket_max_eur")
    budget = signal.get("budget_eur")
    if budget and (tmin is not None or tmax is not None):
        b = float(budget)
        if (tmin is None or b >= float(tmin)) and (tmax is None or b <= float(tmax)):
            score += W_TICKET
            reasons.append(f"Budget εντός ορίων ({b/1e6:.1f}M€)")

    # 3) Γεωγραφία
    geos = _tokens(" ".join(mandate.get("geographies") or []))
    if geos:
        hay = _tokens(" ".join(str(x) for x in (
            signal.get("title"), signal.get("authority")) if x))
        geo_hits = _overlap(geos, hay)
        if geo_hits:
            score += W_GEO
            reasons.append("Γεωγραφία: " + ", ".join(sorted(geo_hits)[:3]))

    return round(min(1.0, score), 3), reasons


def match_mandate(
    mandate: dict[str, Any], signals: list[dict[str, Any]], *,
    limit: int = 20, min_score: float = 0.5,
) -> list[dict[str, Any]]:
    """Top signals για το mandate (score ≥ min_score), φθίνουσα σειρά.

    min_score=0.5: μόνο ουσιαστικά matches (sector+κάτι!). Με 0.25 τα
    «budget-only» (0.30) και τα generic «center» (0.28 — textile Centers!)
    πλημμύριζαν τα matches (ο χρήστης το εντόπισε: «data centers = 0 αλλά
    μου δίνεις 10 άσχετα!»).
    """
    scored = []
    for s in signals:
        score, reasons = score_mandate_signal(mandate, s)
        if score >= min_score:
            scored.append((score, s, reasons))
    scored.sort(key=lambda t: (-t[0], -(float(t[1].get("budget_eur") or 0))))
    out = []
    for score, s, reasons in scored[:limit]:
        out.append({
            "score": score,
            "reasons": reasons,
            "title": s.get("title"),
            "stage": s.get("stage"),
            "signal_type": s.get("signal_type"),
            "budget_eur": s.get("budget_eur"),
            "authority": s.get("authority"),
            "source": s.get("source"),
            "source_url": s.get("source_url"),
            "mis": s.get("mis"),
            "pub_date": s.get("pub_date"),
            "end_date": s.get("end_date"),
            "contractors": (s.get("contractors") or [])[:3],
        })
    return out
