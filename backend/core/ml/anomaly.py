"""Anomaly Detection v1 — «ασυνήθιστες» αναθέσεις (RiskSense / integrity).

**Hybrid, evidence-first**:
1. **Deterministic flags (εξηγήσιμα — η βάση!)**: κάθε εύρημα φέρει ΑΙΤΙΟΛΟΓΙΑ
   - ``just_below_limit``: απευθείας ανάθεση με budget οριακά κάτω από το
     νόμιμο όριο (60k / 25k — π.χ. «59.500€» pattern)
   - ``near_zero_discount``: κλείστηκε στο ακέραιο του budget (μη
     ανταγωνιστικό σήμα)
   - ``extreme_discount``: έκπτωση < -30% ή > 60% (συμβάσεις-πλαίσια/λάθη)
   - ``fast_award``: υπογραφή < 3 ημέρες από την υποβολή
2. **Isolation Forest «unusualness»**: score 0-1 στα [discount, log_budget,
   days_to_sign] — πιάνει patterns που οι κανόνες δεν περιγράφουν.

**ΠΟΤΕ δεν λέμε «διαφθορά»** — λέμε «ασυνήθιστο pattern — δες το»
(η απόφαση μένει στον άνθρωπο!). Χρήση: RiskSense, due diligence, audit.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

# Όρια απευθείας ανάθεσης (ν.4412/2016): 60k γενικά · 25k μελέτες/έρευνα.
DIRECT_LIMITS = (60_000.0, 25_000.0)
_NEAR_LIMIT_FACTOR = 0.90
_FAST_AWARD_DAYS = 3
_IFOREST_SAMPLE = 8_000
_MIN_IFOREST = 200


def _as_dt(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    return None


def _discount_pct(budget: Any, cost: Any) -> float | None:
    try:
        b, c = float(budget), float(cost)
    except (TypeError, ValueError):
        return None
    if b <= 0 or c <= 0:
        return None
    return 100.0 * (1.0 - c / b)


def is_direct_award(procedure: Any) -> bool:
    txt = " ".join(str(p) for p in (procedure or [])).lower()
    return ("απευθείας" in txt or "118" in txt or "328" in txt)


def flags_for(contract: dict[str, Any]) -> list[dict[str, Any]]:
    """Pure: contract doc → λίστα flags με αιτιολογία. Testable!

    ΣΦΙΧΤΑ rules (ο θόρυβος σκοτώνει το σήμα — 90% flagged = άχρηστο!):
    - near_zero_discount: ΜΟΝΟ σε ανταγωνιστική διαδικασία (σε απευθείας
      ανάθεση το 0% είναι ΑΝΑΜΕΝΟΜΕΝΟ — χιλιάδες false positives!)
    - fast_award: ΜΟΝΟ σε ανταγωνιστική (σε απευθείας = σύνηθες)
    - extreme/small ποσά < €5k → εκτός (θόρυβος)
    """
    flags: list[dict[str, Any]] = []
    budget = contract.get("contract_budget")
    cost = contract.get("total_cost_without_vat")
    direct = is_direct_award(contract.get("procedure_type"))
    try:
        budget_f = float(budget)
    except (TypeError, ValueError):
        budget_f = 0.0
    disc = _discount_pct(budget, cost)

    if direct and budget_f > 0:
        for lim in DIRECT_LIMITS:
            if lim * _NEAR_LIMIT_FACTOR <= budget_f < lim:
                flags.append({
                    "code": "just_below_limit",
                    "label": "Οριακά κάτω από το όριο απευθείας ανάθεσης",
                    "severity": "high",
                    "detail": f"budget €{budget_f:,.0f} — όριο €{lim:,.0f}",
                })
                break

    if disc is not None and budget_f >= 5000.0:
        if 0.0 <= disc <= 1.0 and not direct:
            flags.append({
                "code": "near_zero_discount",
                "label": "Ανταγωνιστική διαδικασία που έκλεισε στο ακέραιο",
                "severity": "medium",
                "detail": f"έκπτωση {disc:.1f}%",
            })
        elif disc < -30.0 or disc > 60.0:
            flags.append({
                "code": "extreme_discount",
                "label": "Ακραία έκκλιση από τον προϋπολογισμό",
                "severity": "medium",
                "detail": f"έκλιση {disc:+.1f}%",
            })

    sub = _as_dt(contract.get("submission_date"))
    sig = _as_dt(contract.get("contract_signed_date"))
    if (sub and sig and not direct
            and 0 <= (sig - sub).days < _FAST_AWARD_DAYS):
        flags.append({
            "code": "fast_award",
            "label": "Ανταγωνιστική σύναψη σε < 3 ημέρες από την υποβολή",
            "severity": "low",
            "detail": f"{(sig - sub).days} ημέρες",
        })
    return flags


def _days_to_sign(contract: dict[str, Any]) -> float:
    sub = _as_dt(contract.get("submission_date"))
    sig = _as_dt(contract.get("contract_signed_date"))
    if sub and sig:
        return float(max(0, (sig - sub).days))
    return float("nan")


def _features(contract: dict[str, Any]) -> list[float] | None:
    disc = _discount_pct(contract.get("contract_budget"),
                         contract.get("total_cost_without_vat"))
    if disc is None:
        return None
    try:
        b = float(contract.get("contract_budget"))
    except (TypeError, ValueError):
        return None
    days = _days_to_sign(contract)
    return [disc, math.log10(max(b, 1.0)),
            0.0 if math.isnan(days) else min(days, 365.0)]


def _severity_rank(flags: list[dict[str, Any]]) -> int:
    order = {"high": 3, "medium": 2, "low": 1}
    return max((order.get(f.get("severity"), 0) for f in flags), default=0)


async def scan_anomalies(db: Any, *, days: int = 400, limit: int = 50,
                         scan_cap: int = _IFOREST_SAMPLE) -> dict[str, Any]:
    """Σάρωση πρόσφατων συμβάσεων: flags + IF unusualness → τα πιο «άξια
    ματιάς» πρώτα. Κάθε εγγραφή φέρει flags/αιτιολογία (ΠΟΤΕ black box)."""
    from backend.db.repositories import kimdis_repo

    cut = datetime.now(timezone.utc) - timedelta(days=max(30, days))
    q = {"cancelled": False, "contract_budget": {"$gt": 0},
         "total_cost_without_vat": {"$gt": 0},
         "contract_signed_date": {"$gte": cut}}
    docs = await db[kimdis_repo.CONTRACTS].find(
        q, {"adam": 1, "title": 1, "contract_budget": 1,
            "total_cost_without_vat": 1, "procedure_type": 1,
            "submission_date": 1, "contract_signed_date": 1,
            "organization_name": 1, "contractors": 1}
    ).limit(scan_cap).to_list(scan_cap)
    n_scan = len(docs)
    if not docs:
        return {"items": [], "scanned": 0, "flagged": 0,
                "method": "no data", "disclaimer": _DISCLAIMER}

    rows: list[dict[str, Any]] = []
    matrix: list[list[float]] = []
    for d in docs:
        feats = _features(d)
        if feats is None:
            continue
        flags = flags_for(d)
        rows.append({"doc": d, "flags": flags, "feats": feats})
        matrix.append(feats)

    # Isolation Forest — αν υπάρχει αρκετό δείγμα (αλλιώς καθαρά flags).
    if len(matrix) >= _MIN_IFOREST:
        try:
            from sklearn.ensemble import IsolationForest

            model = IsolationForest(n_estimators=150, random_state=42,
                                    contamination="auto")
            model.fit(matrix)
            scores = model.decision_function(matrix)  # μεγάλο = φυσιολογικό
            lo, hi = min(scores), max(scores)
            span = (hi - lo) or 1.0
            for r, s in zip(rows, scores):
                r["unusualness"] = round((hi - s) / span, 3)  # 1 = πιο unusual
            method = "deterministic flags + IsolationForest"
        except Exception as exc:  # noqa: BLE001 — ποτέ δεν σπάει
            logger.warning("anomaly: IsolationForest failed: {}", exc)
            method = "deterministic flags"
    else:
        method = "deterministic flags"

    flagged = [r for r in rows if r["flags"]]
    flagged.sort(key=lambda r: (
        -_severity_rank(r["flags"]),
        -(r.get("unusualness") or 0.0)))
    # + κορυφαία unusualness ΧΩΡΙΣ flags (μπορεί να κρύβουν άγνωστα patterns)
    no_flags = [r for r in rows if not r["flags"]]
    no_flags.sort(key=lambda r: -(r.get("unusualness") or 0.0))
    top_unusual = no_flags[:5]

    def _out(r: dict[str, Any]) -> dict[str, Any]:
        d = r["doc"]
        contractors = d.get("contractors") or []
        who = []
        for c in contractors[:2]:
            if isinstance(c, dict):
                who.append(str(c.get("name") or c.get("afm") or "").strip())
            elif c:
                who.append(str(c).strip())
        return {
            "adam": d.get("adam"),
            "title": (d.get("title") or "")[:140],
            "budget_eur": d.get("contract_budget"),
            "cost_eur": d.get("total_cost_without_vat"),
            "discount_pct": (round(_discount_pct(
                d.get("contract_budget"),
                d.get("total_cost_without_vat")) or 0.0, 1)),
            "organization": d.get("organization_name"),
            "contractors": [w for w in who if w],
            "signed_at": str(d.get("contract_signed_date"))[:10],
            "flags": r["flags"],
            "unusualness": r.get("unusualness"),
        }

    return {
        "items": ([_out(r) for r in flagged[:limit]]
                  + [dict(_out(r), unusual_only=True) for r in top_unusual]),
        "scanned": n_scan,
        "flagged": len(flagged),
        "days": days,
        "method": method,
        "disclaimer": _DISCLAIMER,
    }


_DISCLAIMER = ("Τα ευρήματα = στατιστικά ασυνήθιστα patterns, ΟΧΙ κατηγορίες. "
               "Η αξιολόγηση ανήκει στον άνθρωπο — εδώ δίνουμε τη σκυτάλη "
               "με αιτιολογία.")
