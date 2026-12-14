"""Runtime coordination for heavyweight local jobs — ΑΝΕΞΑΡΤΗΤΑ LANES.

Δύο ουρές αντί για μία:
- **crawler** — freshness-critical syncs (iSupplies/ΕΣΗΔΗΣ/ΚΗΜΔΗΣ/Διαύγεια/
  TED/funding/deliberations/pending_drain). Δεν περιμένουν πίσω από AI jobs.
- **default** — όλα τα υπόλοιπα (AI, graph, dedup, compliance, maintenance).

Το API `run_exclusive_heavy_job` μένει ΙΔΙΟ — κανένα call site δεν αλλάζει.
Το coalescing (`_INFLIGHT`) παραμένει global ανά label.
Οι προτεραιότητες μέσα σε κάθε lane διατηρούνται (sync/user πριν scheduler).
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from loguru import logger

T = TypeVar("T")

# Freshness-critical syncs (crawler/feeds) — priority 0, δεν περιμένουν πίσω
# από bi_compute/financials/entity_resolution (αλλιώς health alerts!).
_SYNC_LABELS = {
    "scheduler.diavgeia_active", "scheduler.kimdis_active",
    "scheduler.eshdis_active", "scheduler.isupplies_active",
    "scheduler.isupplies_completed", "scheduler.kimdis_opendata",
    "scheduler.kimdis_notices_active", "scheduler.pending_drain",
}

# Πρόσθετα labels που ανήκουν στο crawler lane (prefix match).


_LANES = ("isupplies", "diavgeia", "kimdis", "eshdis", "ted",
          "funding", "deliberations", "default")
_LANE_CONCURRENCY = {lane: 1 for lane in _LANES}

# label prefix → lane. Ίδιος host = ίδιο lane (ποτέ 2 jobs στον ίδιο server).
_PREFIX_TO_LANE = (
    ("scheduler.isupplies", "isupplies"),
    ("scheduler.enrich_details", "isupplies"),   # ίδιος host isupplies.gr
    ("scheduler.diavgeia", "diavgeia"),
    ("scheduler.kimdis", "kimdis"),
    ("scheduler.eshdis", "eshdis"),
    ("scheduler.ted", "ted"),
    ("scheduler.funding", "funding"),
    ("scheduler.deliberations", "deliberations"),
)

# lane -> [(priority, seq, label, action, future, timeout_sec)]
_PENDING: dict[str, list[tuple[int, int, str, Callable[[], Awaitable[T]],
                              asyncio.Future, float | None]]] = {
    lane: [] for lane in _LANES
}
_LANE_TASK: dict[str, asyncio.Task | None] = {lane: None for lane in _LANES}
_LANE_SEM: dict[str, asyncio.Semaphore] = {
    lane: asyncio.Semaphore(_LANE_CONCURRENCY[lane]) for lane in _LANES
}
# Coalescing: ίδιο label σε queue/running → οι επόμενοι callers περιμένουν το
# ΙΔΙΟ future αντί να στοιβάζουν αντίγραφα (queue flooding → χρόνια timeouts).
_INFLIGHT: dict[str, asyncio.Future] = {}
_seq = 0


def _default_timeout() -> float | None:
    try:
        from backend.config import get_settings

        value = float(get_settings().heavy_job_timeout_sec or 0)
        return value if value > 0 else None
    except Exception:  # noqa: BLE001 — ποτέ crash για το timeout
        return None


def _priority_for(label: str) -> int:
    # Freshness-critical syncs πριν από τα άλλα scheduler jobs (αλλιώς
    # περιμένουν πίσω από bi_compute/financials και το health alert σκάει).
    if label in _SYNC_LABELS:
        return 0
    if label.startswith("scheduler."):
        return 1  # background sweeps
    return 0  # user-facing


def _lane_for(label: str) -> str:
    for prefix, lane in _PREFIX_TO_LANE:
        if label.startswith(prefix):
            return lane
    return "default"


async def _run_one(
    label: str,
    action: Callable[[], Awaitable[T]],
    fut: asyncio.Future,
    timeout_sec: float | None,
) -> None:
    logger.info("heavy job starting: {}", label)
    try:
        if not fut.done():
            if timeout_sec:
                # Φραγή χρόνου: ένα κολλημένο job ΔΕΝ κρατά την ουρά για πάντα.
                fut.set_result(await asyncio.wait_for(action(), timeout=timeout_sec))
            else:
                fut.set_result(await action())
    except asyncio.TimeoutError:
        logger.warning(
            "heavy job TIMEOUT: {} ({}s) — η ουρά συνεχίζει με το επόμενο",
            label, timeout_sec,
        )
        if not fut.done():
            fut.set_exception(
                TimeoutError(f"heavy job {label} timed out after {timeout_sec}s"))
    except BaseException as exc:  # noqa: BLE001 — συμπ. CancelledError
        if not fut.done():
            fut.set_exception(exc)
    finally:
        if _INFLIGHT.get(label) is fut:
            _INFLIGHT.pop(label, None)
        logger.info("heavy job finished: {}", label)


async def _drain(lane: str) -> None:
    """Επεξεργάζεται την ουρά του lane μέχρι να αδειάσει (bounded concurrency)."""
    try:
        while _PENDING[lane]:
            _PENDING[lane].sort(key=lambda item: (item[0], item[1]))
            prio, seqn, label, action, fut, timeout_sec = _PENDING[lane].pop(0)

            async def _bounded(
                label: str = label,
                action: Callable[[], Awaitable[T]] = action,
                fut: asyncio.Future = fut,
                timeout_sec: float | None = timeout_sec,
            ) -> None:
                async with _LANE_SEM[lane]:
                    await _run_one(label, action, fut, timeout_sec)

            asyncio.create_task(_bounded())
            await asyncio.sleep(0)
    finally:
        _LANE_TASK[lane] = None
        # Αν μπήκε νέο job όσο κλείναμε, ξαναξεκίνα.
        if _PENDING[lane] and (_LANE_TASK[lane] is None):
            _kick(lane)


def _kick(lane: str) -> None:
    task = _LANE_TASK.get(lane)
    if task is None or task.done():
        _LANE_TASK[lane] = asyncio.create_task(_drain(lane))


async def run_exclusive_heavy_job(
    label: str,
    action: Callable[[], Awaitable[T]],
    timeout_sec: float | None = None,
) -> T:
    global _seq
    existing = _INFLIGHT.get(label)
    if existing is not None and not existing.done():
        logger.info("heavy job coalesced (ήδη σε queue/running): {}", label)
        return await existing
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    _seq += 1
    effective_timeout = timeout_sec if timeout_sec is not None else _default_timeout()
    _INFLIGHT[label] = fut
    lane = _lane_for(label)
    _PENDING[lane].append(
        (_priority_for(label), _seq, label, action, fut, effective_timeout))
    logger.info(
        "heavy job queued: {} (lane={}, priority={}, timeout={}s, {} στην ουρά)",
        label, lane, "user" if _priority_for(label) == 0 else "scheduler",
        int(effective_timeout) if effective_timeout else "—", len(_PENDING[lane]),
    )
    _kick(lane)
    try:
        return await fut
    finally:
        # Καθάρισε μόνο αν το future ολοκληρώθηκε ή αν το mapping είναι ακόμα
        # δικό μας — ποτέ μην αφαιρείς future που ανήκει σε επόμενη εκτέλεση.
        if fut.done() and _INFLIGHT.get(label) is fut:
            _INFLIGHT.pop(label, None)
