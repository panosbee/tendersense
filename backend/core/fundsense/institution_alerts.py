"""FundSense — Institutional alerts (νέα calls / deadlines / αλλαγές).

Deterministic: τα alerts παράγονται από το Institution Twin (departments
keywords) + τις καταστάσεις του χρήστη (saved/applied). Dedup ανά
(kind, source_id, revision) — το ίδιο alert δεν επαναλαμβάνεται.

Καμία ψευδής ειδοποίηση: χωρίς keywords → «no_keywords» (όχι θόρυβος).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from backend.core.fundsense.institutions import _all_keywords, _fold, _keyword_hit

ALERTS = "fs_institution_alerts"
ALERT_VERSION = 1
DEADLINE_DAYS = 14
NEW_CALL_DAYS = 14


def _as_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def _call_hay(call: dict[str, Any]) -> str:
    return _fold(" ".join(str(call.get(k) or "") for k in (
        "title", "summary", "topic", "program")))


def build_alerts(calls: list[dict[str, Any]], keywords: list[str],
                 states: dict[str, str] | None = None, *,
                 now: datetime | None = None,
                 new_days: int = NEW_CALL_DAYS,
                 deadline_days: int = DEADLINE_DAYS) -> list[dict[str, Any]]:
    """Pure: νέα matched calls + κοντινές προθεσμίες + αλλαγές."""
    now = now or datetime.now(timezone.utc)
    states = states or {}
    new_since = now - timedelta(days=new_days)
    deadline_cut = now + timedelta(days=deadline_days)
    fkws = [k for k in (_fold(k) for k in keywords) if k]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    for call in calls:
        sid = str(call.get("source_id") or "")
        if not sid:
            continue
        status = str(call.get("call_status") or "")
        hay = _call_hay(call)
        hay_ns = hay.replace(" ", "")
        hits = [k for k in fkws if _keyword_hit(k, hay, hay_ns)]
        first_seen = _as_dt(call.get("first_seen"))
        revision = int(call.get("revision") or 0)
        last_seen = _as_dt(call.get("last_seen")) or first_seen
        deadline = _as_dt(call.get("deadline"))

        if hits and status in ("open", "forecast") and (
                first_seen is None or first_seen >= new_since):
            key = f"new_call:{sid}:0"
            if key not in seen:
                seen.add(key)
                out.append({
                    "key": key, "kind": "new_call", "source_id": sid,
                    "title": call.get("title"),
                    "program": call.get("program"),
                    "deadline": deadline.isoformat() if deadline else None,
                    "matched_keywords": hits[:5],
                    "severity": "info",
                })

        if revision > 0 and last_seen is not None and last_seen >= new_since:
            state_of = states.get(sid)
            if not hits and state_of not in ("saved", "applied"):
                continue
            key = f"call_updated:{sid}:{revision}"
            if key not in seen:
                seen.add(key)
                out.append({
                    "key": key, "kind": "call_updated", "source_id": sid,
                    "title": call.get("title"),
                    "program": call.get("program"),
                    "deadline": deadline.isoformat() if deadline else None,
                    "revision": revision,
                    "severity": "info",
                })

        state = states.get(sid)
        if (state in ("saved", "applied") and deadline is not None
                and now <= deadline <= deadline_cut):
            key = f"deadline_soon:{sid}:0"
            if key not in seen:
                seen.add(key)
                out.append({
                    "key": key, "kind": "deadline_soon", "source_id": sid,
                    "title": call.get("title"),
                    "program": call.get("program"),
                    "deadline": deadline.isoformat(),
                    "days_left": max(0, (deadline - now).days),
                    "severity": "warning",
                })

    order = {"warning": 0, "info": 1}
    out.sort(key=lambda a: (order.get(a["severity"], 2),
                            a.get("deadline") or "9999"))
    return out


async def sync_alerts(db: Any, user_id: Any, institution: dict[str, Any] | None,
                      states: dict[str, str] | None = None,
                      *, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    keywords = _all_keywords(institution or {})
    calls = await db["fs_opportunities"].find(
        {}, {"_id": 0, "source_id": 1, "title": 1, "summary": 1,
             "topic": 1, "program": 1, "call_status": 1, "deadline": 1,
             "first_seen": 1, "last_seen": 1, "revision": 1}
    ).to_list(2_000)
    generated = build_alerts(calls, keywords, states, now=now)
    if not generated:
        return {"alerts": [], "total": 0,
                "method": "no_keywords" if not keywords else "no_matches",
                "note": ("Δεν εντοπίστηκαν ειδοποιήσεις — χωρίς keywords ή "
                         "χωρίς νέα matches.")}
    for alert in generated:
        await db[ALERTS].update_one(
            {"user_id": user_id, "key": alert["key"]},
            {"$set": {**alert, "user_id": user_id, "updated_at": now},
             "$setOnInsert": {"created_at": now, "seen": False}},
            upsert=True)
    stored = [a async for a in db[ALERTS].find(
        {"user_id": user_id},
        {"_id": 0, "user_id": 0}).sort("updated_at", -1).limit(100)]
    unseen = sum(1 for a in stored if not a.get("seen"))
    return {"alerts": stored, "total": len(stored), "unseen": unseen,
            "method": "keywords", "version": ALERT_VERSION}
