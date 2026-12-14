"""Decision Objects — κάθε απόφαση = first-class object (Palantir DNA #1!).

BID_NO_BID (v1): κάθε bid report → Decision Object: AI recommendation +
human decision + outcome + analytics! «Ποιοι managers outperform το model;»

ΜΟΝΟ ADDITIVE: νέα collection (`decisions`) — καμία αλλαγή σε υπάρχοντα!
Σε κάθε βήμα: try/except (fail-safe — ΠΟΤΕ δεν σπάει τη ροή των agents!).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

COLLECTION = "decisions"
COUNTERS = "counters"

DECISION_TYPES = ("BID_NO_BID", "MANDATE_APPROVE", "TRADE_APPROVE",
                  "COVENANT_WAIVER", "OTHER")
OUTCOME_STATUSES = ("pending", "won", "lost", "cancelled", "no_bid_taken",
                    "not_pursued")


def code_format(seq: int) -> str:
    """Pure: DEC-00001 (testable!)."""
    return f"DEC-{int(seq):05d}"


async def next_code(db: Any) -> str:
    """Atomic sequential code (global!)."""
    doc = await db[COUNTERS].find_one_and_update(
        {"_id": "decision_seq"}, {"$inc": {"seq": 1}},
        upsert=True, return_document=True)
    # περίπτωση που μόλις δημιουργήθηκε (χωρίς seq) — ξανα-αύξησε!
    seq = int((doc or {}).get("seq") or 0)
    if seq == 0:
        doc = await db[COUNTERS].find_one_and_update(
            {"_id": "decision_seq"}, {"$inc": {"seq": 1}},
            upsert=True, return_document=True)
        seq = int((doc or {}).get("seq") or 1)
    return code_format(seq)


async def record_bid_decision(db: Any, report: dict[str, Any], *,
                              org_id: Any = None, user_id: Any = None,
                              tender: dict[str, Any] | None = None) -> str | None:
    """Auto-create από bid_no_bid report (ΓΙΑ ΟΛΟΥΣ: org ή user scope!).

    Suppliers (χωρίς org!) → user_id scope — οι αποφάσεις ΔΕΝ χάνονται!"""
    payload = report.get("payload") or {}
    recommended = payload.get("decision")
    if not recommended:
        return None
    subject_id = str((tender or {}).get("id") or report.get("tender_id") or "")
    title = str((tender or {}).get("title") or "")[:200]
    now = datetime.now(timezone.utc)
    scope = ({"org_id": org_id} if org_id is not None
             else {"user_id": user_id, "org_id": None})
    existing = await db[COLLECTION].find_one(
        {**scope, "type": "BID_NO_BID", "subject.id": subject_id},
        {"code": 1})
    fields = {
        "org_id": org_id,
        "user_id": user_id,
        "type": "BID_NO_BID",
        "subject": {"kind": "tender", "id": subject_id, "title": title,
                    # 🧠 Ontology ref (typed object — Palantir DNA!)
                    "object_ref": f"Tender:{subject_id}"},
        # 🕐 Temporal (bitemporal — πότε το μάθαμε vs πότε ίσχυε!)
        "temporal": {
            "observed_at": now,
            "valid_from": None,   # γεμίζει όταν αποφασίσει ο άνθρωπος!
            "valid_to": None,
        },
        # ❓ Lineage (why do we believe — το endpoint /lineage το ξεδιπλώνει!)
        "lineage_kind": "decision",
        "ai": {
            "recommended": recommended,
            "confidence": payload.get("confidence"),
            "score": payload.get("decision_score"),
            "summary": str(payload.get("summary_gr") or "")[:400],
            "model_version": "bid-no-bid/1",
        },
        "inputs": {
            "compliance_score": payload.get("compliance_score"),
            "product_match": payload.get("product_match_score"),
            "readiness": payload.get("readiness_score"),
            "win_probability": payload.get("win_probability_hint"),
            "commercial": payload.get("commercial_score"),
        },
        "evidence": {"source_report_ids": payload.get("source_report_ids") or []},
        "updated_at": now,
    }
    if existing:
        await db[COLLECTION].update_one({"code": existing["code"]},
                                        {"$set": fields})
        return existing["code"]
    code = await next_code(db)
    fields.update({
        "code": code,
        # 🕐 ΜΟΝΟ στο insert — το update ΔΕΝ τα αγγίζει (retro preservation!)
        "recorded_retrospectively": False,
        "decision_time": now,
        "created_by": user_id,
        "human": {"decision": None, "reason": "", "actor": None,
                  "decided_at": None},
        "outcome": {"status": "pending", "value_eur": None,
                    "resolved_at": None, "notes": ""},
        "created_at": now,
    })
    await db[COLLECTION].insert_one(fields)
    return code


async def decide(db: Any, org_id: Any, code: str, *, decision: str,
                 reason: str = "", actor_id: Any = None,
                 user_id: Any = None) -> bool:
    """Human decision πάνω σε Decision Object (org- or user-scoped)."""
    now = datetime.now(timezone.utc)
    if org_id is not None:
        q = {"org_id": org_id, "code": code}
    elif user_id is not None:
        q = {"user_id": user_id, "org_id": None, "code": code}
    else:
        return False
    res = await db[COLLECTION].update_one(
        q,
        {"$set": {"human": {"decision": str(decision)[:40],
                            "reason": str(reason)[:500],
                            "actor": actor_id, "decided_at": now},
                  # 🕐 valid_from = από πότε ισχύει η απόφαση (bitemporal!)
                  "temporal.valid_from": now,
                  "updated_at": now}})
    return bool(res.modified_count or res.matched_count)


async def resolve_outcome(db: Any, org_id: Any, code: str, *,
                          status: str, value_eur: float | None = None,
                          notes: str = "", user_id: Any = None) -> bool:
    """Τελικό αποτέλεσμα (org- or user-scoped)."""
    if status not in OUTCOME_STATUSES:
        return False
    if org_id is not None:
        q = {"org_id": org_id, "code": code}
    elif user_id is not None:
        q = {"user_id": user_id, "org_id": None, "code": code}
    else:
        return False
    now = datetime.now(timezone.utc)
    res = await db[COLLECTION].update_one(
        q,
        {"$set": {"outcome": {"status": status,
                              "value_eur": value_eur,
                              "resolved_at": now,
                              "notes": str(notes)[:300]},
                  "temporal.valid_to": now,
                  "updated_at": now}})
    return bool(res.modified_count or res.matched_count)


async def list_decisions(db: Any, org_id: Any = None, *,
                         user_id: Any = None, status: str = "",
                         limit: int = 50) -> list[dict[str, Any]]:
    q: dict[str, Any] = ({"org_id": org_id} if org_id is not None
                         else {"user_id": user_id, "org_id": None})
    if status:
        q["outcome.status"] = status
    out: list[dict[str, Any]] = []
    async for d in db[COLLECTION].find(q).sort("created_at", -1) \
            .limit(max(1, min(int(limit or 50), 200))):
        for k in ("_id", "org_id", "created_by"):
            if d.get(k) is not None:
                d[k] = str(d[k])
        for k in ("created_at", "updated_at"):
            if isinstance(d.get(k), datetime):
                d[k] = d[k].isoformat()
        h = d.get("human") or {}
        if isinstance(h.get("decided_at"), datetime):
            h["decided_at"] = h["decided_at"].isoformat()
        o = d.get("outcome") or {}
        if isinstance(o.get("resolved_at"), datetime):
            o["resolved_at"] = o["resolved_at"].isoformat()
        if h.get("actor") is not None:
            h["actor"] = str(h["actor"])
        out.append(d)
    return out


def analytics_from(decisions: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure: Decision Analytics (testable!) — accuracy/outcomes/ROI/actors."""
    total = len(decisions)
    decided = [d for d in decisions
               if (d.get("human") or {}).get("decision")]
    agree = sum(1 for d in decided
                if (d.get("human") or {}).get("decision")
                == (d.get("ai") or {}).get("recommended"))
    outcomes: dict[str, int] = {}
    won_value = 0.0
    for d in decisions:
        st = str((d.get("outcome") or {}).get("status") or "pending")
        outcomes[st] = outcomes.get(st, 0) + 1
        if st == "won":
            try:
                won_value += float((d.get("outcome") or {}).get("value_eur") or 0)
            except (TypeError, ValueError):
                pass
    actors: dict[str, int] = {}
    for d in decided:
        a = str((d.get("human") or {}).get("actor") or "?")
        actors[a] = actors.get(a, 0) + 1
    return {
        "total": total,
        "decided": len(decided),
        "pending_human": total - len(decided),
        "ai_human_agreement_rate": (round(agree / len(decided), 2)
                                    if decided else None),
        "outcomes": outcomes,
        "won_value_eur": round(won_value, 2),
        "decisions_by_actor": actors,
        "note": ("Agreement rate = πόσο συμφώνησε ο άνθρωπος με το AI· "
                 "outcomes = το τελικό αποτέλεσμα (won/lost)! "
                 "«Ποιοι managers outperform το model;» — με τον χρόνο!"),
    }


async def decision_analytics(db: Any, org_id: Any) -> dict[str, Any]:
    decisions = await list_decisions(db, org_id, limit=200)
    return analytics_from(decisions)
