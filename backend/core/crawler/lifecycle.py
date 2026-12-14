"""Tender lifecycle reconciliation — κλείνει ό,τι λήγει, παντού.

ΓΙΑΤΙ: τα δεδομένα γερνούν μετά το ingest. Χωρίς reconciler:
- tenders μένουν `active` για πάντα μετά τη λήξη (16.665 βρέθηκαν),
- ευκαιρίες FundSense μένουν `open`,
- matches γεμίζουν «νέα» που έχουν λήξει (1.151 σε όλους τους χρήστες).
Τρέχει από τον scheduler (καθημερινά) + χειροκίνητα με ένα call.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

MATCH_GRACE_DAYS = 30


async def reconcile_lifecycle(db: Any) -> dict[str, int]:
    """Κλείνει ληγμένα tenders/ευκαιρίες, αρχειοθετεί παλιά matches."""
    now = datetime.now(timezone.utc)

    tenders = await db.tenders.update_many(
        {"status": "active", "deadline": {"$lt": now}},
        {"$set": {"status": "completed", "lifecycle_closed_at": now,
                  "updated_at": now}})

    opportunities = await db.fs_opportunities.update_many(
        {"call_status": "open", "deadline": {"$lt": now}},
        {"$set": {"call_status": "closed", "updated_at": now}})

    cutoff = now - timedelta(days=MATCH_GRACE_DAYS)
    matches = await db.matches.update_many(
        {"user_status": "new", "tender_deadline": {"$lt": cutoff}},
        {"$set": {"user_status": "superseded",
                  "superseded_reason": "deadline_passed",
                  "updated_at": now}})

    return {
        "tenders_closed": int(tenders.modified_count),
        "opportunities_closed": int(opportunities.modified_count),
        "matches_archived": int(matches.modified_count),
    }


# ---------------------------------------------------------------------------
# Canary: αν ο reconciler σκάσει/νεκρώσει/γίνει no-op, να ΜΗΝ περάσει σιωπηλά.
# Μετράμε το ίδιο το σύμπτωμα (ληγμένα που στοιβάζονται) — πιάνει τα πάντα:
# scheduler down, exception, schema change, query regression.
# ---------------------------------------------------------------------------
CANARY_ACTIVE_PAST_MAX = 50
CANARY_STALE_OPPS_MAX = 10
CANARY_ARCHIVE_LAG_MAX = 100
CANARY_GRACE_HOURS = 24


def canary_problems(counts: dict[str, int]) -> list[tuple[str, str, str]]:
    """Καθαρή συνάρτηση (testable): μετρικές → alerts (key, name, reason)."""
    out: list[tuple[str, str, str]] = []
    if counts.get("active_past", 0) > CANARY_ACTIVE_PAST_MAX:
        out.append((
            "dq:lifecycle.tenders", "data-quality lifecycle",
            f"{counts['active_past']} ενεργά tenders με ληγμένη >{CANARY_GRACE_HOURS}h "
            "προθεσμία — reconciler down/no-op; οι πελάτες θα δουν ληγμένα"))
    if counts.get("stale_open_opportunities", 0) > CANARY_STALE_OPPS_MAX:
        out.append((
            "dq:lifecycle.opps", "data-quality FundSense",
            f"{counts['stale_open_opportunities']} ανοιχτές ευκαιρίες με ληγμένη "
            f">{CANARY_GRACE_HOURS}h προθεσμία — stale opens σε catalog/ειδοποιήσεις"))
    if counts.get("archive_lag_matches", 0) > CANARY_ARCHIVE_LAG_MAX:
        out.append((
            "dq:lifecycle.matches", "data-quality matches",
            f"{counts['archive_lag_matches']} matches πέραν grace {MATCH_GRACE_DAYS}ημ "
            "δεν αρχειοθετήθηκεσαν — φουσκώνουν counts/jobs"))
    return out


async def lifecycle_canary(db: Any) -> list[tuple[str, str, str]]:
    """Τρέχει από admin_alerts sweep (Telegram) — μετράει ζωντανά τη βάση."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=CANARY_GRACE_HOURS)
    active_past = await db.tenders.count_documents(
        {"status": "active", "deadline": {"$lt": cutoff}})
    stale_opps = await db.fs_opportunities.count_documents(
        {"call_status": "open", "deadline": {"$lt": cutoff}})
    archive_lag = await db.matches.count_documents(
        {"user_status": "new",
         "tender_deadline": {"$lt": now - timedelta(days=MATCH_GRACE_DAYS)}})
    return canary_problems({
        "active_past": int(active_past),
        "stale_open_opportunities": int(stale_opps),
        "archive_lag_matches": int(archive_lag),
    })
