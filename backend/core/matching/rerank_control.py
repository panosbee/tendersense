"""Queue-driven Modal activation with a manual trial override."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_CACHE: tuple[float, dict[str, Any]] | None = None
_CACHE_TTL = 5.0


def _path() -> Path:
    try:
        from backend.config import get_settings

        return Path(get_settings().rerank_control_path)
    except Exception:
        return Path("/var/www/tendersense/storage/rerank_control.json")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def read_control() -> dict[str, Any]:
    global _CACHE
    now = time.monotonic()
    if _CACHE and now - _CACHE[0] < _CACHE_TTL:
        return _CACHE[1]
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    _CACHE = (now, data)
    return data


def modal_active() -> bool:
    data = read_control()
    mode = str(data.get("mode") or "auto").lower()
    if mode == "local":
        return False
    if mode == "modal":
        return True
    force = _parse(data.get("force_until"))
    if force is not None and force > _now():
        return True
    return bool(data.get("active"))


def write_control(state: dict[str, Any]) -> None:
    global _CACHE
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {**state, "updated_at": _now().isoformat()}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    _CACHE = None


async def update_from_queue(db: Any) -> dict[str, Any]:
    from backend.config import get_settings

    s = get_settings()
    now = _now()
    crawler = db["crawler_pending_tenders"]
    pending = await crawler.count_documents({})
    pending += await db["pending_match_tenders"].count_documents({})
    oldest = await crawler.find_one({}, sort=[("added_at", 1)])
    oldest_at = (oldest or {}).get("added_at")
    oldest_minutes = None
    if oldest_at is not None:
        if oldest_at.tzinfo is None:
            oldest_at = oldest_at.replace(tzinfo=timezone.utc)
        oldest_minutes = max(0, int((now - oldest_at).total_seconds() // 60))

    previous = read_control()
    mode = str(previous.get("mode") or "auto").lower()
    force_until = _parse(previous.get("force_until"))
    if force_until is not None and force_until <= now:
        force_until = None
    pressure = pending >= int(s.rerank_modal_queue_threshold) or (
        oldest_minutes is not None
        and oldest_minutes >= int(s.rerank_modal_oldest_minutes))

    day = now.date().isoformat()
    budget_seconds = max(0, int(float(s.rerank_modal_daily_gpu_hours) * 3600))
    used_seconds = int(previous.get("gpu_seconds_today") or 0)
    active_since = _parse(previous.get("gpu_active_since"))
    if str(previous.get("gpu_day") or "") != day:
        used_seconds = 0
        if previous.get("active"):
            active_since = now
    if previous.get("active") and active_since is None:
        active_since = now
    run_seconds = max(0.0, (now - active_since).total_seconds()) if active_since else 0.0
    budget_exhausted = budget_seconds > 0 and used_seconds + run_seconds >= budget_seconds

    if mode == "local":
        active, reason = False, "manual_local"
    elif mode == "modal":
        active, reason = True, "manual_modal"
    elif force_until is not None:
        active, reason = True, "trial_override"
    elif budget_exhausted:
        active, reason = False, "daily_budget"
    elif pressure:
        active, reason = True, "queue_pressure"
    elif previous.get("active"):
        idle_since = _parse(previous.get("idle_since")) or now
        if (now - idle_since).total_seconds() >= (
                int(s.rerank_modal_idle_minutes) * 60):
            active, reason = False, "idle_scale_down"
        else:
            active, reason = True, "idle_wait"
    else:
        active, reason = False, "idle_local"

    if previous.get("active") and not active:
        used_seconds += int(run_seconds)
        active_since = None
    elif active and active_since is None:
        active_since = now
    if not active:
        active_since = None
    if budget_seconds > 0:
        used_seconds = min(used_seconds, budget_seconds)

    idle_since = None
    if active and not pressure:
        idle_since = previous.get("idle_since") or now.isoformat()
    state = {
        "mode": mode,
        "active": active,
        "reason": reason,
        "pending": pending,
        "oldest_minutes": oldest_minutes,
        "force_until": force_until.isoformat() if force_until else None,
        "idle_since": idle_since,
        "gpu_day": day,
        "gpu_seconds_today": used_seconds,
        "gpu_active_since": active_since.isoformat() if active else None,
        "gpu_budget_seconds": budget_seconds,
    }
    if state["active"] != previous.get("active") or reason != previous.get("reason"):
        from loguru import logger

        logger.info("rerank control: active={} reason={} pending={} oldest={}m",
                    active, reason, pending, oldest_minutes)
    write_control(state)
    return state
