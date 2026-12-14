"""Graph-backed knowledge for Kalchas — one deterministic read-only snapshot.

Kalchas is the orchestrator/interface, but the facts come from Mongo. This
module never invents: every item has an id/source and the snapshot carries an
as-of timestamp.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId

from backend.core.agent.alerts import build_alerts, new_findings_cutoff
from backend.core.agent.manifest import PAGES, recent_changes, summary_manifest
from backend.core.reports.service import preview as report_preview


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value not in (None, "") else None


async def _org_id(db: Any, user_id: ObjectId) -> ObjectId | None:
    member = await db["org_members"].find_one(
        {"user_id": user_id}, {"org_id": 1})
    return (member or {}).get("org_id")


async def graph_snapshot(db: Any, user_id: ObjectId) -> dict[str, Any]:
    """Read-only snapshot for chat/briefing. Org-scoped where relevant."""
    from types import SimpleNamespace

    from backend.core.billing.plans import has_feature

    now = datetime.now(timezone.utc)
    org_id = await _org_id(db, user_id)
    org = await db["organizations"].find_one(
        {"_id": org_id}, {"name": 1, "slug": 1, "edition": 1}) if org_id else None
    user_doc = await db["users"].find_one(
        {"_id": user_id}, {"plan": 1, "is_admin": 1, "role": 1})
    user_obj = SimpleNamespace(
        plan=(user_doc or {}).get("plan"),
        is_admin=bool((user_doc or {}).get("is_admin")),
        role=(user_doc or {}).get("role") or "supplier",
        id=user_id,
    )
    can_reports = has_feature(user_obj, "cpv_reports")
    can_intel = has_feature(user_obj, "intel_findings")

    reports: list[dict[str, Any]] = []
    if org_id and can_reports:
        profiles = await db["report_profiles"].find(
            {"org_id": org_id, "active": {"$ne": False}},
            {"name": 1, "cpv_prefixes": 1, "recent_days": 1,
             "min_value_eur": 1},
        ).sort("name", 1).limit(8).to_list(8)
        for profile in profiles:
            counts = {}
            try:
                report = await report_preview(db, org_id, str(profile["_id"]))
                counts = (report or {}).get("counts") or {}
            except Exception:  # noqa: BLE001
                counts = {}
            reports.append({
                "id": str(profile["_id"]),
                "name": profile.get("name"),
                "cpv_prefixes": profile.get("cpv_prefixes") or [],
                "recent_days": profile.get("recent_days") or 30,
                "min_value_eur": profile.get("min_value_eur") or 100000,
                "counts": counts,
                "downloads": {
                    "tenders": (f"/api/reports/profiles/{profile['_id']}"
                                "/docx?kind=tenders"),
                    "deliberations": (f"/api/reports/profiles/{profile['_id']}"
                                      "/docx?kind=deliberations"),
                    "ted": (f"/api/reports/profiles/{profile['_id']}"
                            "/docx?kind=ted"),
                },
            })

    findings: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    if org_id and can_intel:
        finding_rows = await db["intel_findings"].find(
            {"org_id": org_id, "status": {"$nin": ["dismissed", "closed"]}},
            {"title": 1, "summary": 1, "severity": 1, "status": 1,
             "materiality": 1, "created_at": 1},
        ).sort([("severity_rank", 1), ("created_at", -1)]).limit(5).to_list(5)
        findings = [{
            "id": str(row.get("_id") or ""),
            "title": row.get("title"),
            "summary": row.get("summary"),
            "severity": row.get("severity"),
            "status": row.get("status"),
            "materiality": row.get("materiality") or {},
            "created_at": _iso(row.get("created_at")),
        } for row in finding_rows]

        link_rows = await db["link_hypotheses"].find(
            {"org_id": org_id,
             "status": {"$in": ["proposed", "needs_review", "verified"]}},
            {"type": 1, "status": 1, "relation": 1, "confidence": 1,
             "hypothesis": 1, "target": 1, "candidate": 1, "created_at": 1},
        ).sort([("confidence", -1), ("created_at", -1)]).limit(5).to_list(5)
        links = [{
            "id": str(row.get("_id") or ""),
            "type": row.get("type"),
            "status": row.get("status"),
            "relation": row.get("relation"),
            "confidence": row.get("confidence"),
            "hypothesis": row.get("hypothesis"),
            "target": (row.get("target") or {}).get("name"),
            "candidate": (row.get("candidate") or {}).get("name"),
            "created_at": _iso(row.get("created_at")),
        } for row in link_rows]

    urgent: list[dict[str, Any]] = []
    horizon = now + timedelta(days=7)
    match_rows = await db["matches"].find(
        {"user_id": user_id, "product_deleted_at": None,
         "tender_deadline": {"$gte": now, "$lte": horizon}},
        {"tender_id": 1, "tender_title": 1, "tender_authority_name": 1,
         "tender_deadline": 1, "tender_estimated_value_eur": 1, "score": 1},
    ).sort("tender_deadline", 1).limit(5).to_list(5)
    urgent = [{
        "tender_id": str(row.get("tender_id") or ""),
        "title": row.get("tender_title"),
        "authority": row.get("tender_authority_name"),
        "deadline": _iso(row.get("tender_deadline")),
        "value_eur": row.get("tender_estimated_value_eur"),
        "match_score": row.get("score"),
    } for row in match_rows]

    review_count = 0
    new_findings = 0
    if org_id and can_intel:
        review_count = await db["link_hypotheses"].count_documents({
            "org_id": org_id,
            "status": {"$in": ["proposed", "needs_review"]},
        })
        new_findings = await db["intel_findings"].count_documents({
            "org_id": org_id,
            "status": {"$nin": ["dismissed", "closed"]},
            "severity": {"$in": ["critical", "high"]},
            "created_at": {"$gte": new_findings_cutoff(now)},
        })

    digest = await db["kalchas_digests"].find_one(
        {"user_id": user_id, "seen": False},
        {"items": 1, "created_at": 1, "kind": 1},
    )
    digest_preview = None
    if digest:
        digest_preview = {
            "kind": digest.get("kind") or "digest",
            "created_at": _iso(digest.get("created_at")),
            "items": digest.get("items") or [],
        }
    alerts = build_alerts(
        reports=reports,
        findings=findings,
        links=links,
        urgent=urgent,
        digest=digest,
        review_count=review_count,
        new_findings=new_findings,
        now=now,
    )

    suggested: list[str] = []
    if reports:
        suggested.append("Ποια reports είναι έτοιμα και τι περιέχουν;")
    if findings:
        suggested.append("Ποια findings θέλουν προσοχή σήμερα;")
    if links:
        suggested.append("Ποια link hypotheses είναι για review;")
    if urgent:
        suggested.append("Ποιο deadline είναι πιο κοντά;")
    if alerts:
        suggested.append("Ποια proactive σήματα έχω τώρα;")
    suggested.append("Τι άλλαξε τις τελευταίες 24 ώρες;")
    suggested.append("Πού βρίσκεται το Intel Room και τι δείχνει;")

    manifest = summary_manifest()
    manifest_summary = {
        key: manifest.get(key) for key in
        ("generated_at", "build", "version", "counts", "api_groups")
    }
    manifest_summary["changelog_count"] = len(manifest.get("changelog") or [])

    return {
        "generated_at": now.isoformat(),
        "org": {
            "id": str(org_id) if org_id else None,
            "name": (org or {}).get("name"),
            "slug": (org or {}).get("slug"),
            "edition": (org or {}).get("edition"),
        },
        "access": {"reports": can_reports, "intel": can_intel},
        "reports": reports,
        "findings": findings,
        "link_hypotheses": links,
        "urgent": urgent,
        "alerts": alerts,
        "proactive": {
            "count": len(alerts),
            "alerts": alerts,
            "digest": digest_preview,
        },
        "manifest": manifest_summary,
        "recent_changes": recent_changes(limit=6),
        "pages": PAGES,
        "suggested_questions": suggested[:5],
        "note": ("Graph-backed snapshot. Κάθε στοιχείο έχει id/πηγή· "
                 "αν κάτι δεν υπάρχει, ο Κάλχας λέει «δεν το ξέρω»."),
    }


__all__ = ["PAGES", "graph_snapshot"]
