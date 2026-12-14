"""Ontology Runtime v1 — Functions + Actions + Audit (Palantir DNA #5!).

ΕΝΙΑΙΑ είσοδος στον «υπολογίσιμο κόσμο»:
  • FUNCTIONS: οι engines μας ως onomaσμένα, καλούμενα functions!
    (distress_probability, hidden_concentration, propagate_shock, ...)
    Καλούνται από: UI, API, Κάλχα, automation — ΙΔΙΑ υλοποίηση!
  • ACTIONS: first-class ενέργειες με PRECONDITIONS + EFFECTS + AUDIT!
    (approve_bid, record_outcome, ...) — «ο χρήστης αποφασίζει ΜΕΣΑ
    στο σύστημα και η απόφαση γράφεται πίσω στον κόσμο!»

ΜΟΝΟ ADDITIVE: wrap των υπαρχόντων — ΠΟΤΕ αλλαγή στη συμπεριφορά τους!
Κάθε action execution → AUDIT (actor/params/result/time!) στη νέα
collection «action_runs» — «ποιος ενέκρινε τι, πότε»!
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

RUNS = "action_runs"

# ── FUNCTIONS (οι engines μας — ονομασμένοι, ενιαία!) ──

async def _fn_distress(db: Any, org_id: Any, *, company_key: str = "",
                       **_kw: Any) -> dict[str, Any]:
    from backend.core.investsense.risk_bayes import \
        company_risk_probability
    return await company_risk_probability(db, company_key)


async def _fn_risk_direction(db: Any, org_id: Any, *, company_key: str = "",
                             **_kw: Any) -> dict[str, Any]:
    from backend.core.investsense.risk_direction import \
        company_risk_direction
    return await company_risk_direction(db, company_key) or {}


async def _fn_factors(db: Any, org_id: Any, *, company_key: str = "",
                      **_kw: Any) -> dict[str, Any]:
    from backend.core.investsense.factors import company_factor_profile
    return await company_factor_profile(db, company_key) or {}


async def _fn_hidden_concentration(db: Any, org_id: Any,
                                   **_kw: Any) -> dict[str, Any]:
    from backend.core.investsense.propagation import hidden_concentration
    return await hidden_concentration(db)


async def _fn_propagate_shock(db: Any, org_id: Any, *, contractor: str = "",
                              **_kw: Any) -> dict[str, Any]:
    from backend.core.investsense.propagation import propagate_shock
    return await propagate_shock(db, contractor) or {}


async def _fn_case(db: Any, org_id: Any, *, concept: str = "",
                   **_kw: Any) -> dict[str, Any]:
    from backend.core.investsense.case import build_case
    return await build_case(db, concept=concept)


async def _fn_portfolio(db: Any, org_id: Any, *, user_id: Any = None,
                        **_kw: Any) -> dict[str, Any]:
    from backend.core.investsense.portfolio import portfolio_view
    if user_id is None:
        return {"error": "Χρειάζεται user_id για portfolio."}
    return await portfolio_view(db, user_id)


async def _fn_resolve_object(db: Any, org_id: Any, *, type_name: str = "",
                             object_id: str = "", **_kw: Any) -> dict[str, Any]:
    from backend.core.investsense.registry import (object_links,
                                                   resolve_object)
    obj = await resolve_object(db, type_name, object_id)
    if obj is None:
        return {"error": f"Άγνωστο object: {type_name}:{object_id}"}
    links = await object_links(db, type_name, object_id)
    obj["relations"] = (links or {}).get("relations") or []
    return obj


FUNCTIONS: dict[str, dict[str, Any]] = {
    "distress_probability": {
        "description": "P(δυσχέρεια 12μ) με drivers (Bayesian!)",
        "inputs": ["company_key"], "handler": _fn_distress},
    "risk_direction": {
        "description": "Κατεύθυνση κινδύνου + flags",
        "inputs": ["company_key"], "handler": _fn_risk_direction},
    "factor_profile": {
        "description": "Εκθέσεις (energy/cyber/govt/leverage/concentration!)",
        "inputs": ["company_key"], "handler": _fn_factors},
    "hidden_concentration": {
        "description": "Μονόδρομοι + εξαρτημένοι φορείς (graph!)",
        "inputs": [], "handler": _fn_hidden_concentration},
    "propagate_shock": {
        "description": "Shock σε contractor → φορείς + € at risk!",
        "inputs": ["contractor"], "handler": _fn_propagate_shock},
    "case_summary": {
        "description": "Case υπόθεσης (concept → projects/stages/φορείς!)",
        "inputs": ["concept"], "handler": _fn_case},
    "portfolio_view": {
        "description": "Risk-adjusted pursuits + presales advice!",
        "inputs": ["user_id"], "handler": _fn_portfolio},
    "resolve_object": {
        "description": "Canonical object + relations (Company:key!)",
        "inputs": ["type_name", "object_id"], "handler": _fn_resolve_object},
}


def function_catalog() -> list[dict[str, Any]]:
    """Pure: το catalog των functions (testable!)."""
    return [{"name": n, "description": f["description"],
             "inputs": f["inputs"]}
            for n, f in sorted(FUNCTIONS.items())]


async def run_function(db: Any, org_id: Any, name: str,
                       params: dict[str, Any]) -> dict[str, Any]:
    """Ενιαία εκτέλεση function — από UI/API/Κάλχα/automation!"""
    spec = FUNCTIONS.get(name)
    if spec is None:
        return {"error": f"Άγνωστο function: {name}",
                "hint": "Δες το /functions catalog!"}
    try:
        t0 = time.perf_counter()
        out = await spec["handler"](db, org_id, **(params or {}))
        out = out if isinstance(out, dict) else {"result": out}
        out.setdefault("_function", name)
        out["_duration_ms"] = int((time.perf_counter() - t0) * 1000)
        return out
    except Exception as exc:  # noqa: BLE001 — ποτέ δεν σπάει
        return {"_function": name, "error": str(exc)[:300]}


# ── ACTIONS (first-class — preconditions + effects + audit!) ──

async def _pre_decision_exists(db: Any, org_id: Any, params: dict)         -> tuple[bool, str]:
    code = str(params.get("code") or "")
    if not code:
        return False, "Χρειάζεται code (DEC-...)!"
    d = await db["decisions"].find_one({"org_id": org_id, "code": code},
                                       {"_id": 1})
    return (True, "") if d else (False, f"Δεν βρέθηκε απόφαση {code}!")


async def _pre_not_decided(db: Any, org_id: Any, params: dict)         -> tuple[bool, str]:
    code = str(params.get("code") or "")
    d = await db["decisions"].find_one({"org_id": org_id, "code": code},
                                       {"human.decision": 1})
    decided = ((d or {}).get("human") or {}).get("decision")
    if decided:
        return False, f"Η απόφαση έχει ήδη ληφθεί: {decided}!"
    return True, ""


async def _ex_approve_bid(db: Any, org_id: Any, actor: Any,
                          params: dict) -> dict[str, Any]:
    from backend.core.investsense.decisions import decide
    ok = await decide(db, org_id, str(params.get("code")),
                      decision=str(params.get("decision") or "bid"),
                      reason=str(params.get("reason") or ""),
                      actor_id=actor, user_id=params.get("user_id"))
    return {"ok": bool(ok), "code": params.get("code")}


async def _pre_has_outcome_status(db: Any, org_id: Any, params: dict)         -> tuple[bool, str]:
    status = str(params.get("status") or "")
    if status not in ("won", "lost", "cancelled", "no_bid_taken",
                      "not_pursued"):
        return False, "Μη έγκυρο status!"
    return True, ""


async def _ex_record_outcome(db: Any, org_id: Any, actor: Any,
                             params: dict) -> dict[str, Any]:
    from backend.core.investsense.decisions import resolve_outcome
    val = params.get("value_eur")
    ok = await resolve_outcome(
        db, org_id, str(params.get("code")),
        status=str(params.get("status")),
        value_eur=(float(val) if val is not None else None),
        notes=str(params.get("notes") or ""),
        user_id=params.get("user_id"))
    return {"ok": bool(ok), "code": params.get("code")}


ACTIONS: dict[str, dict[str, Any]] = {
    "approve_bid": {
        "description": "Ανθρώπινη απόφαση σε Decision (bid/no-bid!)",
        "params": ["code", "decision", "reason"],
        "preconditions": [_pre_decision_exists, _pre_not_decided],
        "execute": _ex_approve_bid},
    "record_outcome": {
        "description": "Τελικό outcome (won/lost!) → Decision Analytics!",
        "params": ["code", "status", "value_eur", "notes"],
        "preconditions": [_pre_decision_exists, _pre_has_outcome_status],
        "execute": _ex_record_outcome},
}


def action_catalog() -> list[dict[str, Any]]:
    """Pure: το catalog των actions (testable!)."""
    return [{"name": n, "description": a["description"],
             "params": a["params"],
             "preconditions": len(a["preconditions"])}
            for n, a in sorted(ACTIONS.items())]


async def execute_action(db: Any, org_id: Any, actor: Any, name: str,
                         params: dict[str, Any]) -> dict[str, Any]:
    """Preconditions → execute → AUDIT. Ο χρήστης ενεργεί ΜΕΣΑ στο σύστημα!"""
    spec = ACTIONS.get(name)
    now = datetime.now(timezone.utc)
    if spec is None:
        return {"error": f"Άγνωστο action: {name}"}
    for pre in spec["preconditions"]:
        try:
            ok, reason = await pre(db, org_id, params or {})
        except Exception as exc:  # noqa: BLE001
            ok, reason = False, f"precondition error: {exc}"[:200]
        if not ok:
            await db[RUNS].insert_one({
                "org_id": org_id, "actor": actor, "action": name,
                "params": params, "ok": False, "error": reason, "at": now})
            return {"error": reason, "action": name,
                    "preconditions_passed": False}
    t0 = time.perf_counter()
    try:
        result = await spec["execute"](db, org_id, actor, params or {})
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "error": str(exc)[:300]}
    # 📋 AUDIT — πάντα!
    await db[RUNS].insert_one({
        "org_id": org_id, "actor": actor, "action": name, "params": params,
        "ok": bool(result.get("ok")), "result": result, "at": now,
        "duration_ms": int((time.perf_counter() - t0) * 1000)})
    return {"action": name, "preconditions_passed": True, **result}
