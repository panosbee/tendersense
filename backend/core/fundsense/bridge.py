"""FundSense F1/F2 — Bridge: χρηματοδοτημένα έργα → πιθανό παράθυρο προκήρυξης.

Καθαρά από ΠΡΑΓΜΑΤΙΚΑ δεδομένα: project graph stage histories
(funding_call → … → tendered) + join ποσού από `funding_calls` μέσω του
Mongo `_id` που κρατά το stage source_id.

Refinements F2 (καταγεγραμμένα στη FUNDSENSE_MEMORY):
- **Milestone preference**: «Ένταξη» > δέσμευση > αναθεώρηση > προγραμματική >
  μελέτη/τεχνικό > πρόσκληση — η ημερομηνία χρηματοδότησης δεν παίρνει
  τροποποιήσεις/ανακλήσεις.
- **Amendment noise filter**: τίτλοι με «ΤΡΟΠΟΠΟΙΗΣ/ΑΝΑΚΛΗΣ/ΠΑΡΑΤΑΣ» δεν είναι
  ορόσημο· έργα ΧΩΡΙΣ κανένα καθαρό στάδιο εξαιρούνται (δεν είναι funded).
- **Ranking**: παράθυρο (νωρίτερα πρώτα) → ποσό → ημέρες από χρηματοδότηση.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

PRETENDER_STAGES: tuple[str, ...] = (
    "funding_call", "included", "commitment", "budget_revision",
    "programmatic", "feasibility", "technical_sheet",
)
_STAGE_LABELS = {
    "funding_call": "Πρόσκληση χρηματοδότησης",
    "included": "Ένταξη σε χρηματοδότηση",
    "commitment": "Δέσμευση",
    "budget_revision": "Αναθεώρηση προϋπολογισμού",
    "programmatic": "Προγραμματική σύμβαση",
    "feasibility": "Μελέτη σκοπιμότητας",
    "technical_sheet": "Τεχνικό δελτίο",
}
# Σειρά προτίμησης οροσήμου (μικρότερο = ισχυρότερη απόδειξη χρηματοδότησης)
_STAGE_PRIORITY = {
    "included": 0, "commitment": 1, "budget_revision": 2, "programmatic": 3,
    "feasibility": 4, "technical_sheet": 5, "funding_call": 6,
}
_NOISE_MARKERS = ("τροποποιησ", "ανακλησ", "παρατασ", "διευκρινισ")
# Πόσο αφορά το ποσό: «project» = το έργο της πράξης, «call» = ταβάνι
# προγράμματος/πρόσκλησης (πολλά έργα) — δεν είναι ποσό του έργου.
_AMOUNT_SCOPE = {
    "included": "project", "commitment": "project", "budget_revision": "project",
    "programmatic": "project", "feasibility": "project",
    "technical_sheet": "project", "funding_call": "call",
}


def _norm_greek(text: Any) -> str:
    s = " ".join(str(text or "").split())
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return "".join(ch for ch in s.casefold() if ch.isalnum() or ch == " ")


def is_amendment_noise(title: Any) -> bool:
    norm = _norm_greek(title)
    return any(marker in norm for marker in _NOISE_MARKERS)


_AMOUNT_CTX = re.compile(
    r"(ανέρχεται σε|δημόσια δαπάνη|συνολικός προϋπολογισμός|"
    r"προϋπολογισμός(?: της (?:πράξης|δράσης))?)\s*[:\-]?\s*"
    r"([\d][\d\.]*(?:,\d{1,2})?)\s*€",
    re.IGNORECASE,
)
_AMOUNT_EUR = re.compile(r"([\d][\d\.]*(?:,\d{1,2})?)\s*€")


def _parse_gr_amount(raw: str) -> float | None:
    normalized = raw.replace(".", "").replace(",", ".")
    try:
        return float(normalized)
    except ValueError:
        return None


def extract_amount_from_text(text: Any) -> float | None:
    """Deterministic εξαγωγή ποσού από ελληνικό κείμενο (π.χ. enriched_text).

    Προτεραιότητα σε ποσά δίπλα σε markers (ανέρχεται σε / δημόσια δαπάνη /
    προϋπολογισμός)· αλλιώς το μεγαλύτερο «X €». Καμία εικασία — None αν δεν
    υπάρχει σαφές ποσό.
    """
    if not text:
        return None
    ctx = _AMOUNT_CTX.search(text)
    if ctx:
        value = _parse_gr_amount(ctx.group(2))
        if value:
            return value
    values = [_parse_gr_amount(v) for v in _AMOUNT_EUR.findall(text)]
    values = [v for v in values if v]
    return max(values) if values else None


def _first_dates(history: list[dict[str, Any]] | None) -> dict[str, datetime]:
    out: dict[str, datetime] = {}
    for h in history or []:
        stage, date = h.get("stage"), h.get("date")
        if not stage or not isinstance(date, datetime):
            continue
        if stage not in out or date < out[stage]:
            out[stage] = date
    return out


def _percentile(sorted_values: list[float], q: float) -> float | None:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(sorted_values[0], 1)
    pos = (len(sorted_values) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return round(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac, 1)


def transition_days(
    projects: list[dict[str, Any]], from_stage: str, to_stage: str,
) -> list[float]:
    """Ημέρες από (πρώτη) from_stage → (πρώτη) to_stage, μόνο σωστής σειράς."""
    out: list[float] = []
    for p in projects:
        dates = _first_dates(p.get("stage_history"))
        start, end = dates.get(from_stage), dates.get(to_stage)
        if start and end and end >= start:
            out.append((end - start).total_seconds() / 86400)
    return out


def _stats(days: list[float]) -> dict[str, Any]:
    ordered = sorted(days)
    return {
        "n": len(ordered),
        "p25_days": _percentile(ordered, 0.25),
        "median_days": _percentile(ordered, 0.5),
        "p75_days": _percentile(ordered, 0.75),
    }


def _authority_of(project: dict[str, Any]) -> str | None:
    auth = project.get("authorities")
    if isinstance(auth, list) and auth:
        first = auth[0]
        if isinstance(first, dict):
            return first.get("name") or first.get("official_name") or first.get("label")
        return str(first)
    if isinstance(auth, str) and auth:
        return auth
    return None


def _milestone(history: list[dict[str, Any]]) -> tuple[str, datetime, dict] | None:
    """Ισχυρότερο καθαρό στάδιο (όχι amendment) + η καταχώρησή του."""
    best: tuple[int, datetime, dict] | None = None
    for h in history:
        stage, date = h.get("stage"), h.get("date")
        if stage not in _STAGE_PRIORITY or not isinstance(date, datetime):
            continue
        if is_amendment_noise(h.get("title")):
            continue
        key = (_STAGE_PRIORITY[stage], date)
        if best is None or key < (best[0], best[1]):
            best = (key[0], date, h)
    if best is None:
        return None
    return best[2].get("stage"), best[1], best[2]


def build_bridge_rows(
    projects: list[dict[str, Any]],
    funding_docs_by_sid: dict[str, dict[str, Any]] | None = None,
    *,
    min_n: int = 10,
    limit: int = 100,
    min_amount: float | None = None,
    scope: str | None = None,
    lang: str = "el",
) -> dict[str, Any]:
    funding = funding_docs_by_sid or {}

    funding_days = transition_days(projects, "funding_call", "tendered")
    any_days: list[float] = []
    for p in projects:
        dates = _first_dates(p.get("stage_history"))
        tendered = dates.get("tendered")
        pres = [dates[s] for s in PRETENDER_STAGES if s in dates]
        if tendered and pres and min(pres) <= tendered:
            any_days.append((tendered - min(pres)).total_seconds() / 86400)

    if len(funding_days) >= min_n:
        basis = {"method": "funding_call→tendered", "n": len(funding_days),
                 **_stats(funding_days)}
    elif len(any_days) >= min_n:
        basis = {"method": "πρώτο σήμα→tendered", "n": len(any_days),
                 **_stats(any_days)}
    else:
        basis = {"method": "ανεπαρκές δείγμα", "n": max(len(funding_days), len(any_days)),
                 "p25_days": None, "median_days": None, "p75_days": None}

    now = datetime.now(timezone.utc)
    rows: list[dict[str, Any]] = []
    excluded_amendment_only = 0
    for p in projects:
        history = p.get("stage_history") or []
        dates = _first_dates(history)
        if "tendered" in dates:
            continue  # το bridge αφορά ό,τι ΔΕΝ έχει προκηρυχθεί ακόμα
        milestone = _milestone(history)
        if milestone is None:
            excluded_amendment_only += 1
            continue
        stage, funded_at, milestone_entry = milestone
        if funded_at.tzinfo is None:
            funded_at = funded_at.replace(tzinfo=timezone.utc)

        clean_refs = [{
            "stage": h.get("stage"),
            "date": h.get("date").isoformat()
            if isinstance(h.get("date"), datetime) else None,
            "source": h.get("source"),
            "source_id": h.get("source_id"),
            "title": (h.get("title") or "")[:120],
        } for h in history if h.get("stage") in PRETENDER_STAGES
            and not is_amendment_noise(h.get("title"))][:6]

        sid = str(milestone_entry.get("source_id") or "")
        fund = funding.get(sid) or {}
        amount = fund.get("amount_eur")
        amount_source = "doc" if amount else None
        if amount is None:
            amount = extract_amount_from_text(fund.get("enriched_text"))
            amount_source = "text" if amount else None
        amount_scope = _AMOUNT_SCOPE.get(stage) if amount else None
        if scope and amount_scope != scope:
            continue
        if min_amount is not None and (amount is None or float(amount) < min_amount):
            continue

        window = None
        if basis["p25_days"] is not None:
            window = {
                "start": (funded_at + timedelta(days=basis["p25_days"])).date().isoformat(),
                "end": (funded_at + timedelta(days=basis["p75_days"])).date().isoformat(),
                "median": (funded_at + timedelta(days=basis["median_days"])).date().isoformat(),
            }

        entry_title = " ".join(str(milestone_entry.get("title") or "").split())
        canon_title = " ".join(str(p.get("canonical_title") or "").split())
        display_title = entry_title or canon_title
        if is_amendment_noise(display_title) and not is_amendment_noise(canon_title):
            display_title = canon_title

        rows.append({
            "project_key": p.get("key"),
            "title": display_title[:160],
            "canonical_title": canon_title[:160],
            "authority": _authority_of(p),
            "stage": stage,
            "stage_label": _STAGE_LABELS.get(stage, stage),
            "funded_at": funded_at.date().isoformat(),
            "days_since_funding": (now - funded_at).days,
            "amount_eur": float(amount) if amount else None,
            "amount_source": amount_source,
            "amount_scope": amount_scope,
            "funder": fund.get("subject") or None,
            "window": window,
            "refs": clean_refs,
        })

    rows.sort(key=lambda r: (
        (r["window"] or {}).get("start") or "9999-12-31",
        -(r["amount_eur"] or 0),
        -r["days_since_funding"],
    ))
    methodology = (
        "Ορόσημο = ισχυρότερο ΚΑΘΑΡΟ στάδιο (όχι τροποποιήσεις/ανακλήσεις). "
        "Παράθυρο προκήρυξης = ημερομηνία οροσήμου + ιστορικό διάστημα "
        "(P25–P75) από πραγματικές μεταβάσεις του project graph. Δεν είναι "
        "πρόβλεψη· με n<10 δεν εμφανίζεται παράθυρο (abstention). "
        "Το ποσό δίνεται με scope: «project» = ποσό της πράξης, «call» = "
        "ταβάνι πρόσκλησης/προγράμματος (όχι ποσό του έργου)."
        if lang != "en" else
        "Milestone = strongest CLEAN stage (amendments/revocations excluded). "
        "Tender window = milestone date + historical spread (P25–P75) from "
        "real project-graph transitions. Not a forecast; with n<10 no window "
        "is shown (abstention). Amount scope: “project” = the act's amount, "
        "“call” = call/programme ceiling (not the project's amount)."
    )
    return {
        "rows": rows[:limit],
        "total": len(rows),
        "excluded_amendment_only": excluded_amendment_only,
        "basis": basis,
        "generated_at": now.isoformat(),
        "methodology": methodology,
    }


async def load_bridge(
    db: Any, *, limit: int = 100, min_amount: float | None = None, min_n: int = 10,
    scope: str | None = None, lang: str = "el",
) -> dict[str, Any]:
    from bson import ObjectId

    projects = [p async for p in db["projects"].find(
        {"stage_history.stage": {"$in": list(PRETENDER_STAGES)}},
        {"key": 1, "canonical_title": 1, "stage_history": 1, "authorities": 1},
    ).limit(3000)]

    sids: list[ObjectId] = []
    for p in projects:
        for h in (p.get("stage_history") or []):
            sid = h.get("source_id")
            if (h.get("stage") in PRETENDER_STAGES and sid
                    and str(h.get("source")) == "funding_calls"
                    and ObjectId.is_valid(str(sid))):
                sids.append(ObjectId(str(sid)))
    funding_by_sid: dict[str, dict[str, Any]] = {}
    if sids:
        async for f in db["funding_calls"].find(
                {"_id": {"$in": list(set(sids))}},
                {"amount_eur": 1, "subject": 1, "issue_date": 1, "enriched_text": 1}):
            funding_by_sid[str(f["_id"])] = f
    return build_bridge_rows(
        projects, funding_by_sid,
        min_n=min_n, limit=limit, min_amount=min_amount, scope=scope,
        lang=lang,
    )
