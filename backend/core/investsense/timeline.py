"""InvestSense — Timeline ωρίμανσης έργου (η «μαγεία» του sources.txt).

Για ένα invest signal: το ίδιο + τα αδέλφια του στο ίδιο Project Graph
project + τα ΚΗΜΔΗΣ στάδια (``stage_history``) → **μία χρονολογική αλυσίδα**:
ανακοίνωση → μελέτη → άδεια (ΑΕΠΟ) → χρηματοδότηση → διαγωνισμός → ανάθεση.

Deterministic — χωρίς LLM, τα δεδομένα μιλούν μόνα τους.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

# Σειρά ωρίμανσης (invest stages + project graph stages) — ό,τι πιο «κάτω»
# θεωρείται πιο ώριμο για το current_stage.
_MATURITY = [
    "planning", "feasibility", "announced", "programmatic",
    "commitment", "budget_revision", "environmental_permit",
    "market_testing", "consultation", "funding_call", "included",
    "technical_sheet", "tender_preparation", "tender", "tendered",
    "awarded", "contract", "payments",
]

STAGE_LABELS_EL = {
    "planning": "Σχεδιασμός",
    "feasibility": "Μελέτη σκοπιμότητας",
    "announced": "Ανακοίνωση",
    "programmatic": "Προγραμματική συμφωνία",
    "commitment": "Ανάληψη δέσμευσης",
    "budget_revision": "Αναθεώρηση προϋπολογισμού",
    "environmental_permit": "Περιβαλλοντική άδεια (ΑΕΠΟ)",
    "market_testing": "Market testing",
    "consultation": "Διαβούλευση",
    "funding_call": "Πρόσκληση χρηματοδότησης",
    "included": "Ένταξη χρηματοδότησης",
    "technical_sheet": "Τεχνικό δελτίο",
    "tender_preparation": "Προετοιμασία διαγωνισμού",
    "tender": "Σε διαγωνισμό",
    "tendered": "Δημοπρατήθηκε",
    "awarded": "Ανατέθηκε",
    "contract": "Σύμβαση",
    "payments": "Πληρωμές",
    "corporate_action": "Εταιρική πράξη",
    "ma": "Συναλλαγή M&A",
}


def stage_label(stage: str | None) -> str:
    s = str(stage or "")
    return STAGE_LABELS_EL.get(s, s or "—")


def _rank(stage: str | None) -> int:
    try:
        return _MATURITY.index(str(stage))
    except ValueError:
        return -1


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _signal_event(s: dict[str, Any], *, primary: bool = False) -> dict[str, Any]:
    date = s.get("observed_at") or s.get("first_seen")
    return {
        "kind": "signal",
        "id": str(s.get("_id") or ""),
        "stage": s.get("stage"),
        "label": stage_label(s.get("stage")),
        "date": _iso(date),
        "title": s.get("title"),
        "authority": s.get("authority"),
        "budget_eur": s.get("budget_eur"),
        "source": s.get("source"),
        "source_url": s.get("source_url"),
        "primary": primary,
    }


def _merge_sort(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Χρονολογικά asc — τα χωρίς ημερομηνία στο τέλος (σταθερή σειρά).
    return sorted(events,
                  key=lambda e: (e.get("date") is None,
                                 str(e.get("date") or "")))


def _current_stage(events: list[dict[str, Any]]) -> str | None:
    ranked = [e for e in events if _rank(e.get("stage")) >= 0]
    if not ranked:
        return None
    return max(ranked, key=lambda e: _rank(e.get("stage"))).get("stage")


async def build_timeline(db: Any, signal: dict[str, Any]) -> dict[str, Any]:
    """Συνθέτει την αλυσίδα ωρίμανσης για ένα invest signal."""
    events = [_signal_event(signal, primary=True)]
    project: dict[str, Any] | None = None
    pk = signal.get("linked_to_project")
    if pk and pk != "QUEUE":
        project = await db["projects"].find_one({"key": pk})
        cursor = db["invest_signals"].find(
            {"linked_to_project": pk, "_id": {"$ne": signal.get("_id")}})
        async for sib in cursor.limit(50):
            events.append(_signal_event(sib))
        for st in (project or {}).get("stage_history") or []:
            events.append({
                "kind": "tender",
                "id": str(st.get("source_id") or ""),
                "stage": st.get("stage"),
                "label": stage_label(st.get("stage")),
                "date": _iso(st.get("date")),
                "title": st.get("title"),
                "authority": None,
                "budget_eur": None,
                "source": st.get("source"),
                "source_url": None,
                "primary": False,
            })
    events = _merge_sort(events)
    current = _current_stage(events)
    return {
        "signal_id": str(signal.get("_id") or ""),
        "project_key": pk if pk and pk != "QUEUE" else None,
        "project_title": (project or {}).get("canonical_title"),
        "current_stage": current,
        "current_label": stage_label(current) if current else None,
        "events": events,
        "count": len(events),
    }
