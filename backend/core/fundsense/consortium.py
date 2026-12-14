"""FundSense — Consortium Builder v1 (graph-based partner suggestions).

Deterministic: από το κείμενο της πρόσκλησης συνάγονται CPV divisions
(keyword→division map) και προτείνονται εταίροι από τον γράφο ΚΗΜΔΗΣ
(contractors με αποδεδειγμένη δραστηριότητα στις κατηγορίες).

Καμία LLM επιλογή. Abstention όταν δεν υπάρχει ένδειξη κατηγορίας.
Η βάση καλύπτει ελληνικές επιχειρήσεις — οι διεθνείς εταίροι είναι
ρητό gap (όχι ψευδής πληρότητα).
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

CONSORTIUM_VERSION = 1

KEYWORD_DIVISIONS: dict[str, list[str]] = {
    "πληροφορικ": ["72", "48"],
    "software": ["72", "48"],
    "λογισμικ": ["72", "48"],
    "κυβερνοασφ": ["72", "48"],
    "cloud": ["72", "48"],
    "δεδομεν": ["72", "48"],
    "τηλεπικοινων": ["32", "64"],
    "δικτυ": ["72", "32"],
    "ιατρικ": ["33", "85"],
    "υγει": ["85", "33"],
    "φαρμακ": ["33"],
    "ενεργει": ["09", "71"],
    "ηλεκτρ": ["09", "31"],
    "ανανεωσιμ": ["09"],
    "κατασκευ": ["45"],
    "οδοποι": ["45"],
    "κτιρι": ["45"],
    "μεταφορ": ["60", "63"],
    "οχηματ": ["34"],
    "ναυτιλ": ["34", "63"],
    "εκπαιδευ": ["80"],
    "ερευν": ["73"],
    "περιβαλλον": ["90", "71"],
    "τροφιμ": ["15"],
    "γεωργ": ["03", "77"],
    "ασφαλ": ["79", "35"],
    "καθαριοτ": ["90"],
    "διαχειρισ": ["79", "72"],
}

_DIVISION_LABEL = {
    "03": "Γεωργία", "09": "Ενέργεια", "15": "Τρόφιμα", "31": "Ηλεκτρικός εξοπλισμός",
    "32": "Τηλεπικοινωνίες", "33": "Ιατρικός εξοπλισμός", "34": "Οχήματα",
    "35": "Εξοπλισμός ασφαλείας", "45": "Κατασκευές", "48": "Λογισμικό/πακέτα",
    "60": "Μεταφορές", "63": "Υποστηρικτικές μεταφορές", "64": "Ταχυδρομικές",
    "71": "Μελέτες/τεχνικές", "72": "Πληροφορική", "73": "Έρευνα",
    "77": "Γεωργικές υπηρεσίες", "79": "Επιχειρηματικές υπηρεσίες",
    "80": "Εκπαίδευση", "85": "Υγεία", "90": "Περιβάλλον",
}


def _clean(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _fold(value: Any) -> str:
    text = unicodedata.normalize("NFD", _clean(value))
    return "".join(c for c in text if unicodedata.category(c) != "Mn").lower()


def _call_texts(opportunity: dict[str, Any]) -> list[str]:
    raw = opportunity.get("raw") or {}
    out = [opportunity.get("title"), opportunity.get("summary")]
    for key in ("topicConditions", "specificObjective", "destinationDescription",
                "eligibilityConditions"):
        value = raw.get(key)
        if value:
            out.append(value)
    return [t for t in (_clean(v) for v in out) if t]


def infer_divisions(opportunity: dict[str, Any]) -> dict[str, Any]:
    """CPV divisions από δομημένα cpv_codes ή keyword map του κειμένου."""
    structured: set[str] = set()
    for code in (opportunity.get("cpv_codes") or []):
        code = re.sub(r"\D", "", str(code))
        if len(code) >= 2:
            structured.add(code[:2])
    if structured:
        return {"divisions": sorted(structured), "method": "cpv_codes",
                "matched_keywords": []}
    text = _fold(" ".join(_call_texts(opportunity)))
    found: dict[str, list[str]] = {}
    for keyword, divisions in KEYWORD_DIVISIONS.items():
        if keyword in text:
            for div in divisions:
                found.setdefault(div, []).append(keyword)
    return {
        "divisions": sorted(found),
        "method": "keywords" if found else "none",
        "matched_keywords": sorted({k for v in found.values() for k in v}),
    }


def _days_since(value: Any, now: datetime) -> int | None:
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return max(0, (now - dt).days)
    return None


def rank_partners(rows: list[dict[str, Any]], divisions: list[str],
                  limit: int = 8,
                  now: datetime | None = None) -> list[dict[str, Any]]:
    """Pure scoring: CPV overlap .6 · δραστηριότητα .25 · πρόσφατη .15."""
    now = now or datetime.now(timezone.utc)
    wanted = set(divisions)
    if not wanted:
        return []
    max_value = max((float(r.get("value") or 0) for r in rows), default=0)
    scored: list[dict[str, Any]] = []
    for row in rows:
        row_divs = {str(d) for d in (row.get("divisions") or []) if d}
        overlap = sorted(wanted & row_divs)
        if not overlap:
            continue
        cpv = len(overlap) / len(wanted)
        value = float(row.get("value") or 0)
        activity = (math.log1p(value) / math.log1p(max_value)
                    if max_value > 0 else 0.0)
        days = _days_since(row.get("last"), now)
        recency = 1.0 if days is not None and days <= 365 else (
            0.5 if days is not None else 0.0)
        score = round(0.6 * cpv + 0.25 * activity + 0.15 * recency, 3)
        labels = [_DIVISION_LABEL.get(d, d) for d in overlap]
        reasons = [
            "Κοινές κατηγορίες: " + ", ".join(labels),
            f"{int(row.get('n') or 0)} συμβάσεις · "
            f"{value:,.0f} €".replace(",", "."),
        ]
        if days is not None:
            reasons.append(f"Τελευταία σύμβαση: πριν {days} ημέρες")
        scored.append({
            "vat": row.get("vat") or row.get("_id"),
            "name": row.get("name") or "",
            "score": score,
            "overlap_divisions": overlap,
            "n_contracts": int(row.get("n") or 0),
            "value_eur": round(value, 2),
            "last_contract_days": days,
            "reasons": reasons,
        })
    scored.sort(key=lambda r: (-r["score"], -r["n_contracts"]))
    return scored[:max(1, limit)]


async def suggest_partners(db: Any, opportunity: dict[str, Any],
                           own_vat: str | None = None,
                           limit: int = 8) -> dict[str, Any]:
    inferred = infer_divisions(opportunity)
    divisions = inferred["divisions"]
    if not divisions:
        return {
            "version": CONSORTIUM_VERSION,
            "source_id": opportunity.get("source_id"),
            "status": "insufficient",
            "divisions": [], "candidates": [],
            "gaps": ["Δεν προκύπτει κατηγορία CPV από την πρόσκληση — "
                     "χρειάζεται χειροκίνητη επιλογή εταίρων."],
            "disclaimer": ("Καμία σύσταση χωρίς ένδειξη κατηγορίας."),
        }
    pipe = [
        {"$unwind": "$objects"},
        {"$unwind": "$objects.cpvs"},
        {"$addFields": {"div": {"$substrCP": ["$objects.cpvs", 0, 2]}}},
        {"$match": {"div": {"$in": divisions}}},
        {"$unwind": "$contractors"},
        {"$group": {
            "_id": "$contractors.vat_number",
            "name": {"$last": "$contractors.name"},
            "n": {"$sum": 1},
            "value": {"$sum": {"$ifNull": [
                "$objects.cost_without_vat", 0]}},
            "last": {"$max": "$contract_signed_date"},
            "divisions": {"$addToSet": "$div"},
        }},
        {"$match": {"_id": {"$nin": [None, "", own_vat or ""]}}},
        {"$sort": {"n": -1}},
        {"$limit": 150},
    ]
    try:
        rows = await db["kimdis_contracts"].aggregate(pipe).to_list(150)
    except Exception:  # noqa: BLE001
        rows = []
    candidates = rank_partners(rows, divisions, limit=limit)
    gaps: list[str] = []
    if len(divisions) >= 2:
        pass
    gaps.append("Η βάση προτείνει ελληνικές επιχειρήσεις με αποδεδειγμένη "
                "δραστηριότητα. Για διεθνή κοινοπραξία χρειάζονται ξένοι "
                "εταίροι (εξωτερική αναζήτηση/δίκτυο).")
    return {
        "version": CONSORTIUM_VERSION,
        "source_id": opportunity.get("source_id"),
        "status": "ok" if candidates else "insufficient",
        "divisions": divisions,
        "division_labels": [_DIVISION_LABEL.get(d, d) for d in divisions],
        "method": inferred["method"],
        "matched_keywords": inferred["matched_keywords"],
        "candidates": candidates,
        "gaps": gaps if candidates else gaps + [
            "Δεν βρέθηκαν εταίροι με δραστηριότητα στις κατηγορίες."],
        "disclaimer": ("Προτάσεις βάσει ιστορικού αναθέσεων (ΚΗΜΔΗΣ) — "
                       "δεν αποτελούν σύσταση συνεργασίας· ελέγξτε "
                       "συμβατότητα, διαθεσιμότητα και επιλεξιμότητα."),
    }
