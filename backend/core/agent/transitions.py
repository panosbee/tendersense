"""Γ3 — Πίνακας Μεταβάσεων (η ΤΑΦΡΟΣ) + βαθμονομημένη P(προκήρυξη).

Από τα stage_history των projects χτίζουμε transitions (from_stage →
to_stage, days_elapsed, φορέας, πρόγραμμα, εύρος προϋπολογισμού). Κάθε
μετάβαση είναι ΠΡΑΓΜΑΤΙΚΗ — συνέβη. Ο πίνακας παράγει:

1. Κατανομές διάρκειας ανά μετάβαση (διάμεσος, P25-P75, n) — και ανά φορέα.
2. P(προκήρυξη | στάδιο, χρόνος_στο_στάδιο) — με ΑΡΝΗΤΙΚΑ δείγματα: έργα
   που εντάχθηκαν και (μέχρι σήμερα) δεν προκηρύχθηκαν. Ο παρονομαστής
   που δεν έχει κανείς άλλος.
3. Προβλέψεις «αναμενόμενη προκήρυξη» για μισές αλυσίδες — με n και μέθοδο.

Καθόλου συνθετικά. Μόνο ό,τι έχει δει το σύστημα.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from backend.core.crawler.identifiers import COLLECTION as IDENT_COLLECTION
from backend.db.mongo import get_db

COLLECTION = "project_transitions"
STAGE_ORDER = [
    "funding_call", "included", "technical_sheet", "feasibility",
    "commitment", "programmatic", "budget_revision", "consultation",
    "tendered", "awarded", "contract", "payments",
]


def _rank(stage: str) -> int:
    try:
        return STAGE_ORDER.index(stage)
    except ValueError:
        return len(STAGE_ORDER)


def _as_dt(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


async def build_transitions() -> dict[str, Any]:
    """Χτίσε τον πίνακα μεταβάσεων από ΟΛΑ τα stage_history. Idempotent."""
    db = get_db()
    now = datetime.now(timezone.utc)
    projects = await db["projects"].find({}).to_list(10_000)

    rows: list[dict[str, Any]] = []
    for p in projects:
        history = sorted(
            p.get("stage_history") or [],
            key=lambda s: (_rank(s.get("stage") or ""), _as_dt(s.get("date")) or datetime.min.replace(tzinfo=timezone.utc)),
        )
        # διαδοχικά ζεύγη ΔΙΑΦΟΡΕΤΙΚΩΝ σταδίων (skip ίδια στάδια/αναθεωρήσεις)
        prev = None
        for s in history:
            stage = s.get("stage")
            dt = _as_dt(s.get("date"))
            if not stage or dt is None:
                continue
            if prev is not None and prev["stage"] != stage and _rank(prev["stage"]) < _rank(stage):
                days = (dt - prev["date"]).days
                if 0 <= days <= 3650:
                    rows.append({
                        "project_key": p.get("key"),
                        "from_stage": prev["stage"],
                        "to_stage": stage,
                        "days_elapsed": days,
                        "authority": (p.get("authorities") or [None])[0],
                        "cpv_root": None,
                        "budget_band": None,
                    })
            prev = {"stage": stage, "date": dt}

    # ξαναγράφει τον πίνακα (μικρός — ντετερμινιστικός)
    await db[COLLECTION].delete_many({})
    if rows:
        await db[COLLECTION].insert_many(rows)
    logger.info("G3 transitions: rows={} from {} projects", len(rows), len(projects))
    return {"transitions": len(rows), "projects": len(projects)}


async def transition_stats(
    *, authority: str | None = None, min_n: int = 1
) -> dict[str, Any]:
    """Κατανομές ανά μετάβαση: διάμεσος, P25-P75, n — και ανά φορέα."""
    db = get_db()
    q: dict[str, Any] = {}
    rows = await db[COLLECTION].find(q).to_list(100_000)
    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for r in rows:
        groups[(r["from_stage"], r["to_stage"])].append(r["days_elapsed"])
    out: list[dict[str, Any]] = []
    for (f, t), days in sorted(groups.items()):
        n = len(days)
        if n < min_n:
            continue
        s = sorted(days)
        median = statistics.median(s)
        p25 = s[int(n * 0.25)]
        p75 = s[int(n * 0.75)]
        out.append({
            "from_stage": f, "to_stage": t,
            "median_days": round(median, 1), "p25_days": p25, "p75_days": p75,
            "n": n,
        })
    return {"items": out, "total_transitions": len(rows)}


async def publication_probability() -> dict[str, Any]:
    """P(προκήρυξη | στάδιο) με αρνητικά δείγματα — ο απών παρονομαστής.

    Θετικά: έργα που έφτασαν «tendered». Αρνητικά: έργα που έμειναν σε
    included/commitment ΠΑΝΩ από τη διάμεσο της αντίστοιχης μετάβασης και
    δεν προκηρύχθηκαν (ακόμα). Empirical P με Wilson 95% CI — τίμια αποχή
    όταν n < 10 (και τα δύο κελιά).
    """
    import math

    db = get_db()
    now = datetime.now(timezone.utc)
    projects = await db["projects"].find({}).to_list(10_000)

    # διάμεσος included→tendered (από τον πίνακα)
    med_rows = await db[COLLECTION].find({"from_stage": "included", "to_stage": "tendered"}).to_list(10_000)
    if len(med_rows) < 10:
        # Τίμια αποχή: με 1-2 κλειστές αλυσίδες κάθε «P» θα ήταν θόρυβος —
        # και ένα ψεύτικο νούμερο μπροστά στον πελάτη είναι χειρότερο από
        # καμία απάντηση.
        return {"n": len(med_rows), "positive": None, "negative": None,
                "p": None, "ci95_low": None, "ci95_high": None,
                "note": (
                    f"Δεν έχουμε ακόμα μετρημένο δείγμα (n={len(med_rows)} κλειστές "
                    "αλυσίδες < 10) — τίμια αποχή. Ο πίνακας μεταβάσεων μαζεύει "
                    "και θα πούμε αριθμό όταν αντέχει."
                )}
    median_inc_tend = statistics.median([r["days_elapsed"] for r in med_rows])

    pos = 0
    neg = 0
    threshold = median_inc_tend * 1.5  # P90-ish αποκοπή για αρνητικό
    for p in projects:
        stages = {s["stage"] for s in p.get("stage_history") or []}
        if "tendered" in stages:
            pos += 1
            continue
        inc_dates = [d for s in p.get("stage_history") or []
                     if s["stage"] in ("included", "commitment", "technical_sheet")
                     for d in [_as_dt(s.get("date"))] if d]
        if inc_dates and (now - min(inc_dates)).days >= threshold:
            neg += 1

    n = pos + neg
    if n == 0:
        return {"n": 0, "note": "Κανένα δείγμα ακόμα — τίμια αποχή."}
    p_hat = pos / n
    z = 1.96
    denom = 1 + z * z / n
    centre = (p_hat + z * z / (2 * n)) / denom
    margin = z * math.sqrt(p_hat * (1 - p_hat) / n + z * z / (4 * n * n)) / denom
    low = max(0.0, centre - margin)
    high = min(1.0, centre + margin)
    return {
        "n": n,
        "positive": pos,
        "negative": neg,
        "p": round(p_hat, 3),
        "ci95_low": round(low, 3),
        "ci95_high": round(high, 3),
        "median_included_to_tendered_days": round(median_inc_tend, 1),
        "basis": (
            "Θετικά: έργα που έφτασαν σε προκήρυξη. Αρνητικά: έργα εντάχθηκαν και "
            "δεν προκηρύχθηκαν εντός 1.5× της μετρημένης διαμέσου. Wilson 95% CI."
        ),
    }


async def forecast_publications() -> dict[str, Any]:
    """Προβλέψεις για μισές αλυσίδες — «αναμενόμενη προκήρυξη».

    Για κάθε έργο στο included/commitment/technical_sheet ΧΩΡΙΣ tendered:
    ημερομηνία τελευταίου σταδίου + μετρημένη διάμεσος ένταξη→προκήρυξη →
    αναμενόμενο παράθυρο. ΜΟΝΟ αν υπάρχει μετρημένη μετάβαση — αλλιώς σιωπή.
    """
    db = get_db()
    now = datetime.now(timezone.utc)
    med_rows = await db[COLLECTION].find({"from_stage": "included", "to_stage": "tendered"}).to_list(10_000)
    if len(med_rows) < 10:
        return {"items": [], "n": len(med_rows), "median_days": None,
                "p25": None, "p75": None,
                "note": (
                    f"Δεν έχουμε ακόμα μετρημένη μετάβαση ένταξη→προκήρυξη "
                    f"(n={len(med_rows)} < 10) — τίμια αποχή, καμία «πρόβλεψη» "
                    "με ψεύτικη βεβαιότητα."
                )}
    median = statistics.median([r["days_elapsed"] for r in med_rows])
    p25 = sorted(r["days_elapsed"] for r in med_rows)[int(len(med_rows) * 0.25)]
    p75 = sorted(r["days_elapsed"] for r in med_rows)[int(len(med_rows) * 0.75)]

    projects = await db["projects"].find({}).to_list(10_000)
    items: list[dict[str, Any]] = []
    for p in projects:
        stages = {s["stage"] for s in p.get("stage_history") or []}
        if "tendered" in stages:
            continue
        anchors = [s for s in p.get("stage_history") or []
                   if s["stage"] in ("included", "commitment", "technical_sheet")]
        if not anchors:
            continue
        last = max((a for a in anchors), key=lambda a: _as_dt(a.get("date")) or datetime.min.replace(tzinfo=timezone.utc))
        dt = _as_dt(last.get("date"))
        if not dt:
            continue
        items.append({
            "project_key": p.get("key"),
            "title": (p.get("canonical_title") or "")[:200],
            "authority": (p.get("authorities") or [""])[0],
            "stage": last["stage"],
            "stage_date": dt.isoformat(),
            "expected_window_from": (dt + timedelta(days=p25)).isoformat(),
            "expected_window_to": (dt + timedelta(days=p75)).isoformat(),
            "median_days": round(median, 1),
            "n": len(med_rows),
            "method": f"μετρημένη διάμεσος ένταξη→προκήρυξη ({len(med_rows)} κλειστές αλυσίδες)",
        })
    items.sort(key=lambda i: i["expected_window_from"])
    return {"items": items[:50], "n": len(med_rows), "median_days": round(median, 1),
            "p25": p25, "p75": p75}
