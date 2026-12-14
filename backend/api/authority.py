"""Authority Command Center API — η πλευρά του ΔΗΜΟΣΙΟΥ ΦΟΡΕΑ.

Μία ενιαία, τεκμηριωμένη εικόνα: έργα γράφου, στάδια, συμβάσεις που
λήγουν, προθεσμίες, εκκρεμότητες — όλα από ΔΗΜΟΣΙΑ έγγραφα (Διαύγεια,
ΚΗΜΔΗΣ, ΕΣΠΑ, ΕΣΗΔΗΣ). ΚΑΜΙΑ αυτόματη διοικητική πράξη — το σύστημα
εντοπίζει και τεκμηριώνει, ο υπάλληλος αποφασίζει.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend.db.mongo import get_db
from backend.deps import require_authority
from backend.models.user import User

router = APIRouter(prefix="/api/authority", tags=["authority"])

STAGE_LABELS = {
    "funding_call": "Πρόσκληση",
    "included": "Ένταξη",
    "tendered": "Προκήρυξη/Σύμβαση",
    "paid": "Πληρωμές",
}

_EXPORT_TYPES = ("projects", "expiring", "report")


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _authority_queries(name: str, *, alternates: list[str] | None = None) -> list[dict[str, Any]]:
    names = [name.strip()] + [a.strip() for a in (alternates or []) if a and a.strip()]
    queries: list[dict[str, Any]] = []
    for raw in names:
        esc = re.escape(raw)
        folded = _fold(raw)
        compact = re.sub(r"\s+", "", folded)
        queries.extend([
            {"authorities": {"$elemMatch": {"$regex": f".*{esc}.*", "$options": "i"}}},
            {"organization_name": {"$regex": f".*{esc}.*", "$options": "i"}},
            {"authority_name": {"$regex": f".*{esc}.*", "$options": "i"}},
            {"organization": {"$regex": f".*{esc}.*", "$options": "i"}},
            {"authorities": {"$elemMatch": {"$regex": f".*{re.escape(folded)}.*", "$options": "i"}}},
            {"organization_name": {"$regex": f".*{re.escape(folded)}.*", "$options": "i"}},
            {"authority_name": {"$regex": f".*{re.escape(folded)}.*", "$options": "i"}},
            {"organization": {"$regex": f".*{re.escape(folded)}.*", "$options": "i"}},
            # normalized χωρίς κενά (graph authorities)
            {"authorities": {"$elemMatch": {"$regex": f".*{re.escape(compact)}.*", "$options": "i"}}},
            {"organization_name": {"$regex": f".*{re.escape(compact)}.*", "$options": "i"}},
            {"authority_name": {"$regex": f".*{re.escape(compact)}.*", "$options": "i"}},
            {"organization": {"$regex": f".*{re.escape(compact)}.*", "$options": "i"}},
        ])
    return queries


async def _project_queries(
    name: str, *, alternates: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Project queries με LLM-resolved variants (normalized authorities)."""
    from backend.core.authority.resolver import resolve_authority_variants

    variants: list[str] = []
    seen: set[str] = set()
    for raw in [name] + [a for a in (alternates or []) if a]:
        for v in await resolve_authority_variants(str(raw)):
            if v not in seen:
                seen.add(v)
                variants.append(v)
    if variants:
        return [{"authorities": {"$in": variants}}]
    return _authority_queries(name, alternates=alternates)


async def _portfolio_data(user: User, name: str) -> dict[str, Any]:
    """Χαρτοφυλάκιο συμβάσεων του φορέα — ΑΦΜ-first (zero-input).

    Ο φορέας δεν «στήνει» τίποτα: από το ΑΦΜ του (ή το επίσημο όνομα ως
    fallback) το σύστημα συνθέτει ΟΛΟ του το ιστορικό συμβάσεων — ποσά,
    ανάδοχοι, λήξεις, πληρωμές, σύνδεση με διαγωνισμούς. Το «WOW» της
    πρώτης εισόδου: «Αυτά είναι τα έργα σας» — πριν ανεβάσει οτιδήποτε.
    """
    db = get_db()
    vat = (user.authority_afm or "").strip()
    if vat:
        contract_q: dict[str, Any] = {"organization_vat": vat}
    else:
        contract_q = {
            "organization_name": {"$regex": f".*{re.escape(name)}.*", "$options": "i"}}

    now = datetime.now(timezone.utc)
    horizon180 = now + timedelta(days=180)

    agg = await db["kimdis_contracts"].aggregate([
        {"$match": contract_q},
        {"$group": {
            "_id": None,
            "count": {"$sum": 1},
            "total_value": {"$sum": {"$ifNull": ["$total_cost_without_vat", 0]}},
            "total_with_vat": {"$sum": {"$ifNull": ["$total_cost_with_vat", 0]}},
            "budget_total": {"$sum": {"$ifNull": ["$contract_budget", 0]}},
        }},
    ]).to_list(1)
    st = agg[0] if agg else {}
    total_count = int(st.get("count") or 0)

    active = await db["kimdis_contracts"].count_documents({
        **contract_q,
        "computed_expiry": {"$gte": now},
        "cancelled": {"$ne": True},
    })
    expiring = await db["kimdis_contracts"].count_documents({
        **contract_q,
        "computed_expiry": {"$gte": now, "$lte": horizon180},
        "cancelled": {"$ne": True},
    })

    # Πληρωμές πάνω στις συμβάσεις του φορέα (contract_adam link)
    adams = [d.get("adam") async for d in db["kimdis_contracts"].find(
        contract_q, {"adam": 1}).limit(2000)]
    adams = [a for a in adams if a]
    pay_stats: dict[str, Any] = {}
    if adams:
        pay_agg = await db["kimdis_payments"].aggregate([
            {"$match": {"contract_adam": {"$in": adams}, "cancelled": {"$ne": True}}},
            {"$group": {
                "_id": None,
                "n": {"$sum": 1},
                "total": {"$sum": {"$ifNull": ["$total_cost_without_vat", 0]}},
            }},
        ]).to_list(1)
        pay_stats = pay_agg[0] if pay_agg else {}

    # Top ανάδοχοι
    ctr_agg = await db["kimdis_contracts"].aggregate([
        {"$match": contract_q},
        {"$unwind": {"path": "$contractors", "preserveNullAndEmptyArrays": False}},
        {"$group": {"_id": "$contractors.name", "n": {"$sum": 1},
                    "total": {"$sum": {"$ifNull": ["$total_cost_without_vat", 0]}}}},
        {"$match": {"_id": {"$nin": [None, ""]}}},
        {"$sort": {"total": -1}},
        {"$limit": 8},
    ]).to_list(8)

    # Πρόσφατες συμβάσεις (για τη λίστα UI) — με λήξη + ανάδοχο
    recent: list[dict[str, Any]] = []
    async for c in db["kimdis_contracts"].find(
        contract_q,
        {"adam": 1, "title": 1, "total_cost_without_vat": 1,
         "contract_signed_date": 1, "computed_expiry": 1, "contractors": 1,
         "refs.auction_adam": 1, "contract_type": 1},
    ).sort("contract_signed_date", -1).limit(20):
        ctrs = [x.get("name") for x in (c.get("contractors") or [])][:2]
        recent.append({
            "adam": c.get("adam"),
            "title": (c.get("title") or "")[:160],
            "value_eur": c.get("total_cost_without_vat"),
            "signed_at": _iso(c.get("contract_signed_date")),
            "expires_at": _iso(c.get("computed_expiry")),
            "contractors": ctrs,
            "auction_adam": (c.get("refs") or {}).get("auction_adam"),
            "type": (c.get("contract_type") or [None, None])[-1],
        })

    return {
        "source": "ΑΦΜ" if vat else "επωνυμία",
        "afm": vat or None,
        "stats": {
            "contracts_total": total_count,
            "value_total_eur": round(float(st.get("total_value") or 0), 2) or None,
            "value_total_with_vat_eur": round(float(st.get("total_with_vat") or 0), 2) or None,
            "budget_total_eur": round(float(st.get("budget_total") or 0), 2) or None,
            "active": active,
            "expiring_180": expiring,
            "payments_linked": int(pay_stats.get("n") or 0),
            "payments_total_eur": round(float(pay_stats.get("total") or 0), 2) or None,
        },
        "top_contractors": [
            {"name": (r.get("_id") or "")[:80], "contracts": r.get("n"),
             "total_eur": round(float(r.get("total") or 0), 2)}
            for r in ctr_agg
        ],
        "recent_contracts": recent,
    }


async def _assert_owns_project(user: User, project: dict[str, Any]) -> None:
    """Authority users may only act on projects of their own authority."""
    name = (getattr(user, "authority_name", None) or getattr(user, "company_name", None) or "").strip()
    if not name:
        raise HTTPException(status_code=400,
                            detail="Συμπλήρωσε πρώτα τα στοιχεία του φορέα.")
    db = get_db()
    profile = await db["authority_profiles"].find_one(
        {"user_id": getattr(user, "id", None)}) or {}
    names = [name] + list(profile.get("alternate_names") or [])
    wanted = {re.sub(r"\s+", "", _fold(str(n))) for n in names if n}
    authorities = project.get("authorities") or []
    if not authorities:
        return
    compact = {re.sub(r"\s+", "", _fold(str(a))) for a in authorities}
    if not any(w and (w in a or a in w) for w in wanted for a in compact):
        raise HTTPException(
            status_code=403,
            detail="Το έργο δεν ανήκει στον φορέα σας.")


async def _authority_profile(user: User) -> dict[str, Any]:
    """Φορτώνει (ή δημιουργεί) το Authority Profile του φορέα."""
    db = get_db()
    name = (getattr(user, "authority_name", None)
            or getattr(user, "company_name", None) or "").strip()
    user_id = getattr(user, "id", None)
    doc = await db["authority_profiles"].find_one({"user_id": user_id})
    if doc:
        return doc
    doc = {
        "user_id": user_id,
        "authority_name": name,
        "afm": getattr(user, "authority_afm", None),
        "verified": bool(getattr(user, "authority_verified", False)),
        "alternate_names": [],
        "units": [],
        "parent_authority": None,
        "source_ids": {},
        "entity_mappings": [],
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }
    await db["authority_profiles"].insert_one(doc)
    return doc


def _iso(d: Any) -> str | None:
    if isinstance(d, datetime):
        return d.isoformat()
    return d


def _stages(p: dict[str, Any]) -> list[str]:
    return [s.get("stage") for s in (p.get("stage_history") or []) if s.get("stage")]


def _next_expected(p: dict[str, Any]) -> str | None:
    stages = _stages(p)
    if not stages:
        return None
    if stages[-1] != "tendered":
        return stages[-1]
    return None


def _project_view(p: dict[str, Any]) -> dict[str, Any]:
    contracts = p.get("contracts") or []
    value = None
    for c in contracts:
        v = c.get("value_eur")
        if isinstance(v, (int, float)):
            value = v
            break
    last = (p.get("stage_history") or [])
    last_date = None
    for s in reversed(last):
        if s.get("date"):
            last_date = _iso(s.get("date"))
            break
    return {
        "key": p.get("key"),
        "title": (p.get("canonical_title") or p.get("title") or "")[:180],
        "authorities": (p.get("authorities") or [])[:3],
        "stage": _stages(p)[-1] if _stages(p) else None,
        "stages": _stages(p),
        "next_expected": _next_expected(p),
        "contracts_count": len(contracts),
        "contract_value_eur": value,
        "payments_count": (p.get("payments") or {}).get("count"),
        "last_seen": _iso(p.get("last_seen")),
        "last_stage_date": last_date,
        "adam_refs": (p.get("adam_refs") or [])[:4],
        "tendered": "tendered" in _stages(p),
    }


async def _overview_data(user: User) -> dict[str, Any]:
    db = get_db()
    name = (user.authority_name or user.company_name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Ο λογαριασμός δεν έχει δηλωμένο φορέα.")
    profile = await _authority_profile(user)
    qs = _authority_queries(name, alternates=profile.get("alternate_names"))
    qs_projects = await _project_queries(
        name, alternates=profile.get("alternate_names"))

    projects_raw = await db["projects"].find(
        {"$or": qs_projects}).sort("last_seen", -1).to_list(200)
    projects = [_project_view(p) for p in projects_raw]

    now = datetime.now(timezone.utc)
    horizon30 = now + timedelta(days=30)
    horizon180 = now + timedelta(days=180)

    expiries = await db["bi_contract_expiries"].find(
        {"$or": qs, "computed_expiry": {"$gte": now, "$lte": horizon180}}
    ).sort("computed_expiry", 1).to_list(100)
    expiring = [{
        "adam": e.get("adam"),
        "title": (e.get("title") or "")[:160],
        "organization": e.get("organization_name"),
        "expires_at": _iso(e.get("computed_expiry")),
        "days_until_expiry": e.get("days_until_expiry"),
        "contractors": [c.get("name") for c in (e.get("contractors") or [])],
        "total_cost_eur": e.get("total_cost_without_vat") or e.get("total_cost_with_vat"),
        "source": "ΚΗΜΔΗΣ",
    } for e in expiries]

    tenders = await db["tenders"].find(
        {"$or": qs, "status": "active"}
    ).sort("deadline", 1).to_list(500)
    deadlines = [{
        "tender_id": str(t["_id"]),
        "title": (t.get("title") or "")[:160],
        "authority": t.get("authority_name"),
        "deadline": _iso(t.get("deadline")),
        "estimated_value_eur": t.get("estimated_value_eur"),
        "source": t.get("source") or t.get("source_id"),
    } for t in tenders if t.get("deadline") and t["deadline"] <= horizon30 and t["deadline"] >= now]

    active_count = len([t for t in tenders if not t.get("deadline") or t["deadline"] >= now])

    # Διορθώσεις γράφου του ίδιου του φορέα — ο φορέας κλείνει half-chains
    # με τα χέρια του (confirm_tendered) ή αποκλείει ψευδείς συγχωνεύσεις
    # (reject_project). Ο γράφος ενημερώνεται και ΟΛΟΙ (και οι προμηθευτές)
    # βλέπουν ακριβέστερο γράφο.
    feedback_docs = await db["graph_feedback"].find(
        {"authority_name": {"$regex": f".*{re.escape(_fold(name))}.*", "$options": "i"}}
    ).to_list(500)
    confirmed_keys = {
        f.get("project_key") for f in feedback_docs
        if f.get("action") == "confirm_tendered"
    }
    rejected_keys = {
        f.get("project_key") for f in feedback_docs
        if f.get("action") == "reject_project"
    }

    alerts: list[dict[str, Any]] = []
    alerts.extend(_build_stalled_chain_alerts(projects_raw, confirmed_keys, rejected_keys))
    alerts.extend(_build_expiry_alerts(expiring))
    alerts.extend(_build_contract_modified_alerts(projects_raw))
    # Alerts από τον πυρήνα (24ωρου) — fail-safe, ποτέ δεν σπάνε το overview
    try:
        from backend.core.agent.event_ledger import events_since, events_since_stats, hours_ago

        day_events = await events_since(hours_ago(24), limit=1000)
        stats_24h = await events_since_stats(hours_ago(24))
        alerts.extend(_build_ledger_alerts(day_events, stats_24h))
    except Exception:  # noqa: BLE001
        pass

    history = await db["kimdis_contracts"].find(
        {"$or": qs}, {"contract_budget": 1, "total_cost_without_vat": 1}
    ).to_list(1000)
    # ΑΦΜ-ακρίβεια: όταν ο φορέας έχει δηλώσει ΑΦΜ, προσθέτουμε και όσες
    # συμβάσεις ταιριάζουν με ΑΦΜ (οργανισμοί με παραλλαγές ονομάτων).
    if user.authority_afm and user.authority_afm.strip():
        afm_docs = await db["kimdis_contracts"].find(
            {"organization_vat": user.authority_afm.strip()},
            {"contract_budget": 1, "total_cost_without_vat": 1}
        ).to_list(5000)
        known = {str(h.get("_id")) for h in history}
        for doc in afm_docs:
            if str(doc.get("_id")) not in known:
                history.append(doc)
    hist_value = sum(
        v for c in history for k in ("contract_budget", "total_cost_without_vat")
        if isinstance((v := c.get(k)), (int, float)) and v > 0
    )

    stats = {
        "projects_total": len(projects_raw),
        "projects_half": sum(1 for p in projects if p["stage"] is not None and not p["tendered"]),
        "projects_tendered": sum(1 for p in projects if p["tendered"]),
        "contracts_history": len(history),
        "contracts_history_value_eur": round(hist_value, 2) if hist_value else None,
        "expiring_180": len(expiring),
        "expiring_90": sum(1 for e in expiring if (e.get("days_until_expiry") or 999) <= 90),
        "active_tenders": active_count,
        "deadlines_30": len(deadlines),
        "alerts": len(alerts),
    }
    # Portfolio από ΑΦΜ (zero-input) — fail-safe: ποτέ δεν σπάει το overview
    portfolio: dict[str, Any] = {}
    try:
        portfolio = await _portfolio_data(user, name)
    except Exception:  # noqa: BLE001
        pass
    return {
        "authority": name,
        "generated_at": now.isoformat(),
        "stats": stats,
        "portfolio": portfolio,
        "projects": [
            {**p, "confirmed": p["key"] in confirmed_keys,
             "rejected": p["key"] in rejected_keys}
            for p in projects[:40]
        ],
        "expiring": expiring[:40],
        "deadlines": deadlines[:40],
        "alerts": alerts[:40],
    }


def _build_ledger_alerts(
    day_events: list[dict[str, Any]],
    stats_24h: dict[str, int],
) -> list[dict[str, Any]]:
    """Alerts από τον πυρήνα (events 24ωρου) — αλλαγές προϋπολογισμού +
    νέα τεκμήρια. Pure — δοκιμάσιμη χωρίς DB."""
    alerts: list[dict[str, Any]] = []
    values_by_entity: dict[str, set[float]] = {}
    for ev in day_events:
        if ev.get("event_type") != "contract_signed":
            continue
        val = (ev.get("payload") or {}).get("value_eur")
        if isinstance(val, (int, float)):
            values_by_entity.setdefault(ev.get("entity") or "", set()).add(float(val))
    budget_changes = sum(1 for values in values_by_entity.values() if len(values) > 1)
    if budget_changes:
        alerts.append({
            "kind": "budget_changed",
            "title": "Άλλαξε ο προϋπολογισμός σε συμβάσεις",
            "project": f"{budget_changes} συμβάσεις με διαφορετικά καταγεγραμμένα ποσά",
            "detail": "Ο πυρήνας εντόπισε διαφορετικές τιμές για τις ίδιες συμβάσεις τις τελευταίες 24 ώρες.",
            "source": "Event ledger",
            "action": "Έλεγχος του επικρατέστερου ποσού στον φάκελο.",
        })
    new_evidence = sum(
        n for k, n in stats_24h.items()
        if k in ("stage_transition", "contract_signed", "typed_action_proposal"))
    if new_evidence:
        alerts.append({
            "kind": "new_evidence",
            "title": "Νέο τεκμήριο στον πυρήνα",
            "project": f"{new_evidence} νέα γεγονότα τις τελευταίες 24 ώρες",
            "detail": "Διαύγεια/ΚΗΜΔΗΣ/γράφος ενημερώθηκαν — τα νέα τεκμήρια είναι διαθέσιμα στα Twins.",
            "source": "Event ledger",
            "action": "Επισκόπηση των νέων τεκμηρίων.",
        })
    return alerts


def _build_contract_modified_alerts(projects_raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Τροποποιήσεις συμβάσεων (next_modified) από τον γράφο. Pure."""
    alerts: list[dict[str, Any]] = []
    for p in projects_raw[:60]:
        for c in (p.get("contracts") or [])[:3]:
            refs = c.get("refs") or {}
            if refs.get("next_modified"):
                alerts.append({
                    "kind": "contract_modified",
                    "title": "Καταγεγραμμένη τροποποίηση σύμβασης",
                    "project": (c.get("title") or p.get("canonical_title") or "")[:140],
                    "adam": c.get("adam") or refs.get("next_modified"),
                    "detail": "Υπάρχει επόμενη τροποποίηση στα δεδομένα ΚΗΜΔΗΣ για αυτή τη σύμβαση.",
                    "source": "ΚΗΜΔΗΣ",
                    "action": "Επιβεβαίωση στο μητρώο ΚΗΜΔΗΣ και ενημέρωση του φακέλου.",
                })
    return alerts


def _build_stalled_chain_alerts(
    projects_raw: list[dict[str, Any]],
    confirmed_keys: set[str],
    rejected_keys: set[str],
) -> list[dict[str, Any]]:
    """Ένταξη χωρίς προκήρυξη — pure."""
    alerts: list[dict[str, Any]] = []
    for p in projects_raw[:40]:
        stages = _stages(p)
        if (stages and stages[-1] != "tendered"
                and p.get("key") not in confirmed_keys
                and p.get("key") not in rejected_keys):
            alerts.append({
                "kind": "stalled_chain",
                "title": "Ένταξη χωρίς καταγεγραμμένη προκήρυξη",
                "project": (p.get("canonical_title") or "")[:140],
                "key": p.get("key"),
                "detail": "Υπάρχει στάδιο ένταξης στον γράφο αλλά δεν εντοπίστηκε επόμενο στάδιο στα δημόσια έγγραφα.",
                "source": "Γράφος έργου (Διαύγεια/ΕΣΠΑ)",
                "action": "Έλεγχος από την αρμόδια υπηρεσία — προγραμματισμός επόμενης ενέργειας.",
            })
    return alerts


def _build_expiry_alerts(expiring: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Συμβάσεις που λήγουν ≤90 ημέρες — pure."""
    alerts: list[dict[str, Any]] = []
    for e in expiring:
        if e.get("days_until_expiry") is not None and 0 <= e["days_until_expiry"] <= 90:
            alerts.append({
                "kind": "contract_expiry",
                "title": "Σύμβαση που λήγει χωρίς καταγεγραμμένη ανανέωση",
                "project": (e.get("title") or "")[:140],
                "adam": e.get("adam"),
                "detail": f"Λήξη σε {e.get('days_until_expiry')} ημέρες.",
                "source": "ΚΗΜΔΗΣ",
                "action": "Προγραμματισμός νέας διαδικασίας πριν τη λήξη (αν απαιτείται συνέχεια υπηρεσίας).",
            })
    return alerts


@router.get("/overview")
async def overview(user: User = Depends(require_authority)) -> dict[str, Any]:
    """Η πλήρης εικόνα του φορέα: στατιστικά, έργα, λήξεις, προθεσμίες, alerts."""
    if (user.role or "supplier") != "public_authority":
        raise HTTPException(status_code=403, detail="Το endpoint αφορά λογαριασμούς φορέα.")
    return await _overview_data(user)


class GraphFeedbackPayload(BaseModel):
    project_key: str = Field(min_length=2, max_length=200)
    action: str = Field(pattern="^(confirm_tendered|reject_project)$")
    adam: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=500)


@router.post("/graph-feedback")
async def graph_feedback(
    payload: GraphFeedbackPayload,
    user: User = Depends(require_authority),
) -> dict[str, Any]:
    """Δήλωση του φορέα για έργο του γράφου.

    confirm_tendered: ο φορέας βεβαιώνει ότι το έργο ΠΡΟΚΗΡΥΧΘΗΚΕ (μπορεί
    να δώσει ΑΔΑΜ) — μπαίνει στάδιο «tendered» με source=authority_feedback,
    confidence 0.9 (μαρτυρία φορέα, ΟΧΙ ντετερμινιστική σύνδεση κωδικών —
    ακριβώς επειδή δεν είμαστε σίγουροι ότι ο ΑΔΑΜ ανήκει εδώ). Ο κανόνας
    «confidence 1.0 μόνο για κωδικούς» παραμένει.
    reject_project: το έργο ΔΕΝ ανήκει στον φορέα (ψευδής συγχώνευση) —
    σημειώνεται, ΔΕΝ σβήνεται (διαφάνεια).
    """
    if (user.role or "supplier") != "public_authority":
        raise HTTPException(status_code=403, detail="Το endpoint αφορά λογαριασμούς φορέα.")
    db = get_db()
    authority = (user.authority_name or user.company_name or "").strip()
    project = await db["projects"].find_one({"key": payload.project_key})
    if not project:
        raise HTTPException(status_code=404, detail="Το έργο δεν υπάρχει στον γράφο.")
    await _assert_owns_project(user, project)

    doc = {
        "user_id": user.id,
        "authority_name": authority,
        "project_key": payload.project_key,
        "action": payload.action,
        "adam": (payload.adam or "").strip() or None,
        "note": (payload.note or "").strip() or None,
        "created_at": datetime.now(timezone.utc),
    }
    await db["graph_feedback"].insert_one(doc)

    # ── State machine guard (Ε3): η δήλωση του φορέα είναι ΜΕΤΑΒΑΣΗ —
    # επικυρώνεται πριν γραφτεί· άκυρη ακολουθία απορρίπτεται.
    from backend.core.agent.state_machines import PROJECT, TransitionError

    current_stage = None
    stages = [s.get("stage") for s in (project.get("stage_history") or []) if s.get("stage")]
    if stages:
        current_stage = stages[-1]
    target = {"confirm_tendered": "tendered",
              "reject_project": "rejected_by_authority"}[payload.action]
    if current_stage != target:
        try:
            PROJECT.validate(current_stage, target, approved_by=str(user.id))
        except TransitionError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    if payload.action == "confirm_tendered":
        already = any(
            s.get("source") == "authority_feedback" and s.get("stage") == "tendered"
            for s in (project.get("stage_history") or []))
        if not already:
            await db["projects"].update_one(
                {"key": payload.project_key},
                {"$push": {"stage_history": {
                    "stage": "tendered",
                    "date": datetime.now(timezone.utc),
                    "source": "authority_feedback",
                    "source_id": doc["adam"],
                    "title": "Δήλωση φορέα: προκηρύχθηκε",
                    "confidence": 0.9,
                }}, "$set": {
                    "current_stage": "tendered",
                    "outcome": "tendered",
                    "authority_confirmed": True,
                }})
    elif payload.action == "reject_project":
        await db["projects"].update_one(
            {"key": payload.project_key},
            {"$set": {
                "rejected_by_authority": authority,
                "rejected_at": datetime.now(timezone.utc),
            }})
    return {"ok": True, "action": payload.action, "project_key": payload.project_key}


class AuthorityProfileUpdate(BaseModel):
    alternate_names: list[str] | None = None
    units: list[str] | None = None
    parent_authority: str | None = Field(default=None, max_length=200)


@router.get("/profile")
async def get_authority_profile(user: User = Depends(require_authority)) -> dict[str, Any]:
    """Το Authority Profile του φορέα — εναλλακτικές ονομασίες, μονάδες,
    εποπτεύων φορέας. Αυτά ΟΡΙΖΟΥΝ ποια έγγραφα αποδίδονται στον φορέα."""
    if (user.role or "supplier") != "public_authority":
        raise HTTPException(status_code=403, detail="Το endpoint αφορά λογαριασμούς φορέα.")
    profile = await _authority_profile(user)
    profile["_id"] = str(profile.get("_id"))
    profile["user_id"] = str(profile.get("user_id"))
    return profile


@router.patch("/profile")
async def update_authority_profile(
    payload: AuthorityProfileUpdate,
    user: User = Depends(require_authority),
) -> dict[str, Any]:
    """Ενημέρωση εναλλακτικών ονομασιών/μονάδων/εποπτεύοντα — ο φορέας
    δηλώνει ΠΩΣ ΕΜΦΑΝΙΖΕΤΑΙ στα δημόσια έγγραφα ώστε τα έργα του να
    εντοπίζονται πλήρως. Η επίσημη επωνυμία/ΑΦΜ δεν αλλάζουν εδώ."""
    if (user.role or "supplier") != "public_authority":
        raise HTTPException(status_code=403, detail="Το endpoint αφορά λογαριασμούς φορέα.")
    db = get_db()
    profile = await _authority_profile(user)
    updates: dict[str, Any] = {"updated_at": datetime.now(timezone.utc)}
    if payload.alternate_names is not None:
        clean: list[str] = []
        for raw in payload.alternate_names:
            v = (raw or "").strip()[:200]
            if v and v not in clean:
                clean.append(v)
        updates["alternate_names"] = clean[:30]
    if payload.units is not None:
        clean_u: list[str] = []
        for raw in payload.units:
            v = (raw or "").strip()[:200]
            if v and v not in clean_u:
                clean_u.append(v)
        updates["units"] = clean_u[:30]
    if payload.parent_authority is not None:
        updates["parent_authority"] = payload.parent_authority.strip()[:200] or None
    await db["authority_profiles"].update_one(
        {"user_id": user.id}, {"$set": updates})
    profile = await _authority_profile(user)
    profile["_id"] = str(profile.get("_id"))
    profile["user_id"] = str(profile.get("user_id"))
    return profile


@router.post("/backfill")
async def authority_backfill_start(
    years: int = Query(default=2, ge=1, le=5),
    user: User = Depends(require_authority),
) -> dict[str, Any]:
    """Εισαγωγή ιστορικού φορέα (Διαύγεια 2 έτη) — γεμίζει τον γράφο του."""
    if (user.role or "supplier") != "public_authority":
        raise HTTPException(status_code=403, detail="Το endpoint αφορά λογαριασμούς φορέα.")
    from backend.core.authority.backfill import start_backfill

    name = (user.authority_name or user.company_name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Δήλωσε πρώτα τον φορέα σου στα settings.")
    job_id = await start_backfill(
        user.id, name, years=years, afm=user.authority_afm)
    return {"status": "started", "job_id": job_id,
            "message": "Η εισαγωγή ιστορικού ξεκίνησε στο background — ο γράφος σου γεμίζει."}


@router.get("/backfill/status")
async def authority_backfill_status(user: User = Depends(require_authority)) -> dict[str, Any]:
    if (user.role or "supplier") != "public_authority":
        raise HTTPException(status_code=403, detail="Το endpoint αφορά λογαριασμούς φορέα.")
    from backend.core.authority.backfill import backfill_status

    return await backfill_status(user.id)


@router.get("/projects/{project_key}/twin")
async def authority_project_twin(
    project_key: str,
    user: User = Depends(require_authority),
) -> dict[str, Any]:
    """Project Twin — ο ψηφιακός φάκελος νοημοσύνης ΕΝΟΣ έργου του φορέα.

    Timeline (χρονολογικό — από το replay), έγγραφα/κωδικοί, συμβάσεις,
    πληρωμές, audit από το ledger. Read-only.
    """
    if (user.role or "supplier") != "public_authority":
        raise HTTPException(status_code=403, detail="Το endpoint αφορά λογαριασμούς φορέα.")
    db = get_db()
    project = await db["projects"].find_one({"key": project_key})
    if not project:
        raise HTTPException(status_code=404, detail="Το έργο δεν υπάρχει στον γράφο.")
    await _assert_owns_project(user, project)

    from backend.core.agent.event_ledger import replay_timeline

    timeline = await replay_timeline(project_key)

    documents = []
    for ada in (project.get("ada_refs") or [])[:12]:
        documents.append({"kind": "ΑΔΑ", "value": str(ada), "source": "Διαύγεια"})
    for adam in (project.get("adam_refs") or [])[:12]:
        documents.append({"kind": "ΑΔΑΜ", "value": str(adam), "source": "ΚΗΜΔΗΣ"})
    for mis in (project.get("mis_codes") or [])[:8]:
        documents.append({"kind": "ΟΠΣ/MIS", "value": str(mis), "source": "ΕΣΠΑ"})
    for proc in (project.get("proclamations") or [])[:12]:
        documents.append({
            "kind": "Προκήρυξη",
            "value": str(proc.get("no") or proc.get("source_id") or proc)[:120],
            "source": "ΕΣΗΔΗΣ/iSupplies",
        })

    contracts = []
    for c in (project.get("contracts") or []):
        contracts.append({
            "adam": c.get("adam") or c.get("source_id"),
            "contractors": c.get("contractors") or [],
            "value_eur": c.get("value_eur"),
            "signed_at": _iso(c.get("signed_at")),
            "expiry": _iso(c.get("computed_expiry")),
        })
    payments = project.get("payments") or {}
    if not isinstance(payments, dict):
        payments = {}

    from backend.core.agent.event_ledger import events_since, hours_ago

    audit = await events_since(
        hours_ago(24 * 365), entity=project_key, limit=50)

    return {
        "key": project_key,
        "title": (project.get("canonical_title") or project.get("title") or "")[:200],
        "authorities": (project.get("authorities") or [])[:8],
        "current_stage": project.get("current_stage"),
        "documents_count": project.get("documents_count"),
        "timeline": timeline,
        "documents": documents,
        "contracts": contracts,
        "payments": {
            "count": payments.get("count"),
            "total_paid_eur": payments.get("total_paid_eur"),
            "last_paid_at": _iso(payments.get("last_paid_at")),
        },
        "audit_events": audit,
    }


@router.get("/export")
async def export_doc(
    type: str = Query(default="report"),
    format: str = Query(default="docx"),
    user: User = Depends(require_authority),
) -> Response:
    """Εξαγωγές φορέα: έκθεση (docx), πίνακες (xlsx), αναφορά (pdf)."""
    if (user.role or "supplier") != "public_authority":
        raise HTTPException(status_code=403, detail="Το endpoint αφορά λογαριασμούς φορέα.")
    if type not in _EXPORT_TYPES:
        raise HTTPException(status_code=400, detail="Άγνωστος τύπος εξαγωγής")
    if format not in ("docx", "xlsx", "pdf"):
        raise HTTPException(status_code=400, detail="Άγνωστη μορφή εξαγωγής")

    data = await _overview_data(user)
    from backend.core.authority.exports import build_export

    content, media_type, filename = await build_export(
        type=type, fmt=format, data=data, authority=data["authority"])
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

@router.get("/benchmarks")
async def authority_benchmarks(
    user: User = Depends(require_authority),
) -> dict[str, Any]:
    """⏱ Στάδια & καθυστερήσεις — φορέας vs εθνικός median (Project Graph)."""
    from backend.core.authority.benchmarks import build_benchmarks
    from backend.db.mongo import get_db

    wanted = (getattr(user, "authority_name", None)
              or getattr(user, "company_name", None) or "")
    db = get_db()
    projects = await db["projects"].find(
        {}, {"_id": 0, "key": 1, "title": 1, "canonical_title": 1,
             "authorities": 1, "stage_history": 1}).to_list(20_000)
    tenders = await db["tenders"].find(
        {"awarded_at": {"$ne": None}},
        {"_id": 0, "published_at": 1, "awarded_at": 1,
         "authority_name": 1}).to_list(5_000)
    return build_benchmarks(projects, str(wanted), tenders)
