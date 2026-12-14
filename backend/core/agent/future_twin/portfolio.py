"""Portfolio Brain v1 (Phase 7) — ντετερμινιστικός constrained optimizer.

«Δεδομένων περιορισμένων πόρων, ποιες προετοιμασίες να χρηματοδοτήσω;»

Αλγόριθμος: 0/1 knapsack με dynamic programming πάνω σε κόστος
προετοιμασίας vs αναμενόμενη συνεισφορά — ντετερμινιστικός, auditable,
αναπαραγώγιμος (spec §9: «Identical inputs produce identical results»).

Τιμιότητα: twins με abstained πεδία ΔΕΝ μπαίνουν σε αριθμητική
βελτιστοποίηση — μπαίνουν σε «deferred: ανεπαρκή δεδομένα». Οι υποθέσεις
(margin, win-prob) δηλώνονται ρητά και είναι configurable.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.db.mongo import get_db

RUNS = "portfolio_runs"

DEFAULT_ASSUMPTIONS = {
    "margin_pct": 10.0,      # περιθώριο συνεισφοράς % επί της αξίας
    "win_prob_formula": "0.2 + 0.4 * readiness",
    "prep_cost_pct": 2.0,    # κόστος προετοιμασίας % επί της αξίας
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expected_value(twin: dict[str, Any], analysis: dict[str, Any],
                    assumptions: dict[str, float]) -> float | None:
    fields = twin.get("fields") or {}
    budget = fields.get("budget") or {}
    bv = budget.get("value") or {}
    if budget.get("abstained") or not bv.get("last"):
        return None
    readiness = float(analysis.get("overall_readiness") or 0.0)
    win_prob = 0.2 + 0.4 * readiness
    margin = assumptions["margin_pct"] / 100.0
    return float(bv["last"]) * win_prob * margin


def _prep_cost(twin: dict[str, Any], ev: float,
               assumptions: dict[str, float]) -> float:
    # κόστος προετοιμασίας — προεπιλογή: % της αξίας (assumption)
    return ev * (assumptions["prep_cost_pct"] / 100.0)


_MAX_UNITS = 20_000  # άνω όριο κυττάρων DP — φράσσει χρόνο/μνήμη


def _knapsack(items: list[dict[str, Any]], capacity: float) -> tuple[list[int], float]:
    """0/1 knapsack — DP ακριβής, ντετερμινιστικός.

    Το scale προσαρμόζεται ώστε τα κύτταρα DP να μένουν ≤ _MAX_UNITS:
    μικρά budgets κρατούν ακρίβεια λεπτού (scale=100), μεγάλα πέφτουν
    στα € — ίδια inputs δίνουν ίδια αποτελέσματα, με φραγμένο χρόνο/μνήμη.
    (Regression: το default budget €20.000 του UI έφτιαχνε 2.000.000
    κύτταρα/λίστες και κόλλαγε τον worker → SIGKILL.)
    """
    scale = 100.0  # ακρίβεια 0.01€
    cap = max(0, int(round(capacity * scale)))
    if cap > _MAX_UNITS:
        scale = _MAX_UNITS / capacity if capacity > 0 else scale
        cap = _MAX_UNITS
    costs = [max(0, int(round(i["prep_cost"] * scale))) for i in items]
    values = [max(0, int(round(i["ev"] * scale))) for i in items]
    n = len(items)
    dp = [0] * (cap + 1)
    take = [bytearray(cap + 1) for _ in range(n)]
    for idx in range(n):
        c_i = costs[idx]
        if c_i > cap:
            continue
        v_i = values[idx]
        tk = take[idx]
        for c in range(cap, c_i - 1, -1):
            cand = dp[c - c_i] + v_i
            if cand > dp[c]:
                dp[c] = cand
                tk[c] = 1
    c = cap
    chosen: list[int] = []
    for idx in range(n - 1, -1, -1):
        if take[idx][c]:
            chosen.append(idx)
            c -= costs[idx]
    chosen.reverse()
    return chosen, dp[cap] / scale


async def run_portfolio_optimizer(
    user_id: Any,
    *,
    prep_budget_eur: float | None = None,
    max_bids: int = 10,
) -> dict[str, Any]:
    """Εκτελεί τη βελτιστοποίηση χαρτοφυλακίου για τον χρήστη.

    Όλα τα inputs configurable — τα defaults είναι ρητές υποθέσεις.
    """
    db = get_db()
    analyses = await db["capability_analyses"].find({"user_id": user_id}).to_list(2000)
    by_twin = {a["twin_key"]: a for a in analyses}
    twins = await db["future_twins"].find({"status": "ACTIVE"}).to_list(2000)

    items: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    assumptions = dict(DEFAULT_ASSUMPTIONS)

    for t in twins:
        a = by_twin.get(t["key"])
        if not a:
            deferred.append({"key": t["key"],
                             "title": (t.get("project_title") or "")[:80],
                             "reason": "χωρίς capability analysis"})
            continue
        ev = _expected_value(t, a, assumptions)
        if ev is None:
            deferred.append({"key": t["key"],
                             "title": (t.get("project_title") or "")[:80],
                             "reason": "ανεπαρκή δεδομένα (abstained πεδία) — τίμια εξαίρεση"})
            continue
        items.append({
            "key": t["key"],
            "title": (t.get("project_title") or "")[:100],
            "ev": round(ev, 2),
            "prep_cost": round(_prep_cost(t, ev, assumptions), 2),
            "readiness": a.get("overall_readiness") or 0.0,
            "budget": (t.get("fields") or {}).get("budget", {}).get("value", {}).get("last"),
        })

    # Σειρά: πρώτα κατά αναμενόμενη αξία (ντετερμινιστικό tiebreak: key)
    items.sort(key=lambda i: (-i["ev"], i["key"]))
    if prep_budget_eur is None:
        # default capacity: 20% του αθροίσματος των prep costs
        prep_budget_eur = round(sum(i["prep_cost"] for i in items) * 0.2, 2) \
            if items else 0.0

    selected_idx, total_ev = _knapsack(items, prep_budget_eur)
    selected = [items[i] for i in selected_idx][:max_bids]
    selected_keys = {s["key"] for s in selected}
    excluded = [i for i in items if i["key"] not in selected_keys]

    run_doc = {
        "user_id": user_id,
        "run_at": _now(),
        "inputs": {
            "prep_budget_eur": prep_budget_eur,
            "max_bids": max_bids,
            "assumptions": assumptions,
            "candidates": len(items),
        },
        "output": {
            "selected": selected,
            "deferred": deferred,
            "excluded": excluded,
            "total_expected_value": round(total_ev, 2),
            "total_prep_cost": round(sum(s["prep_cost"] for s in selected), 2),
        },
        "deterministic_hash": _hash_output(selected, deferred, assumptions),
    }
    await db[RUNS].update_one(
        {"user_id": user_id, "run_at": run_doc["run_at"]},
        {"$set": run_doc}, upsert=True)

    out = dict(run_doc["output"])
    out["inputs"] = run_doc["inputs"]
    out["run_at"] = run_doc["run_at"].isoformat()
    out["note"] = (
        "Βελτιστοποίηση με ρητές υποθέσεις (margin, win-prob formula, prep cost %). "
        "Τα «deferred» δεν έχουν αρκετά δεδομένα — τίμια εξαίρεση, όχι απόφαση. "
        "Καμία σύσταση δεν είναι εγγύηση."
    )
    return out


def _hash_output(selected: list[dict[str, Any]], deferred: list[dict[str, Any]],
                 assumptions: dict[str, float]) -> str:
    import hashlib
    import json

    payload = json.dumps({"s": selected, "d": deferred, "a": assumptions},
                         ensure_ascii=False, default=str, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


async def list_runs(user_id: Any, *, limit: int = 10) -> list[dict[str, Any]]:
    db = get_db()
    cursor = db[RUNS].find({"user_id": user_id}).sort("run_at", -1).limit(limit)
    out = []
    async for d in cursor:
        d.pop("_id", None)
        if isinstance(d.get("run_at"), datetime):
            d["run_at"] = d["run_at"].isoformat()
        out.append(d)
    return out
