"""Deterministic proactive alerts for Kalchas.

No LLM and no new event stream: the same graph facts that power the briefing
are reduced to a short, ranked list. The existing `kalchas_digests` scanner is
included as a first-class alert when it has unread items.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

_RANK = {"critical": 0, "high": 1, "medium": 2, "info": 3}


def _parse(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def build_alerts(
    *,
    reports: list[dict[str, Any]] | None = None,
    findings: list[dict[str, Any]] | None = None,
    links: list[dict[str, Any]] | None = None,
    urgent: list[dict[str, Any]] | None = None,
    digest: dict[str, Any] | None = None,
    review_count: int = 0,
    new_findings: int = 0,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return short deterministic alerts, highest severity first."""
    now = now or datetime.now(timezone.utc)
    reports = reports or []
    findings = findings or []
    links = links or []
    urgent = urgent or []
    alerts: list[dict[str, Any]] = []

    if digest:
        items = digest.get("items") or []
        if items:
            first = items[0] or {}
            alerts.append({
                "id": f"digest:{digest.get('_id') or 'latest'}",
                "kind": "digest",
                "severity": "high",
                "title": "Ο Κάλχας βρήκε νέα σήματα",
                "detail": (first.get("story") or first.get("title")
                           or f"{len(items)} νέα ευρήματα")[:220],
                "path": first.get("link") or "/chat",
                "count": len(items),
            })

    next_deadline = None
    for row in urgent:
        deadline = _parse(row.get("deadline"))
        if deadline and deadline >= now and (next_deadline is None or deadline < next_deadline):
            next_deadline = deadline
    if next_deadline is not None:
        hours = max(0, int((next_deadline - now).total_seconds() // 3600))
        severity = "critical" if hours <= 48 else "high" if hours <= 168 else "info"
        first = urgent[0] if urgent else {}
        alerts.append({
            "id": f"deadline:{first.get('tender_id') or 'next'}",
            "kind": "deadline",
            "severity": severity,
            "title": f"Πλησιάζει deadline σε {hours} ώρες",
            "detail": (first.get("title") or "Ένας διαγωνισμός σου λήγει.")[:220],
            "path": (f"/tenders/{first['tender_id']}"
                     if first.get("tender_id") else "/today"),
            "count": len(urgent),
        })

    if new_findings:
        top = findings[0] if findings else {}
        alerts.append({
            "id": "findings:new",
            "kind": "finding",
            "severity": "high",
            "title": f"{new_findings} νέο finding{'ς' if new_findings != 1 else ''}",
            "detail": (top.get("title") or "Νέα ευρήματα στο Intel Room.")[:220],
            "path": "/darkroom?tab=intel",
            "count": new_findings,
        })

    if review_count:
        top = links[0] if links else {}
        alerts.append({
            "id": "links:review",
            "kind": "link_review",
            "severity": "medium",
            "title": f"{review_count} link hypotheses για review",
            "detail": (top.get("hypothesis") or top.get("relation")
                       or "Σχέσεις που περιμένουν ανθρώπινη απόφαση.")[:220],
            "path": "/darkroom?tab=intel",
            "count": review_count,
        })

    report_total = 0
    for report in reports:
        try:
            report_total += sum(
                int(v) for v in (report.get("counts") or {}).values()
                if isinstance(v, (int, float))
            )
        except (TypeError, ValueError):
            continue
    if report_total:
        alerts.append({
            "id": "reports:ready",
            "kind": "reports",
            "severity": "info",
            "title": f"Reports έτοιμα: {report_total} cases",
            "detail": ", ".join(
                str(r.get("name")) for r in reports[:2] if r.get("name")
            )[:220] or "Τα CPV reports είναι έτοιμα.",
            "path": "/cases",
            "count": report_total,
        })

    alerts.sort(key=lambda row: (_RANK.get(row.get("severity"), 9), row.get("kind", "")))
    return alerts[:6]


def new_findings_cutoff(now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)) - timedelta(hours=24)


__all__ = ["build_alerts", "new_findings_cutoff"]
