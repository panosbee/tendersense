"""FundSense F4a — Discover v0: ευκαιρίες χρηματοδότησης (καθαρό corpus).

Πηγή v0: `funding_calls` με call_type «πρόσκληση χρηματοδότησης» (388 docs).
Deterministic φίλτρα (καμία εικασία):
- εκτός: τροποποιήσεις/ανακλήσεις/παρατάσεις/διευκρινίσεις (is_amendment_noise)
- εκτός: procurement/θέσεις (υποβολή προσφοράς, διαπραγμάτευση, ανάθεση,
  πρόσληψη, εκδήλωση ενδιαφέροντος, εντολή, παροχή υπηρεσιών)
- ποσό: δομημένο πεδίο ή deterministic extraction από enriched_text
- προθεσμία: μόνο όταν υπάρχει ρητό marker (προθεσμία/έως/μέχρι/ως την) και η
  ημερομηνία είναι μετά την έκδοση και εντός 540 ημερών — αλλιώς None
  (καμία ψευδής προθεσμία· status «unknown»).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any

from backend.core.fundsense.bridge import (
    _norm_greek,
    extract_amount_from_text,
    is_amendment_noise,
)

FUNDING_CALL_TYPE = "πρόσκληση χρηματοδότησης"

_RAW_HARD_NEGATIVE = (
    # procurement / θέσεις / εταιρικά
    "εκδηλωση ενδιαφερτοσ", "ενδιαφεροντοσ", "προσφορ", "διαπραγματευσ",
    "αναθεσ", "προσληψ", "εντολ", "παροχησ υπηρεσιων",
    # αποτελέσματα / διοικητικά / ολοκληρώσεις (v2 από live scan)
    "ολοκληρωση εργου", "ανακηρυξη", "κατακυρωση", "αποτελεσμα", "πρακτικ",
    "συγκροτηση", "επιτροπ", "συμβαση", "διενεργειασ", "προμηθει", "ορισμο",
    "υγειονομικου", "καθαριοτητ", "πλυσιματοσ", "catering", "ενοικιασ",
    "μισθωσ", "δελτιο τυπου",
)
# Κανονικοποίηση με τον ΙΔΙΟ κανόνα όπως το κείμενο (casefold → τελικό ς = σ)
_HARD_NEGATIVE = tuple(_norm_greek(m) for m in _RAW_HARD_NEGATIVE)

# Υποχρεωτικό θετικό σήμα για πηγές πέραν του espa: χρηματοδοτικά προγράμματα.
_STRONG_FUNDING = (
    "δραση", "δρασεισ", "ππα", "τπα", "εσπα", "χρηματοδοτ", "προγραμμ",
    "ταμει", "ενισχυσ", "επιχορηγ", "επενδυτικ", "αναπτυξιακ", "ενταξ",
)


def is_funding_opportunity(
    subject: Any, call_type: Any, source: Any = None,
) -> bool:
    if str(call_type or "") != FUNDING_CALL_TYPE:
        return False
    if is_amendment_noise(subject):
        return False
    norm = _norm_greek(subject)
    if any(marker in norm for marker in _HARD_NEGATIVE):
        return False
    if str(source or "") == "espa":
        return True
    return any(marker in norm for marker in _STRONG_FUNDING)


_DEADLINE_MARKERS = (
    r"(?:προθεσμ\w{0,25}|εως|μεχρι|ως την|ως τις|καταληκτικ\w{0,20}"
    r"|ληξ\w{0,12}|αργοτερο)"
)
_DEADLINE_RX = re.compile(
    _DEADLINE_MARKERS
    + r"\D{0,80}?(\d{1,2})[/.\-](\d{1,2})[/.\-](20\d{2})",
    re.IGNORECASE,
)
_GREEK_MONTH_RX = re.compile(
    _DEADLINE_MARKERS
    + r"\D{0,80}?(\d{1,2})\s+(ιανουαρ\w*|φεβρουαρ\w*|μαρτι\w*|απριλι\w*"
    r"|μαι\w*|ιουνι\w*|ιουλι\w*|αυγουστ\w*|σεπτεμβρ\w*|οκτωβρ\w*"
    r"|νοεμβρ\w*|δεκεμβρ\w*)(?:\s+(\d{4}))?",
    re.IGNORECASE,
)
_MONTH_NUMBERS = {
    "ιανουαρ": 1, "φεβρουαρ": 2, "μαρτι": 3, "απριλι": 4, "μαι": 5,
    "ιουνι": 6, "ιουλι": 7, "αυγουστ": 8, "σεπτεμβρ": 9, "οκτωβρ": 10,
    "νοεμβρ": 11, "δεκεμβρ": 12,
}

# Περιφέρειες (normalized stems) — για region predicate/εμφάνιση.
_REGIONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("κεντρικη μακεδον",), "Κεντρική Μακεδονία"),
    (("δυτικη μακεδον",), "Δυτική Μακεδονία"),
    (("ανατολικη μακεδον", "θρακη"), "Ανατολική Μακεδονία & Θράκη"),
    (("δυτικη ελλαδ",), "Δυτική Ελλάδα"),
    (("στερεα ελλαδ",), "Στερεά Ελλάδα"),
    (("ιονιων",), "Ιόνια Νησιά"),
    (("ηπειρου", "ηπειρος"), "Ήπειρος"),
    (("θεσσαλ",), "Θεσσαλία"),
    (("πελοποννησ",), "Πελοπόννησος"),
    (("κρητ",), "Κρήτη"),
    (("νοτιου αιγαιου",), "Νότιο Αιγαίο"),
    (("βορειου αιγαιου",), "Βόρειο Αιγαίο"),
    (("αττικ",), "Αττική"),
)


def extract_region(text: Any) -> str | None:
    """Πρώτη αναφερόμενη περιφέρεια (normalized stems) ή None — deterministic."""
    norm = _norm_greek(text)
    best: tuple[int, str] | None = None
    for stems, name in _REGIONS:
        for stem in stems:
            pos = norm.find(stem)
            if pos >= 0 and (best is None or pos < best[0]):
                best = (pos, name)
    return best[1] if best else None


def _fold_keep(text: Any) -> str:
    """Πεζά + χωρίς τόνους, ΚΡΑΤΩΝΤΑΣ ψηφία/σύμβολα/κενά (για regex)."""
    s = unicodedata.normalize("NFD", str(text or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.casefold()


def _month_from_token(token: str) -> int | None:
    for stem, month in _MONTH_NUMBERS.items():
        if token.startswith(stem):
            return month
    return None


def extract_deadline(text: Any, issue: datetime | None) -> date | None:
    """Ρητή προθεσμία (ψηφιακή ή με ελληνικό μήνα) μόνο· μετά την έκδοση και
    εντός 540 ημερών. Year-less ελληνική ημερομηνία → έτος έκδοσης (ή +1 αν
    έχει περάσει). Καμία ψευδής προθεσμία: αλλιώς None."""
    raw = str(text or "")
    if not raw:
        return None
    if issue is not None and issue.tzinfo is None:
        issue = issue.replace(tzinfo=timezone.utc)
    folded = _fold_keep(raw)
    found: list[date] = []

    for m in _DEADLINE_RX.finditer(folded):
        try:
            d = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)),
                         tzinfo=timezone.utc)
        except ValueError:
            continue
        if issue is not None and not (issue < d <= issue + timedelta(days=540)):
            continue
        found.append(d.date())

    for m in _GREEK_MONTH_RX.finditer(folded):
        month = _month_from_token(m.group(2))
        if month is None:
            continue
        year = int(m.group(3)) if m.group(3) else None
        years = [year] if year else (
            [issue.year, issue.year + 1] if issue is not None else [])
        for y in years:
            try:
                d = datetime(y, month, int(m.group(1)), tzinfo=timezone.utc)
            except ValueError:
                continue
            if issue is not None and not (issue < d <= issue + timedelta(days=540)):
                continue
            found.append(d.date())

    return min(found) if found else None


def build_opportunities(
    docs: list[dict[str, Any]],
    *,
    limit: int = 100,
    min_amount: float | None = None,
    only_open: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    today = today or datetime.now(timezone.utc).date()
    candidates = 0
    rows: list[dict[str, Any]] = []
    by_source: dict[str, int] = {}
    with_amount = with_deadline = 0

    for d in docs:
        subject = str(d.get("subject") or "")
        if not is_funding_opportunity(subject, d.get("call_type"),
                                      d.get("source")):
            continue
        candidates += 1
        by_source[d.get("source") or "—"] = by_source.get(d.get("source") or "—", 0) + 1

        issued = d.get("issue_date")
        if isinstance(issued, datetime) and issued.tzinfo is None:
            issued = issued.replace(tzinfo=timezone.utc)

        amount = d.get("amount_eur")
        amount_source = "doc" if amount else None
        if amount is None:
            amount = extract_amount_from_text(d.get("enriched_text"))
            amount_source = "text" if amount else None
        if min_amount is not None and (amount is None or float(amount) < min_amount):
            continue

        deadline = extract_deadline(d.get("enriched_text"), issued)
        days_left = (deadline - today).days if deadline else None
        if deadline is None:
            status = "unknown"
        elif deadline >= today:
            status = "open"
        else:
            status = "closed"
        urgency = ("expiring"
                   if days_left is not None and 0 <= days_left <= 14
                   else status)
        if only_open and status != "open":
            continue

        if amount:
            with_amount += 1
        if deadline:
            with_deadline += 1
        region = extract_region(
            f"{subject} {d.get('organization') or ''}")
        rows.append({
            "ada": d.get("ada"),
            "title": " ".join(subject.split())[:180],
            "source": d.get("source"),
            "organization": d.get("organization"),
            "cpv_codes": list(d.get("cpv_codes") or []),
            "sectors": list(d.get("sectors") or []),
            "region": region,
            "issued_at": issued.date().isoformat() if issued else None,
            "days_since_issue": (today - issued.date()).days if issued else None,
            "amount_eur": float(amount) if amount else None,
            "amount_source": amount_source,
            "deadline": deadline.isoformat() if deadline else None,
            "days_left": days_left,
            "status": status,
            "urgency": urgency,
        })

    _rank = {"expiring": 0, "open": 1, "unknown": 2, "closed": 3}
    ordered = sorted(rows, key=lambda r: r["issued_at"] or "", reverse=True)
    ordered.sort(key=lambda r: (
        _rank[r["urgency"]],
        r["days_left"] if r["days_left"] is not None else 10**6,
    ))
    return {
        "rows": ordered[:limit],
        "total": len(rows),
        "stats": {
            "candidates": candidates,
            "with_amount": with_amount,
            "with_deadline": with_deadline,
            "open": sum(1 for r in rows if r["status"] == "open"),
            "expiring": sum(1 for r in rows if r["urgency"] == "expiring"),
            "with_region": sum(1 for r in rows if r["region"]),
            "by_source": dict(sorted(by_source.items(),
                                     key=lambda kv: -kv[1])),
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "methodology": (
            "Discover v0: μόνο «πρόσκληση χρηματοδότησης» χωρίς τροποποιήσεις/"
            "ανακλήσεις. v2: κόβονται ρητά αποτελέσματα/ολοκληρώσεις/επιτροπές/"
            "προμήθειες/catering και απαιτείται θετικό χρηματοδοτικό σήμα "
            "(Δράση/ΠΠΑ/ΤΠΑ/ΕΣΠΑ/πρόγραμμα/χρηματοδότηση…) πλην πηγής espa. "
            "Ποσό = δομημένο πεδίο ή deterministic εξαγωγή από κείμενο. "
            "Προθεσμία ΜΟΝΟ με ρητό marker και εντός 540 ημερών από την "
            "έκδοση· αλλιώς «άγνωστη»."
        ),
    }


async def load_opportunities(
    db: Any,
    *,
    limit: int = 100,
    min_amount: float | None = None,
    only_open: bool = False,
) -> dict[str, Any]:
    docs = [d async for d in db["funding_calls"].find(
        {"call_type": FUNDING_CALL_TYPE},
        {"subject": 1, "call_type": 1, "issue_date": 1, "ada": 1, "source": 1,
         "organization": 1, "amount_eur": 1, "enriched_text": 1,
         "cpv_codes": 1, "sectors": 1},
    ).sort("issue_date", -1).limit(2000)]
    return build_opportunities(
        docs, limit=limit, min_amount=min_amount, only_open=only_open,
    )
