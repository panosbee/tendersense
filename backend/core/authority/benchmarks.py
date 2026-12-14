"""⏱ Authority Benchmarks — «πόσο γρήγορα κινείται ο φορέας vs εθνικός median».

Υπολογίζεται απευθείας από `projects.stage_history` (in-memory, idempotent) —
δεν εξαρτάται από το project_transitions collection. Deterministic:
median/P25/P75 ανά στάδιο-μετάβαση, σύγκριση φορέα vs εθνικού, «κολλημένα»
έργα πάνω από το national P75. Fail-honest όταν το δείγμα δεν αντέχει.
"""
from __future__ import annotations

import statistics
import unicodedata
from datetime import UTC, datetime
from typing import Any

STAGE_ORDER = [
    "funding_call", "included", "technical_sheet", "feasibility",
    "commitment", "programmatic", "budget_revision", "consultation",
    "tendered", "awarded", "contract", "payments",
]
KEY_STAGES = [
    ("included", "tendered"),
    ("commitment", "tendered"),
    ("technical_sheet", "tendered"),
    ("funding_call", "included"),
]
MIN_AUTH_N = 3
MIN_NATIONAL_N = 5

STAGE_LABEL = {
    "funding_call": "Πρόσκληση", "included": "Ένταξη",
    "technical_sheet": "Τεχνικό δελτίο", "feasibility": "Σκοπιμότητα",
    "commitment": "Ανάληψη", "programmatic": "Προγραμματική",
    "budget_revision": "Αναθεώρηση", "consultation": "Διαβούλευση",
    "tendered": "Προκήρυξη", "awarded": "Ανάθεση",
    "contract": "Σύμβαση", "payments": "Πληρωμές",
}


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFD", str(text or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = t.replace("ς", "σ")
    return "".join(c for c in t if c.isalnum())


def _rank(stage: str) -> int:
    try:
        return STAGE_ORDER.index(stage)
    except ValueError:
        return len(STAGE_ORDER)


def _as_dt(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    if isinstance(v, str):
        try:
            d = datetime.fromisoformat(v.replace("Z", "+00:00"))
            return d if d.tzinfo else d.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def compute_transitions(projects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pure: projects → transitions (from/to/days/authority/project)."""
    rows: list[dict[str, Any]] = []
    for p in projects:
        history = sorted(
            p.get("stage_history") or [],
            key=lambda s: (_rank(str(s.get("stage") or "")),
                           _as_dt(s.get("date"))
                           or datetime.min.replace(tzinfo=UTC)))
        prev = None
        for s in history:
            stage = str(s.get("stage") or "")
            dt = _as_dt(s.get("date"))
            if not stage or dt is None:
                continue
            if (prev is not None and prev["stage"] != stage
                    and _rank(prev["stage"]) < _rank(stage)):
                days = (dt - prev["date"]).days
                if 0 <= days <= 3650:
                    rows.append({
                        "project_key": p.get("key"),
                        "from_stage": prev["stage"], "to_stage": stage,
                        "days_elapsed": days,
                        "authority": (p.get("authorities") or [None])[0],
                    })
            prev = {"stage": stage, "date": dt}
    return rows


def _summary(days: list[int]) -> dict[str, Any]:
    if not days:
        return {"n": 0, "median": None, "p25": None, "p75": None}
    s = sorted(days)
    n = len(s)
    return {
        "n": n,
        "median": round(statistics.median(s), 1),
        "p25": s[max(0, int(n * 0.25))],
        "p75": s[min(n - 1, int(n * 0.75))],
    }


def classify(delta: float | None, national: dict[str, Any]) -> str:
    if delta is None or national.get("p25") is None:
        return "insufficient"
    if delta <= -max(1, national["p25"] * 0.15):
        return "faster"
    if delta >= max(1, national["p75"] * 0.15):
        return "slower"
    return "on_par"


def _matches_authority(name: str | None, wanted: str) -> bool:
    a = _fold(name or "")
    w = _fold(wanted or "")
    if not a or not w:
        return False
    return a == w or (len(w) >= 6 and (w in a or a in w))


def awarded_cycle(tenders: list[dict[str, Any]],
                  authority_name: str) -> dict[str, Any]:
    """Pure: published→awarded ημέρες (national + authority) από tenders."""
    nat: list[int] = []
    auth: list[int] = []
    for t in tenders:
        pub = _as_dt(t.get("published_at"))
        aw = _as_dt(t.get("awarded_at"))
        if pub is None or aw is None:
            continue
        days = (aw - pub).days
        if not (0 <= days <= 3650):
            continue
        nat.append(days)
        if _matches_authority(t.get("authority_name"), authority_name):
            auth.append(days)
    nat_s = _summary(nat)
    auth_s = _summary(auth)
    delta = (round(auth_s["median"] - nat_s["median"], 1)
             if auth_s.get("median") is not None
             and nat_s.get("median") is not None else None)
    status = classify(delta, nat_s)
    if nat_s["n"] < MIN_NATIONAL_N or auth_s["n"] < MIN_AUTH_N:
        status = "insufficient"
    return {
        "from_stage": "tendered", "to_stage": "awarded",
        "label": "Προκήρυξη → Κατακύρωση (από προκηρύξεις)",
        "authority": auth_s, "national": nat_s,
        "delta_days": delta, "status": status,
    }


def build_benchmarks(projects: list[dict[str, Any]],
                     authority_name: str,
                     tenders: list[dict[str, Any]] | None = None
                     ) -> dict[str, Any]:
    """Pure: national vs authority + stuck projects (in-memory)."""
    rows = compute_transitions(projects)
    auth_rows = [r for r in rows
                 if _matches_authority(r.get("authority"), authority_name)]

    by_stage: dict[tuple[str, str], list[int]] = {}
    auth_by_stage: dict[tuple[str, str], list[int]] = {}
    for r in rows:
        key = (r["from_stage"], r["to_stage"])
        by_stage.setdefault(key, []).append(r["days_elapsed"])
    for r in auth_rows:
        key = (r["from_stage"], r["to_stage"])
        auth_by_stage.setdefault(key, []).append(r["days_elapsed"])

    stages: list[dict[str, Any]] = []
    for f, t in KEY_STAGES:
        nat = _summary(by_stage.get((f, t)) or [])
        auth = _summary(auth_by_stage.get((f, t)) or [])
        delta = (round(auth["median"] - nat["median"], 1)
                 if auth.get("median") is not None
                 and nat.get("median") is not None else None)
        status = classify(delta, nat)
        if nat["n"] < MIN_NATIONAL_N:
            status = "insufficient"
        if auth["n"] < MIN_AUTH_N:
            status = "insufficient"
        stages.append({
            "from_stage": f, "to_stage": t,
            "label": f"{STAGE_LABEL.get(f, f)} → {STAGE_LABEL.get(t, t)}",
            "authority": auth, "national": nat, "delta_days": delta,
            "status": status,
        })
    if tenders:
        stages.append(awarded_cycle(tenders, authority_name))

    # Στα «κολλημένα»: έργα του φορέα που δεν έχουν φτάσει tendered και η
    # τελευταία τους κίνηση είναι > P75 του national included→tendered.
    nat_inc_tend = _summary(by_stage.get(("included", "tendered")) or [])
    p75 = nat_inc_tend.get("p75")
    stuck: list[dict[str, Any]] = []
    if p75 is not None:
        now = datetime.now(UTC)
        for p in projects:
            auths = p.get("authorities") or []
            if not any(_matches_authority(a, authority_name) for a in auths):
                continue
            history = [s for s in (p.get("stage_history") or [])
                       if _as_dt(s.get("date"))]
            if not history:
                continue
            last = max(history, key=lambda s: _as_dt(s.get("date")))
            stage = str(last.get("stage") or "")
            if _rank(stage) >= _rank("tendered"):
                continue
            days = (now - _as_dt(last.get("date"))).days
            if days > int(p75):
                stuck.append({
                    "project_key": p.get("key"),
                    "title": str(p.get("canonical_title") or p.get("title") or p.get("key") or "")[:120],
                    "stage": stage,
                    "stage_label": STAGE_LABEL.get(stage, stage),
                    "days": int(days),
                    "national_p75": int(p75),
                })
    stuck.sort(key=lambda x: -int(x["days"]))
    return {
        "authority": authority_name,
        "stages": stages,
        "stuck_projects": stuck[:15],
        "sample": {"auth_transitions": len(auth_rows),
                   "national_transitions": len(rows),
                   "projects": len(projects)},
        "summary": _summary_text(stages),
        "disclaimer": ("Μετρήσεις από δημόσια έγγραφα (Project Graph) — "
                       "η απουσία σταδίου δεν αποδεικνύει καθυστέρηση· "
                       "είναι ερώτημα προς την υπηρεσία."),
    }


def _summary_text(stages: list[dict[str, Any]]) -> str:
    slower = [s for s in stages if s["status"] == "slower"]
    if slower:
        s = slower[0]
        return (f"Ο φορέας χρειάζεται {s['authority']['median']} ημέρες "
                f"στο «{s['label']}» — εθνικός median "
                f"{s['national']['median']} ημέρες "
                f"(n={s['authority']['n']} έναντι {s['national']['n']}).")
    better = [s for s in stages if s["status"] == "faster"]
    if better:
        s = better[0]
        return (f"Ο φορέας είναι ταχύτερος στο «{s['label']}» "
                f"({s['authority']['median']} vs {s['national']['median']} "
                f"ημέρες).")
    if any(s["status"] != "insufficient" for s in stages):
        return ("Οι χρόνοι του φορέα είναι κοντά στον εθνικό median — "
                "καμία σημαντική απόκλιση στα μετρημένα στάδια.")
    awarded = next((s for s in stages
                    if s.get("to_stage") == "awarded"
                    and s["national"].get("median") is not None), None)
    if awarded:
        return (f"Εθνικά: προκήρυξη → κατακύρωση σε "
                f"{awarded['national']['median']} ημέρες "
                f"(n={awarded['national']['n']}). Για τον φορέα: "
                "ανεπαρκές δείγμα στα στάδια του Project Graph.")
    return ("Ανεπαρκές δείγμα για σύγκριση — το σύστημα δεν βγάζει "
            "συμπέρασμα (n<5 εθνικά ή n<3 για τον φορέα).")
