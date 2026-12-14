"""Admin self-alerts — Telegram warnings when a crawler/background job fails.

The system already tracks per-source health (crawler_runs ledger + tenders
counts + in-memory heartbeats). This module turns that data into push
notifications for the operator so production problems are noticed without
anyone watching a dashboard.

Dedup: in-memory cooldown per source (default 6h) so a persistent failure
does not spam Telegram every sweep. Recovery is also announced once.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from backend.config import get_settings
from backend.core.notifications.service import _send_telegram
from backend.db.mongo import get_db
from backend.db.repositories import crawler_run_repo

_COOLDOWN_SEC = 6 * 3600  # min interval between repeated alerts per source
_STALE_MINUTES = 120       # no success for this long → "στάσιμο"
# Ελάχιστες αποτυχίες για alert: 1-2 transient (δικτυακά ή job κομμένο σε
# restart/deploy) ΔΕΝ είναι πρόβλημα — φιξ spam 19/9.
_MIN_FAILS_FOR_ALERT = 3
_STATE_COLLECTION = "admin_alert_state"


async def _load_state() -> tuple[dict[str, float], set[str]]:
    """Persistent cooldown/recovery state — επιβιώνει από restarts (φιξ spam)."""
    db = get_db()
    doc = await db[_STATE_COLLECTION].find_one({"_id": "state"})
    if not doc:
        return {}, set()
    last = {k: float(v) for k, v in (doc.get("last_alert_at") or {}).items()}
    failing = set(doc.get("was_failing") or [])
    return last, failing


async def _save_state(last: dict[str, float], failing: set[str]) -> None:
    db = get_db()
    await db[_STATE_COLLECTION].update_one(
        {"_id": "state"},
        {"$set": {"last_alert_at": {k: v for k, v in last.items() if v},
                  "was_failing": sorted(failing)}},
        upsert=True,
    )


def _source_key(kind: str, name: str) -> str:
    return f"{kind}:{name}"


def _last_status(h: dict[str, Any]) -> str | None:
    return ((h.get("last_run") or {}).get("status")) or None


async def _alert_sources() -> list[tuple[str, str, str]]:
    """Return current unhealthy sources — not historical failures that recovered."""
    problems: list[tuple[str, str, str]] = []
    health = await crawler_run_repo.source_health()
    for h in health:  # λίστα από {source, ...} — ΟΧΙ dict
        name = h.get("source") or "unknown"
        last_status = _last_status(h)
        if not h.get("last_success") and not h.get("running"):
            problems.append((_source_key("source", name), f"πηγή {name}", "δεν έχει καμία επιτυχημένη εκτέλεση ακόμα"))
            continue
        fails = h.get("failed_runs_24h", 0) or 0
        # Alert only while the latest attempt is still failed. A run that
        # failed earlier but has since recovered should not keep paging.
        if last_status == "failed" and fails >= _MIN_FAILS_FOR_ALERT:
            problems.append((_source_key("source", name), f"πηγή {name}", f"{fails} αποτυχημένες εκτελέσεις το τελευταίο 24ωρο (τελευταία: failed)"))
            continue
        if not h.get("running") and (h.get("minutes_since_success") or 0) > _STALE_MINUTES:
            mins = int(h["minutes_since_success"])
            problems.append((_source_key("source", name), f"πηγή {name}", f"στάσιμη: {mins} λεπτά χωρίς επιτυχία"))
    bg = await crawler_run_repo.background_health()
    for h in bg:
        name = h.get("source") or "unknown"
        last_status = _last_status(h)
        if (h.get("failed_runs_24h") or 0) >= _MIN_FAILS_FOR_ALERT and last_status == "failed":
            problems.append((_source_key("bg", name), f"job {name}", f"{h['failed_runs_24h']} αποτυχίες το 24ωρο (τελευταία: failed)"))
    return problems


async def _proposal_problems() -> list[tuple[str, str, str]]:
    db = get_db()
    now = datetime.now(timezone.utc)
    jobs = db["bid_proposal_jobs"]
    queued = await jobs.count_documents({"status": "queued"})
    stale = await jobs.count_documents({
        "status": "running", "updated_at": {"$lt": now - timedelta(minutes=30)}})
    problems: list[tuple[str, str, str]] = []
    if stale:
        problems.append((
            "proposal:stale_running", "proposal jobs",
            f"{stale} running jobs ????? update >30 ?????"))
    if queued:
        oldest = await jobs.find_one({"status": "queued"}, sort=[("created_at", 1)])
        created = (oldest or {}).get("created_at")
        if created is not None:
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            age = int((now - created).total_seconds() // 60)
            if age > 30:
                problems.append((
                    "proposal:queued", "proposal queue",
                    f"{queued} queued jobs, ?????????? {age} ?????"))
        hb = await db["service_heartbeats"].find_one({"_id": "bid_proposal_worker"})
        seen = (hb or {}).get("last_seen")
        if seen is None:
            problems.append(("proposal:worker", "proposal worker", "??? ???? heartbeat"))
        else:
            if seen.tzinfo is None:
                seen = seen.replace(tzinfo=timezone.utc)
            if (now - seen).total_seconds() > 120:
                problems.append(("proposal:worker", "proposal worker", "stale heartbeat >120s"))
    return problems


async def sweep_admin_alerts() -> dict[str, Any]:
    """Send a Telegram summary to the operator when sources are unhealthy."""
    s = get_settings()
    stats: dict[str, Any] = {"alerts_sent": 0, "recovery_sent": 0, "problems": 0}
    if not (s.telegram_bot_token and s.telegram_chat_id):
        return {**stats, "skipped": "telegram_not_configured"}

    problems = await _alert_sources()
    # Data-quality canary: ληγμένα που στοιβάζονται σε tenders/ευκαιρίες/matches.
    # Καλύπτει τον τυφλό στόχο «job πετυχαίνει αλλά είναι no-op / scheduler νεκρός».
    try:
        from backend.core.crawler.lifecycle import lifecycle_canary

        problems.extend(await lifecycle_canary(get_db()))
    except Exception:  # noqa: BLE001
        logger.exception("admin_alerts: lifecycle canary απέτυχε")
    stats["problems"] = len(problems)
    last_alert_at, was_failing = await _load_state()
    try:
        if problems:
            now = time.time()
            due: list[tuple[str, str, str]] = []
            for key, name, reason in problems:
                if now - last_alert_at.get(key, 0.0) >= _COOLDOWN_SEC:
                    due.append((key, name, reason))
            if due:
                lines = ["⚠️ <b>TenderSense — προβλήματα λειτουργίας</b>"]
                for key, name, reason in due:
                    lines.append(f"• {name}: {reason}")
                    last_alert_at[key] = now
                    was_failing.add(key)
                if await _send_telegram(s.telegram_bot_token, s.telegram_chat_id, "\n".join(lines)):
                    stats["alerts_sent"] = len(due)
                    logger.warning("admin alert sent for {} unhealthy source(s)", len(due))
        elif was_failing:
            if await _send_telegram(
                s.telegram_bot_token,
                s.telegram_chat_id,
                "✅ <b>TenderSense</b> — όλες οι πηγές επέστρεψαν σε κανονική λειτουργία.",
            ):
                stats["recovery_sent"] = len(was_failing)
            was_failing.clear()
    finally:
        # Καθάρισε παλιά cooldowns (>2 μέρες) για να μη φουσκώνει το state
        cutoff = time.time() - 2 * 86400
        last_alert_at = {k: v for k, v in last_alert_at.items() if v > cutoff}
        await _save_state(last_alert_at, was_failing)

    return stats
