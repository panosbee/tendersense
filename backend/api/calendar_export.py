"""iCalendar (.ics) export for tender deadlines.

Generates valid RFC 5545 iCalendar files so users can subscribe to
deadline reminders in Google Calendar, Outlook, Apple Calendar, etc.

Production rules:
- All endpoints require an active license.
- Events carry the tender title, authority, URL, and estimated value.
- DTSTAMP uses UTC; DTSTART/DTEND use the tender deadline date (all-day events).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse

from backend.db.mongo import get_db
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/calendar", tags=["calendar"])


def _escape_ics(text: str) -> str:
    """Escape special characters per RFC 5545."""
    text = (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    # Fold long lines (RFC 5545 §3.1): max 75 octets per line.
    return text


def _fold_line(line: str, max_octets: int = 75) -> str:
    """Fold long lines per RFC 5545 §3.1."""
    encoded = line.encode("utf-8")
    if len(encoded) <= max_octets:
        return line
    result: list[str] = []
    while len(encoded) > max_octets:
        result.append(encoded[:max_octets].decode("utf-8", errors="replace"))
        encoded = b" " + encoded[max_octets:]
    if encoded:
        result.append(encoded.decode("utf-8", errors="replace"))
    return "\r\n ".join(result)


def _ics_date(dt: datetime | None, *, all_day: bool = False) -> str:
    """Format datetime as iCalendar DATE or DATE-TIME in UTC."""
    if dt is None:
        return ""
    utc = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    if all_day:
        return utc.strftime("%Y%m%d")
    return utc.strftime("%Y%m%dT%H%M%SZ")


def _generate_ics(events: list[dict[str, Any]], calendar_name: str = "TenderSense Deadlines") -> str:
    """Build a complete iCalendar (.ics) file from event dicts."""
    now = datetime.now(timezone.utc)
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//TenderSense//Tender Deadlines//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_ics(calendar_name)}",
        "X-WR-TIMEZONE:Europe/Athens",
        "REFRESH-INTERVAL;VALUE=DURATION:PT12H",
    ]

    for ev in events:
        uid = ev.get("uid", "")
        title = ev.get("title", "")
        description = ev.get("description", "")
        deadline = ev.get("deadline")
        url = ev.get("url", "")
        value_eur = ev.get("value_eur")

        dt_stamp = _ics_date(now)
        dt_deadline = _ics_date(deadline, all_day=True)

        if not dt_deadline:
            continue

        desc_parts = [f"Φορέας: {ev.get('authority', '')}", f"Προϋπολογισμός: {value_eur:,.2f} €" if value_eur else "", f"Περισσότερα: {url}" if url else ""]
        desc = "\\n".join(p for p in desc_parts if p)

        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTAMP:{dt_stamp}",
            f"DTSTART;VALUE=DATE:{dt_deadline}",
            f"DTEND;VALUE=DATE:{dt_deadline}",
            f"SUMMARY:{_escape_ics(title)}",
            f"DESCRIPTION:{_escape_ics(desc)}",
            f"URL:{_escape_ics(url)}" if url else "",
            "BEGIN:VALARM",
            "TRIGGER:-P3D",
            "ACTION:DISPLAY",
            f"DESCRIPTION:Προθεσμία σε 3 ημέρες: {_escape_ics(title)}",
            "END:VALARM",
            "BEGIN:VALARM",
            "TRIGGER:-P1D",
            "ACTION:DISPLAY",
            f"DESCRIPTION:Προθεσμία ΑΥΡΙΟ: {_escape_ics(title)}",
            "END:VALARM",
            "END:VEVENT",
        ])

    lines.append("END:VCALENDAR")

    # Apply line folding
    folded: list[str] = []
    for line in lines:
        if not line:
            continue
        folded.append(_fold_line(line))
    return "\r\n".join(folded)


# ── Endpoints ───────────────────────────────────────────────────────────────

@router.get("/deadlines.ics", response_class=PlainTextResponse)
async def deadline_calendar(
    status: str | None = Query(None, description="Match status filter (interested, drafted, submitted)"),
    days_ahead: int = Query(60, ge=7, le=365),
    user: User = Depends(get_current_user),
):
    """Return an .ics calendar file with upcoming tender deadlines from the user's matches."""
    from backend.db.repositories import match_repo

    items, _total = await match_repo.list_for_user(
        user_id=user.id,
        user_status=status,
        min_score=0.0,
        limit=500,
        skip=0,
    )

    now = datetime.now(timezone.utc)
    cutoff = now + timedelta(days=days_ahead)

    events: list[dict[str, Any]] = []
    for m in items:
        deadline = m.get("tender_deadline")
        if deadline is None:
            continue
        if isinstance(deadline, str):
            try:
                deadline = datetime.fromisoformat(deadline)
            except ValueError:
                continue
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        # Only include future deadlines
        if deadline < now or deadline > cutoff:
            continue
        events.append({
            "uid": f"tendersense-match-{m.get('_id')}",
            "title": m.get("tender_title", "Προθεσμία Διαγωνισμού"),
            "description": m.get("tender_title", ""),
            "deadline": deadline,
            "authority": m.get("tender_authority_name", ""),
            "url": m.get("tender_url", ""),
            "value_eur": m.get("tender_estimated_value_eur"),
        })

    ics_content = _generate_ics(events)
    return PlainTextResponse(
        content=ics_content,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="tendersense_deadlines.ics"'},
    )
