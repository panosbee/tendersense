"""Deterministic, evidence-first Intel Brief for every organization.

The brief is intentionally small: at most three decision items per org. It
uses existing public evidence (findings and contract expiries) and never
invents an outcome or a probability.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.core.investsense.findings.models import (
    COLLECTION as FINDINGS_COLLECTION,
    SEVERITY_RANK,
)

BRIEF_LIMIT = 3
EXPIRY_HORIZON_DAYS = 180
EVIDENCE_COLLECTION = "intel_brief_feedback"
ITEM_COLLECTION = "intel_brief_items"
OUTCOMES = ("won", "lost", "renewed", "not_renewed", "no_bid", "no_action")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _money(value: Any) -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        return ""
    if amount <= 0:
        return ""
    return f"{amount:,.0f}€".replace(",", ".")


def _item_id(kind: str, key: Any) -> str:
    raw = f"{kind}|{key}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _severity_for_days(days: Any) -> str:
    try:
        value = int(days)
    except (TypeError, ValueError):
        return "info"
    if value <= 30:
        return "high"
    if value <= 90:
        return "medium"
    return "low"


def _finding_item(finding: dict[str, Any]) -> dict[str, Any] | None:
    title = str(finding.get("title") or "").strip()
    if not title:
        return None
    evidence = []
    for row in (finding.get("evidence") or [])[:3]:
        if not isinstance(row, dict):
            continue
        evidence.append({
            "source": row.get("source") or "finding",
            "label": row.get("source_type") or "evidence",
            "quote": (row.get("quote") or "")[:400],
            "url": row.get("url") or "",
            "observed_at": _iso(row.get("observed_at")),
        })
    return {
        "id": _item_id("finding", finding.get("id") or finding.get("_id")),
        "kind": "finding",
        "type": finding.get("type") or "finding",
        "severity": finding.get("severity") or "info",
        "title": title[:220],
        "why_now": (finding.get("why_now") or finding.get("summary") or "")[:600],
        "summary": (finding.get("summary") or "")[:900],
        "evidence": evidence,
        "source": "finding",
        "source_id": str(finding.get("id") or ""),
        "tender_id": (finding.get("tender_ids") or [None])[0],
        "confidence": 0.8,
        "action": {
            "label": "Άνοιξε το Intel Room",
            "href": "/darkroom?tab=intel",
            "owner": "analyst",
        },
    }


def _expiry_item(row: dict[str, Any], vat: str) -> dict[str, Any] | None:
    title = str(row.get("title") or "").strip()
    adam = str(row.get("adam") or "").strip()
    if not title or not adam:
        return None
    days = row.get("days_until_expiry")
    value = row.get("total_cost_with_vat")
    contractor = ""
    for c in row.get("contractors") or []:
        if str(c.get("vat_number") or "") == str(vat):
            contractor = str(c.get("name") or "")
            break
    party = contractor or str(row.get("organization_name") or "")
    why = f"Η σύμβαση λήγει σε {int(days)} ημέρες." if days is not None else "Η σύμβαση πλησιάζει σε λήξη."
    if party:
        why += f" Συνδεδεμένο μέρος: {party}."
    amount = _money(value)
    if amount:
        why += f" Αξία: {amount}."
    return {
        "id": _item_id("expiry", adam),
        "kind": "contract_expiry",
        "type": "renewal",
        "severity": _severity_for_days(days),
        "title": f"Λήγει: {title[:180]}",
        "why_now": why[:600],
        "summary": why[:900],
        "evidence": [{
            "source": "ΚΗΜΔΗΣ",
            "label": adam,
            "quote": f"{row.get('organization_name') or ''} · {title}"[:400],
            "url": "",
            "observed_at": _iso(row.get("computed_expiry")),
        }],
        "source": "bi_contract_expiries",
        "source_id": adam,
        "entity_vat": vat,
        "authority": row.get("organization_name"),
        "confidence": 1.0,
        "days_until_expiry": days,
        "value_eur": value,
        "action": {
            "label": "Άνοιξε το Contract Room",
            "href": "/contract-rooms",
            "owner": "commercial",
        },
    }



def _competition_item(group: dict[str, Any], rows: list[dict[str, Any]],
                      target_vat: str) -> dict[str, Any] | None:
    key = group.get("_id") or {}
    source_id = str(key.get("source_id") or "").strip()
    if not source_id:
        return None
    authority = str(key.get("authority") or "").strip()
    winner = next((r.get("name") for r in rows if str(r.get("status")) == "winner"), "")
    target = next((r for r in rows if str(r.get("vat") or "") == target_vat), None)
    if target is None:
        return None
    date = _iso(key.get("event_at"))
    parts = [f"{len(rows)} συμμετέχοντες"]
    if winner:
        parts.append(f"νικητής: {str(winner)[:120]}")
    parts.append(f"η οντότητα ήταν {target.get('status') or 'participant'}")
    return {
        "id": _item_id("competition", f"{source_id}|{target_vat}"),
        "kind": "competition",
        "type": "participant_evidence",
        "severity": "medium",
        "title": f"Ανταγωνισμός: {authority[:160] or 'δημόσια ανάθεση'}",
        "why_now": " · ".join(parts)[:600],
        "summary": ("Πρόσφατη δημόσια συμμετοχή/ανάθεση με τεκμηριωμένα πρόσωπα "
                    "και status. Η σύνθεση της ομάδας είναι προς επιχειρησιακή αξιολόγηση."),
        "evidence": [{
            "source": key.get("tender_source") or "tender_participants",
            "label": source_id,
            "quote": f"{authority} · {date or ''}"[:400],
            "url": "",
            "observed_at": date,
        }],
        "source": "tender_participants",
        "source_id": source_id,
        "entity_vat": target_vat,
        "authority": authority,
        "confidence": 0.9,
        "action": {
            "label": "Άνοιξε το Intel Room",
            "href": "/darkroom?tab=intel",
            "owner": "commercial",
        },
    }



def _gdelt_item(row: dict[str, Any]) -> dict[str, Any] | None:
    event_id = str(row.get("global_event_id") or "").strip()
    if not event_id:
        return None
    linked = row.get("linked_companies") or []
    vat = str((linked[0] or {}).get("vat") or "") if linked else ""
    actor1 = str(row.get("actor1_name") or "Actor 1")
    actor2 = str(row.get("actor2_name") or "Actor 2")
    action_geo = str(row.get("action_geo_name") or row.get("action_geo_country") or "")
    date = _iso(row.get("event_date"))
    return {
        "id": _item_id("gdelt", event_id),
        "kind": "external_event",
        "type": "gdelt_event",
        "severity": "info",
        "title": f"Γεγονός GDELT: {actor1[:80]} — {actor2[:80]}",
        "why_now": (f"GDELT event {event_id} · {date or ''} · "
                    f"{row.get('num_mentions') or 0} mentions · "
                    f"{action_geo or 'άγνωστη τοποθεσία'}"),
        "summary": (f"GDELT Events 2.0: {actor1} / {actor2}. "
                    "Εξωτερικό σήμα προς επαλήθευση — δεν αποτελεί "
                    "επιβεβαιωμένη επίπτωση."),
        "evidence": [{
            "source": "GDELT Events 2.0",
            "label": event_id,
            "quote": f"{actor1} / {actor2} — {action_geo}"[:400],
            "url": row.get("source_url") or "",
            "observed_at": date,
        }],
        "source": "gdelt_events",
        "source_id": event_id,
        "entity_vat": vat,
        "confidence": 0.55,
        "action": {
            "label": "Άνοιγμα πηγής",
            "href": row.get("source_url") or "/darkroom?tab=intel",
            "owner": "analyst",
        },
    }


def _rank(items: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    kind_order = {"finding": 0, "contract_expiry": 1, "competition": 2, "external_event": 3, "signal": 4}
    ordered = sorted(items, key=lambda item: (
        SEVERITY_RANK.get(str(item.get("severity")), 9),
        kind_order.get(str(item.get("kind")), 9),
    ))
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(item: dict[str, Any]) -> bool:
        key = str(item.get("id") or "")
        if not key or key in seen:
            return False
        seen.add(key)
        out.append(item)
        return True

    for kind in ("finding", "contract_expiry", "competition"):
        for item in ordered:
            if str(item.get("kind")) == kind and add(item):
                break
        if len(out) >= limit:
            return out
    for item in ordered:
        add(item)
        if len(out) >= limit:
            break
    return out


async def build_brief(
    db: Any,
    *,
    org_id: Any = None,
    user_id: Any = None,
    vat: str | None = None,
) -> dict[str, Any]:
    """Build the org-scoped Intel Brief using only existing evidence."""
    org = await db["organizations"].find_one({"_id": org_id}) if org_id else None
    entities: list[dict[str, Any]] = []
    if org_id:
        entities = await db["group_entities"].find(
            {"org_id": org_id, "active": {"$ne": False}},
            {"name": 1, "vat": 1, "role": 1},
        ).to_list(100)
    vats = {str(e.get("vat") or "").strip() for e in entities if e.get("vat")}
    if vat:
        vats.add(str(vat).strip())
    vats.discard("")

    findings: list[dict[str, Any]] = []
    if org_id:
        rows = await db[FINDINGS_COLLECTION].find(
            {"org_id": org_id,
             "status": {"$nin": ["dismissed", "closed"]}},
            {"type": 1, "severity": 1, "status": 1, "title": 1,
             "summary": 1, "why_now": 1, "evidence": 1, "entities": 1,
             "tender_ids": 1},
        ).sort([("severity_rank", 1), ("created_at", -1)]).limit(8).to_list(8)
        findings = [x for row in rows if (x := _finding_item(
            {"id": str(row.get("_id") or ""), **row}))]

    expiries: list[dict[str, Any]] = []
    if vats:
        rows = await db["bi_contract_expiries"].find(
            {"days_until_expiry": {"$gte": 1, "$lte": EXPIRY_HORIZON_DAYS},
             "$or": [
                 {"contractors.vat_number": {"$in": sorted(vats)}},
                 {"organization_vat": {"$in": sorted(vats)}},
             ]},
            {"adam": 1, "title": 1, "organization_name": 1,
             "organization_vat": 1, "computed_expiry": 1,
             "days_until_expiry": 1, "contractors": 1,
             "total_cost_with_vat": 1},
        ).sort("days_until_expiry", 1).limit(30).to_list(30)
        seen_expiries: set[str] = set()
        for row in rows:
            owner = str(row.get("organization_vat") or "")
            contractor_vats = [
                str(c.get("vat_number") or "")
                for c in (row.get("contractors") or []) if isinstance(c, dict)
            ]
            match_vat = next((v for v in vats if v == owner or v in contractor_vats), "")
            item = _expiry_item(row, match_vat) if match_vat else None
            if not item:
                continue
            dedupe = (
                str(row.get("title") or "").strip().casefold()
                + "|" + str(row.get("total_cost_with_vat") or "")
                + "|" + str(match_vat)
            )
            if dedupe in seen_expiries:
                continue
            seen_expiries.add(dedupe)
            expiries.append(item)


    competition: list[dict[str, Any]] = []
    if vats and org_id:
        since = _now() - timedelta(days=548)
        groups = await db["tender_participants"].aggregate([
            {"$match": {"vat": {"$in": sorted(vats)},
                        "event_at": {"$gte": since}}},
            {"$group": {"_id": {"source_id": "$source_id",
                               "tender_source": "$tender_source",
                               "authority": "$authority",
                               "event_at": "$event_at"},
                        "target_vat": {"$first": "$vat"}}},
            {"$sort": {"_id.event_at": -1}},
            {"$limit": 12},
        ]).to_list(12)
        for group in groups:
            key = group.get("_id") or {}
            source_id = str(key.get("source_id") or "")
            target_vat = str(group.get("target_vat") or "")
            if not source_id or not target_vat:
                continue
            rows = await db["tender_participants"].find(
                {"source_id": source_id},
                {"name": 1, "status": 1, "vat": 1, "authority": 1},
            ).to_list(20)
            if len(rows) < 2:
                continue
            item = _competition_item(group, rows, target_vat)
            if item:
                competition.append(item)
            if len(competition) >= 2:
                break


    gdelt: list[dict[str, Any]] = []
    if vats:
        try:
            from backend.core.investsense.gdelt_events import list_events
            events = await list_events(
                db, company_vats=vats, days=30, limit=8)
            gdelt = [x for row in events if (x := _gdelt_item(row))]
        except Exception:
            gdelt = []

    items = _rank(findings + expiries + competition + gdelt, BRIEF_LIMIT)
    if org_id and items:
        for item in items:
            item_id = str(item.get("id") or "")
            if not item_id:
                continue
            await db[ITEM_COLLECTION].update_one(
                {"org_id": org_id, "item_id": item_id},
                {"$set": {
                    "org_id": org_id,
                    "item_id": item_id,
                    "kind": item.get("kind"),
                    "source": item.get("source"),
                    "source_id": item.get("source_id"),
                    "entity_vat": item.get("entity_vat"),
                    "tender_id": item.get("tender_id"),
                    "authority": item.get("authority"),
                    "title": item.get("title"),
                    "updated_at": _now(),
                },
                 "$setOnInsert": {"created_at": _now()}},
                upsert=True,
            )
    has_scope = bool(vats or findings)
    return {
        "generated_at": _now().isoformat(),
        "org": {
            "id": str(org.get("_id")) if org else None,
            "name": org.get("name") if org else None,
            "slug": org.get("slug") if org else None,
        },
        "monitoring": {
            "entities": len(vats),
            "has_scope": has_scope,
            "sources": ["ΚΗΜΔΗΣ", "TED", "ΔΙΑΥΓΕΙΑ", "ΓΕΜΗ"],
        },
        "items": items,
        "label": "Research / Evidence",
        "empty_state": {
            "title": ("Το Intel Brief παρακολουθεί ενεργά το scope σας."
                      if has_scope else "Το Intel Brief είναι έτοιμο για το χαρτοφυλάκιό σας."),
            "body": ("Δεν υπάρχει υλική αλλαγή σήμερα. Θα εμφανιστεί μόνο ό,τι έχει "
                     "σύνδεση με εταιρεία, σύμβαση ή στόχο σας."
                     if has_scope else
                     "Προσθέστε εταιρείες ή στόχους για να ενεργοποιηθεί η "
                     "παρακολούθηση."),
        } if not items else None,
        "disclaimer": ("Deterministic evidence brief — όχι επενδυτική/νομική συμβουλή "
                       "και όχι αυτόματη απόφαση. Η κρίση ανήκει στον άνθρωπο."),
    }



async def _item_meta(db: Any, org_id: Any, item_id: str) -> dict[str, Any]:
    row = await db[ITEM_COLLECTION].find_one(
        {"org_id": org_id, "item_id": item_id},
        {"kind": 1, "source": 1, "source_id": 1, "entity_vat": 1,
         "tender_id": 1, "title": 1},
    ) or {}
    return {k: row.get(k) for k in
            ("kind", "source", "source_id", "entity_vat", "tender_id",
             "title", "authority")}


async def record_feedback(
    db: Any,
    *,
    org_id: Any,
    user_id: Any,
    item_id: str,
    useful: bool | None,
    actioned: bool | None = None,
    reason: str = "",
) -> dict[str, Any]:
    now = _now()
    key = hashlib.sha256(
        f"{org_id}|{user_id}|{item_id}".encode("utf-8")
    ).hexdigest()
    meta = await _item_meta(db, org_id, item_id)
    update = {
        "org_id": org_id,
        "user_id": user_id,
        "item_id": item_id,
        "useful": useful,
        "actioned": actioned,
        "reason": (reason or "")[:1000],
        "kind": meta.get("kind"),
        "source": meta.get("source"),
        "source_id": meta.get("source_id"),
        "entity_vat": meta.get("entity_vat"),
        "tender_id": meta.get("tender_id"),
        "authority": meta.get("authority"),
        "item_title": meta.get("title"),
        "updated_at": now,
    }
    await db[EVIDENCE_COLLECTION].update_one(
        {"_id": key},
        {"$set": update,
         "$setOnInsert": {"created_at": now, "outcome": "pending"}},
        upsert=True,
    )
    return {"ok": True, "item_id": item_id, "useful": useful,
            "actioned": actioned}


async def record_outcome(
    db: Any,
    *,
    org_id: Any,
    user_id: Any,
    item_id: str,
    outcome: str,
    note: str = "",
    value_eur: float | None = None,
) -> dict[str, Any]:
    if outcome not in OUTCOMES:
        raise ValueError("invalid outcome")
    now = _now()
    key = hashlib.sha256(
        f"{org_id}|{user_id}|{item_id}".encode("utf-8")
    ).hexdigest()
    meta = await _item_meta(db, org_id, item_id)
    await db[EVIDENCE_COLLECTION].update_one(
        {"_id": key},
        {"$set": {
            "org_id": org_id,
            "user_id": user_id,
            "item_id": item_id,
            "kind": meta.get("kind"),
            "source": meta.get("source"),
            "source_id": meta.get("source_id"),
            "entity_vat": meta.get("entity_vat"),
            "tender_id": meta.get("tender_id"),
            "authority": meta.get("authority"),
            "item_title": meta.get("title"),
            "outcome": outcome,
            "outcome_note": (note or "")[:1000],
            "value_eur": value_eur,
            "outcome_at": now,
            "updated_at": now,
        },
         "$setOnInsert": {"created_at": now, "useful": None,
                          "actioned": None, "reason": ""}},
        upsert=True,
    )
    return {"ok": True, "item_id": item_id, "outcome": outcome}


async def reconcile_outcomes(
    db: Any,
    *,
    org_id: Any = None,
    now: datetime | None = None,
    grace_days: int = 30,
) -> dict[str, int]:
    """Reconcile pending Intel Brief items with public outcomes.

    Supported deterministic links:
    - competition -> tender participant winner/status
    - contract_expiry -> later contract for the same supplier, else not renewed
      after a 90-day grace period.
    """
    now = now or _now()
    q: dict[str, Any] = {"outcome": {"$in": [None, "pending"]}}
    if org_id is not None:
        q["org_id"] = org_id
    stats = {"checked": 0, "resolved": 0, "pending": 0, "skipped": 0}
    async for row in db[EVIDENCE_COLLECTION].find(q):
        stats["checked"] += 1
        item_id = str(row.get("item_id") or "")
        source = str(row.get("source") or "")
        source_id = str(row.get("source_id") or "")
        entity_vat = str(row.get("entity_vat") or "")
        if not item_id or not source_id:
            stats["skipped"] += 1
            continue
        outcome = None
        outcome_source = ""
        if source in ("finding", "intel_findings", "tender_participants"):
            tender_id = str(row.get("tender_id") or "")
            if not tender_id and source == "tender_participants":
                tender = await db["tenders"].find_one(
                    {"$or": [{"source_id": source_id}, {"ada": source_id}]},
                    {"_id": 1},
                )
                tender_id = str((tender or {}).get("_id") or "")
            if tender_id:
                won = await db["bid_outcomes"].find_one(
                    {"tender_id": tender_id,
                     "user_id": row.get("user_id"),
                     "demo": {"$ne": True}},
                    {"won": 1},
                )
                if won is not None:
                    outcome = "won" if won.get("won") else "lost"
                    outcome_source = "bid_outcomes"
        if source == "tender_participants" and not outcome:
            participants = await db["tender_participants"].find(
                {"source_id": source_id},
                {"vat": 1, "status": 1},
            ).to_list(50)
            target = next((p for p in participants
                           if str(p.get("vat") or "") == entity_vat), None)
            if target and participants:
                status = str(target.get("status") or "")
                if status == "winner":
                    outcome = "won"
                elif status in ("loser", "rejected", "not_awarded"):
                    outcome = "lost"
                if outcome:
                    outcome_source = "tender_participants"
        elif source == "bi_contract_expiries":
            old = await db["bi_contract_expiries"].find_one(
                {"adam": source_id},
                {"computed_expiry": 1, "contractors": 1},
            )
            expiry = (old or {}).get("computed_expiry")
            if isinstance(expiry, datetime):
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
                if now < expiry:
                    stats["pending"] += 1
                    continue
                later = None
                if entity_vat:
                    later_q: dict[str, Any] = {
                        "contractors.vat_number": entity_vat,
                        "adam": {"$ne": source_id},
                        "computed_expiry": {"$gt": expiry},
                    }
                    if row.get("authority"):
                        later_q["organization_name"] = row.get("authority")
                    later = await db["bi_contract_expiries"].find_one(
                        later_q, {"_id": 1})
                if later:
                    outcome = "renewed"
                    outcome_source = "contract_expiry_followup"
                elif now >= expiry + timedelta(days=90):
                    outcome = "not_renewed"
                    outcome_source = "contract_expiry_followup"
                else:
                    stats["pending"] += 1
                    continue
        if not outcome:
            stats["skipped"] += 1
            continue
        await db[EVIDENCE_COLLECTION].update_one(
            {"_id": row["_id"]},
            {"$set": {
                "outcome": outcome,
                "outcome_source": outcome_source,
                "outcome_at": now,
                "reconciled_at": now,
                "updated_at": now,
            }},
        )
        stats["resolved"] += 1
    return stats


async def feedback_metrics(db: Any, org_id: Any) -> dict[str, Any]:
    rows = await db[EVIDENCE_COLLECTION].aggregate([
        {"$match": {"org_id": org_id}},
        {"$group": {
            "_id": None,
            "feedback": {"$sum": 1},
            "items": {"$addToSet": "$item_id"},
            "useful": {"$sum": {"$cond": [{"$eq": ["$useful", True]}, 1, 0]}},
            "actioned": {"$sum": {"$cond": [{"$eq": ["$actioned", True]}, 1, 0]}},
            "outcomes": {"$sum": {"$cond": [
                {"$and": [{"$ne": ["$outcome", None]},
                          {"$ne": ["$outcome", "pending"]}]}, 1, 0]}},
        }},
    ]).to_list(1)
    row = rows[0] if rows else {}
    feedback = int(row.get("feedback") or 0)
    items = len(row.get("items") or [])
    useful = int(row.get("useful") or 0)
    actioned = int(row.get("actioned") or 0)
    outcomes = int(row.get("outcomes") or 0)
    return {
        "feedback": feedback,
        "items": items,
        "useful": useful,
        "actioned": actioned,
        "outcomes": outcomes,
        "useful_rate": round(useful / feedback, 3) if feedback else None,
        "action_rate": round(actioned / items, 3) if items else None,
        "outcome_rate": round(outcomes / items, 3) if items else None,
    }
