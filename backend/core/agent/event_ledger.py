"""Immutable Event Ledger — ο πυρήνας του B2G OS (Φάση Α, Ε1).

Κάθε γεγονός του δημόσιου κύκλου γίνεται append-only event με provenance.
Ο υπάρχων 30λεπτος rebuild ΜΕΝΕΙ ως είναι (fallback) — το ledger
καταγράφει ΠΑΡΑΛΛΗΛΑ, idempotent, χωρίς καμία αλλαγή συμπεριφοράς.
Αργότερα (Ε2) ο γράφος θα ΠΑΡΑΓΕΤΑΙ από replay των events.

Ασφάλεια:
- fingerprint dedup: το ίδιο γεγονός δεν γράφεται ποτέ δύο φορές.
- fail-safe: κάθε writer τυλίγεται σε try/except από τους callers —
  αποτυχία του ledger ΔΕΝ σπάει ποτέ τον crawl κύκλο.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from typing import Any

COLLECTION = "events"

# Private event types may carry user decisions, payment amounts or tenant
# context. They remain in the ledger for internal audit but are excluded from
# global event APIs and webhooks.
PRIVATE_EVENT_TYPES = frozenset({
    "payment",
    "typed_action_proposal",
    "contract_payment",
    "bid_transition",
    "contract_transition",
})


def is_public_event_type(event_type: str | None) -> bool:
    return (event_type or "") not in PRIVATE_EVENT_TYPES

from backend.db.mongo import get_db

EVENT_TYPES = {
    "funding_decision",
    "inclusion",
    "proclamation",
    "contract_signed",
    "contract_modified",
    "payment",
    "expiry",
    "renewal",
    "authority_feedback",
    "stage_transition",
    "typed_action_proposal",
    # InvestSense (Phase 1) — early investment signals
    "investment_signal_created",
    "investment_signal_changed",
    "investment_stage_changed",
    "fdi_rule_changed",
}


def _fingerprint(event_type: str, entity: str, refs: list[str],
                 payload: dict[str, Any], org_id: Any = None) -> str:
    """Σταθερό αποτύπωμα συμβάντος — ίδιο συμβάν = ίδιο hash."""
    h = hashlib.sha256()
    h.update(event_type.encode())
    h.update(b"|")
    h.update(entity.encode())
    h.update(b"|")
    h.update("|".join(sorted(refs)).encode())
    h.update(b"|")
    if org_id is not None:
        h.update(str(org_id).encode())
        h.update(b"|")
    h.update(str(sorted(payload.items())).encode())
    return h.hexdigest()[:32]


def _chain_hash(prev_hash: str, fingerprint: str, occurred_iso: str,
                entity: str, event_type: str, source: str,
                refs: list[str], payload: dict[str, Any],
                org_id: Any = None, user_id: Any = None) -> str:
    """Ο hash του γεγονότος μέσα στην αλυσίδα — δεσμεύει το προηγούμενο
    γεγονός ΚΑΙ ολόκληρο το δικό του περιεχόμενο (payload/refs).
    Tamper-evident: όποιος αλλάξει ένα γεγονός, σπάει όλα τα επόμενα."""
    h = hashlib.sha256()
    h.update((prev_hash or "").encode())
    h.update(b"|")
    h.update(fingerprint.encode())
    h.update(b"|")
    h.update(occurred_iso.encode())
    h.update(b"|")
    h.update(entity.encode())
    h.update(b"|")
    h.update(event_type.encode())
    h.update(b"|")
    h.update(source.encode())
    h.update(b"|")
    h.update(json.dumps(sorted(refs), default=str).encode())
    h.update(b"|")
    h.update(json.dumps(payload, sort_keys=True, default=str).encode())
    # Backward-compatible: old/public events have no tenant scope and must keep
    # verifying against the original chain hash.
    if org_id is not None or user_id is not None:
        h.update(b"|")
        h.update(str(org_id or "").encode())
        h.update(b"|")
        h.update(str(user_id or "").encode())
    return h.hexdigest()


async def record_event(
    *,
    event_type: str,
    entity: str,
    refs: list[str] | None = None,
    payload: dict[str, Any] | None = None,
    source: str = "system",
    occurred_at: datetime | None = None,
    org_id: Any = None,
    user_id: Any = None,
) -> str | None:
    """Καταγράφει append-only event. Idempotent: επιστρέφει None αν
    υπάρχει ήδη το ίδιο γεγονός (fingerprint)."""
    if event_type not in EVENT_TYPES:
        raise ValueError(f"Άγνωστος event type: {event_type}")
    db = get_db()
    refs = [str(r) for r in (refs or []) if r]
    payload = payload or {}
    from bson import ObjectId

    org_ref = None
    if org_id is not None:
        org_ref = ObjectId(str(org_id)) if ObjectId.is_valid(str(org_id)) else str(org_id)
    fp = _fingerprint(event_type, entity, refs, payload, org_ref)
    existing = await db[COLLECTION].find_one({"fingerprint": fp}, {"_id": 1})
    if existing:
        return None
    occurred = occurred_at or datetime.now(timezone.utc)
    # ΚΑΝΟΝΙΚΟΠΟΙΗΣΗ ΣΕ UTC: το hash δεσμεύει το isoformat του χρόνου —
    # αν το occurred_at έρθει με άλλο timezone (π.χ. +03:00 από pandas
    # Timestamp του graph), η Mongo το αποθηκεύει σε UTC και το verify
    # έβλεπε ΔΙΑΦΟΡΕΤΙΚΟ string → ψευδές «σπασμένη αλυσίδα» (φιξ 16/9).
    if occurred.tzinfo is not None:
        occurred = occurred.astimezone(timezone.utc)
    else:
        occurred = occurred.replace(tzinfo=timezone.utc)
    prev = await db[COLLECTION].find_one(
        {"hash": {"$exists": True}},
        {"hash": 1}, sort=[("created_at", -1), ("fingerprint", 1)])
    prev_hash = str(prev.get("hash") or "") if prev else ""
    doc = {
        "fingerprint": fp,
        "event_type": event_type,
        "entity": entity,
        "refs": refs,
        "payload": payload,
        "source": source,
        "occurred_at": occurred,
        "org_id": org_ref,
        "user_id": user_id,
        "created_at": datetime.now(timezone.utc),
        "prev_hash": prev_hash,
        "hash": _chain_hash(prev_hash, fp, occurred.isoformat(),
                            entity, event_type, source, refs, payload,
                            org_ref, user_id),
    }
    try:
        await db[COLLECTION].insert_one(doc)
    except Exception:  # noqa: BLE001 — duplicate key race: ήδη γράφτηκε
        return None
    # Φάση Β2: ειδοποίηση webhooks — fire-and-forget, fail-safe. Ο πυρήνας
    # ΠΟΤΕ δεν περιμένει· αν δεν υπάρχουν registrations, είναι no-op.
    try:
        from backend.core.agent.webhooks import dispatch_async

        await dispatch_async(doc)
    except Exception:  # noqa: BLE001
        pass
    return fp


async def events_since(
    since: datetime,
    *,
    event_type: str | None = None,
    entity: str | None = None,
    limit: int = 200,
    include_private: bool = False,
) -> list[dict[str, Any]]:
    """«Τι άλλαξε από τότε» — το diff του πυρήνα, read-only."""
    q: dict[str, Any] = {"created_at": {"$gte": since}}
    if event_type:
        if not include_private and not is_public_event_type(event_type):
            return []
        q["event_type"] = event_type
    elif not include_private:
        q["event_type"] = {"$nin": sorted(PRIVATE_EVENT_TYPES)}
    if entity:
        q["entity"] = entity
    db = get_db()
    cursor = db[COLLECTION].find(q).sort("created_at", -1).limit(limit)
    out = []
    async for d in cursor:
        if not include_private and not is_public_event_type(d.get("event_type")):
            continue
        d.pop("_id", None)
        d.pop("fingerprint", None)
        # Public event API does not expose tenant identifiers.
        d.pop("org_id", None)
        d.pop("user_id", None)
        if isinstance(d.get("occurred_at"), datetime):
            d["occurred_at"] = d["occurred_at"].isoformat()
        if isinstance(d.get("created_at"), datetime):
            d["created_at"] = d["created_at"].isoformat()
        out.append(d)
    return out


async def events_since_stats(since: datetime,
                             *, include_private: bool = False) -> dict[str, int]:
    """Πλήθος γεγονότων ανά τύπο από `since` — για «τι άλλαξε» σε <1s."""
    db = get_db()
    match: dict[str, Any] = {"created_at": {"$gte": since}}
    if not include_private:
        match["event_type"] = {"$nin": sorted(PRIVATE_EVENT_TYPES)}
    pipeline = [
        {"$match": match},
        {"$group": {"_id": "$event_type", "n": {"$sum": 1}}},
    ]
    return {row["_id"]: int(row["n"]) async for row in db[COLLECTION].aggregate(pipeline)}


async def record_project_events(project: dict[str, Any]) -> int:
    """Καταγράφει events για ΕΝΑ έργο του γράφου (μετά το build).

    Μόνο append — δεν αλλάζει το project. Επιστρέφει πόσα ΝΕΑ events
    γράφτηκαν (τα υπόλοιπα ήταν ήδη καταγεγραμμένα — idempotent).
    """
    key = str(project.get("key") or "")
    if not key:
        return 0
    written = 0
    now = datetime.now(timezone.utc)

    # 1) Στάδια — ένα event ανά στάδιο (πηγή + κωδικός = ταυτότητα)
    for s in project.get("stage_history") or []:
        stage = s.get("stage")
        if not stage:
            continue
        src_id = str(s.get("source_id") or "")
        fp = await record_event(
            event_type="stage_transition",
            entity=key,
            refs=[src_id] if src_id else [],
            payload={
                "stage": stage,
                "source": s.get("source") or "system",
                "date": s.get("date").isoformat() if isinstance(s.get("date"), datetime) else None,
                "confidence": s.get("confidence"),
                "title": (s.get("title") or "")[:200],
            },
            source="project_graph",
            occurred_at=s.get("date") if isinstance(s.get("date"), datetime) else now,
        )
        if fp:
            written += 1

    # 2) Συμβάσεις
    for c in project.get("contracts") or []:
        adam = str(c.get("adam") or c.get("source_id") or "")
        if not adam:
            continue
        fp = await record_event(
            event_type="contract_signed",
            entity=key,
            refs=[adam],
            payload={
                "contractors": [str(x) for x in (c.get("contractors") or [])][:10],
                "value_eur": c.get("value_eur"),
                "signed_at": c.get("signed_at").isoformat()
                if isinstance(c.get("signed_at"), datetime) else None,
                "expiry": c.get("computed_expiry").isoformat()
                if isinstance(c.get("computed_expiry"), datetime) else None,
            },
            source="project_graph",
        )
        if fp:
            written += 1

    # 3) Πληρωμές (σύνοψη — η λεπτομέρεια ανά πληρωμή έρχεται με το backfill)
    pay = project.get("payments") or {}
    if isinstance(pay, dict) and pay.get("count"):
        fp = await record_event(
            event_type="payment",
            entity=key,
            refs=[],
            payload={
                "count": pay.get("count"),
                "total_paid_eur": pay.get("total_paid_eur"),
                "last_paid_at": pay.get("last_paid_at").isoformat()
                if isinstance(pay.get("last_paid_at"), datetime) else None,
            },
            source="project_graph",
        )
        if fp:
            written += 1

    return written


async def verify_ledger_integrity(limit: int = 10000) -> dict[str, Any]:
    """Επαληθεύει την hash chain — αν κάποιο γεγονός άλλαξε (tamper),
    ο έλεγχος βρίσκει πού έσπασε η αλυσίδα. Read-only.

    Περπατάει την αλυσίδα ξεκινώντας από το genesis (prev_hash="") —
    ντετερμινιστικά, ανεξάρτητα από ταξινομήσεις με ίσες ημερομηνίες.
    Γεγονότα χωρίς hash (προ της chain) μετριούνται ως `pre_chain`.
    """
    db = get_db()
    total_hashed = await db[COLLECTION].count_documents({"hash": {"$exists": True}})
    pre_chain = await db[COLLECTION].count_documents({"hash": {"$exists": False}})
    genesis = await db[COLLECTION].find_one(
        {"hash": {"$exists": True}, "prev_hash": ""},
        sort=[("created_at", 1)])
    if not genesis:
        return {"chain_events": 0, "pre_chain_events": pre_chain,
                "checked": 0, "intact": True, "broken_at": None,
                "total_hashed": total_hashed}

    checked = 0
    broken_at: str | None = None
    current: dict[str, Any] | None = genesis
    while current is not None and checked < limit:
        expected = _chain_hash(
            str(current.get("prev_hash") or ""),
            str(current.get("fingerprint") or ""),
            current.get("occurred_at").isoformat()
            if isinstance(current.get("occurred_at"), datetime)
            else str(current.get("occurred_at") or ""),
            str(current.get("entity") or ""),
            str(current.get("event_type") or ""),
            str(current.get("source") or ""),
            [str(r) for r in (current.get("refs") or [])],
            current.get("payload") or {},
            current.get("org_id"),
            current.get("user_id"),
        )
        checked += 1
        if not hmac.compare_digest(expected, str(current.get("hash") or "")):
            broken_at = str(current.get("entity") or current.get("_id"))
            break
        current = await db[COLLECTION].find_one({"prev_hash": expected})
    return {
        "chain_events": checked,
        "pre_chain_events": pre_chain,
        "checked": checked,
        "intact": broken_at is None,
        "broken_at": broken_at,
        "total_hashed": total_hashed,
    }


async def ledger_stats() -> dict[str, Any]:
    db = get_db()
    total = await db[COLLECTION].count_documents({})
    first = await db[COLLECTION].find_one({}, sort=[("created_at", 1)])
    last = await db[COLLECTION].find_one({}, sort=[("created_at", -1)])
    return {
        "total": total,
        "first_at": first.get("created_at").isoformat()
        if first and isinstance(first.get("created_at"), datetime) else None,
        "last_at": last.get("created_at").isoformat()
        if last and isinstance(last.get("created_at"), datetime) else None,
    }


def hours_ago(hours: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)


async def replay_timeline(entity: str) -> list[dict[str, Any]]:
    """Ξαναχτίζει το χρονολόγιο σταδίων ΕΝΟΣ έργου από τα events.

    Read-only — η «replay» όψη του πυρήνα. Ο rebuild παραμένει κύριος
    μέχρι αυτή η όψη να συμφωνεί 100% μαζί του (Ε2, DoD).
    """
    db = get_db()
    cursor = (db[COLLECTION].find({"entity": entity, "event_type": "stage_transition"})
              .sort("occurred_at", 1))
    out: list[dict[str, Any]] = []
    async for d in cursor:
        payload = d.get("payload") or {}
        out.append({
            "stage": payload.get("stage"),
            "source": payload.get("source"),
            "source_id": (d.get("refs") or [None])[0],
            "date": d.get("occurred_at"),
            "confidence": payload.get("confidence"),
            "title": payload.get("title"),
        })
    return out


async def compare_replay_vs_rebuild(limit: int = 100) -> dict[str, Any]:
    """Συγκρίνει την replay όψη με τα ζωντανά projects — πόσο συμφωνούν.

    Μετρική DoD Ε2: replay == rebuild.
    - multiset_match: τα ΙΔΙΑ στάδια (ανεξάρτητα σειράς — το live δεν
      είναι πάντα χρονολογικά ταξινομημένο).
    - ordered_match: πλήρης ισότητα με τη σειρά.
    Read-only — δεν αλλάζει τίποτα.
    """
    from collections import Counter

    db = get_db()
    cursor = db["projects"].find(
        {}, {"key": 1, "stage_history": 1}).sort("last_seen", -1).limit(limit)
    multiset_matched = 0
    ordered_matched = 0
    checked = 0
    mismatches: list[dict[str, Any]] = []
    async for p in cursor:
        key = str(p.get("key") or "")
        if not key:
            continue
        live_stages = [s.get("stage") for s in (p.get("stage_history") or [])]
        replay = await replay_timeline(key)
        replay_stages = [s.get("stage") for s in replay]
        checked += 1
        if Counter(live_stages) == Counter(replay_stages):
            multiset_matched += 1
        if live_stages == replay_stages:
            ordered_matched += 1
        elif len(mismatches) < 5:
            mismatches.append({
                "key": key,
                "live": live_stages[-8:],
                "replay": replay_stages[-8:],
            })
    return {
        "checked": checked,
        "multiset_matched": multiset_matched,
        "multiset_rate": round(multiset_matched / checked, 4) if checked else 0.0,
        "ordered_matched": ordered_matched,
        "ordered_rate": round(ordered_matched / checked, 4) if checked else 0.0,
        "mismatches": mismatches[:5],
    }
