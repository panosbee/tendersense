"""Auto-outcome closer — πραγματικά won/awarded χωρίς αναμονή χρήστη.

Join chain (γιατί το notice_adam είναι σπάνιο — 0.6%):
  tender.source_id (PROC ΑΔΑΜ)
    ← auction.refs.notice_adam            (2.479/3.973 auctions)
    ← auction ΑΔΑΜ (AWRD)
    ← contract.refs.auction_adam          (523k/606k contracts!)
    (+ direct: contract.refs.notice_adam / diavgeia_ada / decision_ada / adam)

Αν ο νικητής έχει το ΑΦΜ του χρήστη → **auto won** (μόνο όταν το user_status
δεν είναι ρητή απόφαση: new/interested/drafted/submitted).
Αν νίκησε άλλος → **market_outcome=awarded_elsewhere** (ΔΕΝ αλλάζουμε το
user_status — δεν ξέρουμε αν συμμετείχε).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from loguru import logger

AUTO_LABEL_STATUSES = {"new", "interested", "drafted", "submitted"}
CONTRACT_PROJECTION = {
    "adam": 1, "refs": 1, "contractors": 1, "cancelled": 1,
    "contract_budget": 1, "total_cost_without_vat": 1,
}
_CHUNK = 300


def _value(doc: dict[str, Any]) -> float | None:
    for key in ("contract_budget", "total_cost_without_vat"):
        try:
            v = doc.get(key)
            if v is not None and float(v) > 0:
                return float(v)
        except (TypeError, ValueError):
            continue
    return None


def _as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v]
    return []


def link_auction_keys(auction: dict[str, Any]) -> tuple[str | None, list[str]]:
    """Pure: από auction → (notice ΑΔΑΜ του tender, contract ΑΔΑΜ keys)."""
    refs = auction.get("refs") or {}
    sid = str(refs.get("notice_adam") or "").strip() or None
    return sid, _as_list(refs.get("contract_adam"))


def decide_outcome(
    contracts: list[dict[str, Any]], user_vat: str | None,
) -> dict[str, Any] | None:
    """Pure: από τις συμβάσεις της προκήρυξης → won / awarded_elsewhere."""
    if not contracts or not user_vat:
        return None
    vat = str(user_vat).strip()
    for c in contracts:
        if c.get("cancelled"):
            continue
        for con in c.get("contractors") or []:
            if str(con.get("vat_number") or "").strip() == vat:
                return {
                    "outcome": "won",
                    "winner_name": con.get("name"),
                    "winner_vat": vat,
                    "contract_adam": c.get("adam"),
                    "value_eur": _value(c),
                }
    for c in contracts:
        if c.get("cancelled"):
            continue
        cons = c.get("contractors") or []
        if cons:
            con = cons[0]
            return {
                "outcome": "awarded_elsewhere",
                "winner_name": con.get("name"),
                "winner_vat": con.get("vat_number"),
                "contract_adam": c.get("adam"),
                "value_eur": _value(c),
            }
    return None


def _direct_keys(contract: dict[str, Any]) -> set[str]:
    refs = contract.get("refs") or {}
    keys = {str(contract.get("adam") or "")}
    for k in ("notice_adam", "auction_adam", "request_adam",
              "diavgeia_ada", "decision_ada"):
        keys.update(_as_list(refs.get(k)))
    keys.discard("")
    return keys


def _chunks(items: list[str], size: int = _CHUNK) -> Iterable[list[str]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


async def _collect_contracts(
    db: Any, source_ids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """Επιστρέφει source_id → συμβάσεις (μέσω auction chain + direct refs)."""
    sid_set = set(source_ids)
    auction_to_sid: dict[str, str] = {}
    contract_key_to_sid: dict[str, str] = {}

    for part in _chunks(source_ids):
        async for a in db["kimdis_auctions"].find(
                {"refs.notice_adam": {"$in": part}, "cancelled": False},
                {"adam": 1, "refs": 1}):
            sid, contract_keys = link_auction_keys(a)
            if not sid or sid not in sid_set:
                continue
            adam = str(a.get("adam") or "")
            if adam:
                auction_to_sid[adam] = sid
            for ck in contract_keys:
                contract_key_to_sid[ck] = sid

    contracts_by_adam: dict[str, dict[str, Any]] = {}
    clauses: list[dict[str, Any]] = []
    auction_ids = list(auction_to_sid)
    for part in _chunks(auction_ids):
        clauses.append({"refs.auction_adam": {"$in": part}})
    for part in _chunks(list(contract_key_to_sid)):
        clauses.append({"adam": {"$in": part}})
    for part in _chunks(source_ids):
        clauses.extend([
            {"refs.notice_adam": {"$in": part}},
            {"refs.request_adam": {"$in": part}},
            {"refs.diavgeia_ada": {"$in": part}},
            {"refs.decision_ada": {"$in": part}},
            {"adam": {"$in": part}},
        ])
    for clause in clauses:
        async for c in db["kimdis_contracts"].find(
                {**clause, "cancelled": False}, CONTRACT_PROJECTION):
            adam = str(c.get("adam") or "")
            if adam:
                contracts_by_adam.setdefault(adam, c)

    by_sid: dict[str, list[dict[str, Any]]] = {}
    for c in contracts_by_adam.values():
        sids: set[str] = set()
        for key in _direct_keys(c):
            if key in sid_set:
                sids.add(key)
        for akey in _as_list((c.get("refs") or {}).get("auction_adam")):
            sid = auction_to_sid.get(akey)
            if sid:
                sids.add(sid)
        ckey = contract_key_to_sid.get(str(c.get("adam") or ""))
        if ckey:
            sids.add(ckey)
        for sid in sids:
            by_sid.setdefault(sid, []).append(c)
    return by_sid


async def close_outcomes_for_user(
    db: Any, user_doc: dict[str, Any], *, apply: bool = True, limit: int = 800,
) -> dict[str, int]:
    vat = (user_doc.get("vat_number") or "").strip()
    stats = {"scanned": 0, "won": 0, "awarded_elsewhere": 0, "skipped_no_vat": 0}
    if not vat:
        stats["skipped_no_vat"] = 1
        return stats

    matches = [m async for m in db["matches"].find(
        {"user_id": user_doc["_id"], "product_deleted_at": None,
         "tender_source_id": {"$ne": None}},
        {"user_status": 1, "tender_source": 1, "tender_source_id": 1,
         "auto_labeled": 1, "market_outcome": 1},
    ).limit(limit)]
    source_ids = sorted({str(m.get("tender_source_id")) for m in matches
                         if m.get("tender_source_id")})
    if not source_ids:
        return stats
    stats["scanned"] = len(matches)

    by_sid = await _collect_contracts(db, source_ids)

    now = datetime.now(timezone.utc)
    for m in matches:
        sid = str(m.get("tender_source_id"))
        decision = decide_outcome(by_sid.get(sid, []), vat)
        if not decision:
            continue
        update: dict[str, Any] = {}
        if decision["outcome"] == "won":
            if m.get("user_status") in AUTO_LABEL_STATUSES:
                update.update({
                    "user_status": "won",
                    "user_feedback_at": now,
                    "auto_labeled": True,
                    "outcome_source": "kimdis_auto",
                    "outcome_contract_adam": decision["contract_adam"],
                    "outcome_value_eur": decision["value_eur"],
                })
                stats["won"] += 1
            else:
                continue  # ρητή απόφαση χρήστη — δεν την πατάμε
        else:
            if m.get("market_outcome") == "awarded_elsewhere":
                continue
            update.update({
                "market_outcome": "awarded_elsewhere",
                "market_winner_name": decision["winner_name"],
                "market_winner_vat": decision["winner_vat"],
                "market_contract_adam": decision["contract_adam"],
                "market_value_eur": decision["value_eur"],
                "market_outcome_at": now,
            })
            stats["awarded_elsewhere"] += 1
        if apply and update:
            update["updated_at"] = now
            await db["matches"].update_one({"_id": m["_id"]}, {"$set": update})
    return stats


async def close_outcomes_all(db: Any, *, apply: bool = True) -> dict[str, int]:
    total = {"users": 0, "scanned": 0, "won": 0, "awarded_elsewhere": 0,
             "skipped_no_vat": 0}
    cursor = db["users"].find(
        {"vat_number": {"$nin": [None, ""]}, "active": {"$ne": False}},
        {"_id": 1, "vat_number": 1},
    )
    async for user in cursor:
        try:
            stats = await close_outcomes_for_user(db, user, apply=apply)
        except Exception as exc:  # noqa: BLE001 — ένας χρήστης δεν ρίχνει το job
            logger.warning("outcome closer failed for {}: {}", user.get("_id"), exc)
            continue
        total["users"] += 1
        for k in ("scanned", "won", "awarded_elsewhere", "skipped_no_vat"):
            total[k] += stats.get(k, 0)
    logger.info("match outcomes closer: {}", total)
    return total
