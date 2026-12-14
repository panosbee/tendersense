"""Πιθανοτικό ζευγάρωμα ένταξη→διακήρυξη (supplementary transitions).

Ο ντετερμινιστικός γράφος ενώνει ΜΟΝΟ με ΟΠΣ/ΑΔΑ (confidence 1.0) — τα
ζεύγη είναι λίγα γιατί τα PDF των διακηρύξεων αργούν να εμπλουτιστούν.
ΑΥΤΟ το module κλείνει αλυσίδες ΠΙΘΑΝΟΤΙΚΑ: τίτλος (χωρίς stopwords) +
ίδιος φορέας + χρονική σειρά + παράθυρο 2 ετών.

Κάθε ζεύγος μπαίνει στον πίνακα μεταβάσεων ΜΕ confidence = Jaccard και
method = "probabilistic_title" — ΠΟΤΕ δεν παρουσιάζεται ως βέβαιο. Ο
πίνακας το σημειώνει και το twin το αναφέρει στις υποθέσεις του.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from backend.db.mongo import get_db

COLLECTION = "project_transitions"

_STOP = {
    "ένταξη", "ενταξη", "πράξη", "πραξη", "πράξης", "πραξης", "της", "του",
    "και", "στο", "στη", "το", "η", "ο", "με", "για", "από", "απο", "που",
    "διακήρυξη", "διακηρυξη", "διακήρυξης", "πρόσκληση", "προσκληση",
    "υποβολή", "υποβολη", "προτάσεων", "προτασεων", "έργο", "εργο",
    "έργου", "εργου", "αναβάθμιση", "αναβαθμιση", "προμήθεια", "προμηθεια",
    "ανάπτυξη", "αναπτυξη", "δήμος", "δημος", "δήμου", "δημου",
    "περιφέρεια", "περιφέρειας", "υπουργείο", "υπουργειου", "νοσοκομείο",
}


_PUBLIC_AUTHORITY_RE = re.compile(
    r"(?:του|της|από το|Το|Η)\s+((?:Γ\.\s*Ν\.?|Γενικ[όο] Νοσοκομε[ίι]ο|Πανεπιστημιακ[όο]"
    r"|Δήμος|Δήμου|Περιφέρεια|Υπουργείο|ΕΦΚΑ|ΟΚΑΝΑ|ΑΣΕΠ|ΟΑΣΑ|Ν\.Π\.Δ\.Δ\.|ΔΕΥΑ"
    r"|Περιφέρειας|Επιμελητήριο|Οργανισμός|Οργανισμού)[^\n,«]{3,90})",
    re.IGNORECASE,
)


def _extract_authority(title: str, text: str) -> str:
    src = f"{title}\n{text or ''}"
    m = _PUBLIC_AUTHORITY_RE.search(src)
    if m:
        return " ".join(m.group(1).split())[:80]
    return ""


_GENITIVE_TO_NOMINATIVE = {
    "δήμου": "δήμος", "δημου": "δημος",
    "περιφέρειας": "περιφέρεια", "περιφερειας": "περιφερεια",
    "υπουργείου": "υπουργείο", "υπουργειου": "υπουργειο",
    "νοσοκομείου": "νοσοκομείο", "νοσοκομειου": "νοσοκομειο",
    "οργανισμού": "οργανισμός", "οργανισμου": "οργανισμος",
    "επιμελητηρίου": "επιμελητήριο",
}


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    words = s.split()
    if words and words[0] in _GENITIVE_TO_NOMINATIVE:
        words[0] = _GENITIVE_TO_NOMINATIVE[words[0]]
    return " ".join(words)


def _tokens(title: str) -> set[str]:
    return {
        w for w in re.findall(r"[α-ωΑ-Ωa-zA-Z0-9]{3,}", _fold(title))
        if w not in _STOP and not w.isdigit()
    }


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _as_dt(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v
    if isinstance(v, str):
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    return None


async def build_probabilistic_transitions(*, limit: int = 0) -> dict[str, Any]:
    """Ζευγάρια ένταξη→διακήρυξη με τίτλο+φορέα+χρόνο → transitions.

    Δεν αγγίζει τα 1.0 ζεύγη του γράφου — μόνο προσθέτει πιθανοτικά.
    """
    db = get_db()
    funding = await db["funding_calls"].find(
        {"call_type": {"$in": ["απόφαση ένταξης", "τεχνικό δελτίο",
                               "ανάληψη υποχρέωσης"]},
         "organization": {"$exists": True}}
    ).to_list(10_000)

    # Ενιαίο pool υποψήφιων διακηρύξεων: tenders (Διαύγεια/ΕΣΗΔΗΣ) + ΚΗΜΔΗΣ notices
    pool: list[dict[str, Any]] = []
    tenders = await db["tenders"].find(
        {"published_at": {"$exists": True},
         "authority_name": {"$exists": True, "$ne": ""}},
        {"title": 1, "published_at": 1, "authority_name": 1, "_id": 1},
    ).sort("published_at", -1).limit(20_000).to_list(20_000)
    for t in tenders:
        pool.append({"title": t.get("title"), "date": t.get("published_at"),
                     "org": t.get("authority_name"), "ref": str(t.get("_id")),
                     "source": "tenders"})
    notices = await db["kimdis_notices"].find(
        {"submission_date": {"$exists": True},
         "organization_name": {"$exists": True, "$ne": ""}},
        {"title": 1, "submission_date": 1, "organization_name": 1,
         "adam": 1, "_id": 1},
    ).limit(20_000).to_list(20_000)
    for n in notices:
        pool.append({"title": n.get("title"), "date": n.get("submission_date"),
                     "org": n.get("organization_name"),
                     "ref": str(n.get("adam") or n.get("_id")),
                     "source": "kimdis"})
    if limit and limit < len(funding):
        funding = funding[:limit]

    # index: φορέας (folded) → pool docs
    by_org: dict[str, list[dict[str, Any]]] = {}
    for d in pool:
        fold = _fold(d.get("org") or "")[:24]
        by_org.setdefault(fold, []).append(d)

    added = 0
    seen: set[tuple[str, str]] = set()
    existing_keys = set()
    async for tr in db[COLLECTION].find({}, {"project_key": 1, "to_stage": 1}):
        if tr.get("to_stage") == "tendered":
            existing_keys.add(tr.get("project_key"))

    for f in funding:
        org = _fold(f.get("organization") or "")[:24]
        if not org:
            # ο φορέας είναι μέσα στο κείμενο της απόφασης
            org = _fold(_extract_authority(
                f.get("subject") or "", f.get("enriched_text") or ""))[:24]
        issue = _as_dt(f.get("issue_date"))
        if not issue or not org:
            continue
        candidates = by_org.get(org) or []
        if not candidates:
            # χαλαρό ταίριασμα φορέα (πρόθεμα — αντέχει κλίσεις/παραφθορές)
            for k, v in by_org.items():
                if k and (org.startswith(k[:4]) or k.startswith(org[:4])):
                    candidates.extend(v)
            candidates = list({c["_id"]: c for c in candidates}.values())
        f_tokens = _tokens(f.get("subject") or "")
        if len(f_tokens) < 3:
            continue
        best: tuple[float, dict[str, Any]] | None = None
        scan_all = False
        if not candidates:
            # φορέας δεν βρέθηκε — παγκόσμιο τίτλο-ταίριασμα (υψηλότερο όριο)
            candidates = pool
            scan_all = True
        for d in candidates:
            pd = _as_dt(d.get("date"))
            if not pd:
                continue
            days = (pd - issue).days
            if not (0 <= days <= 730):
                continue
            j = _jaccard(f_tokens, _tokens(d.get("title") or ""))
            threshold = 0.5 if scan_all else 0.4
            if j < threshold:
                continue
            if best is None or j > best[0]:
                best = (j, d)
        if best is None:
            continue
        j, d = best
        key = f"prob:{f.get('ada')}->{d['ref']}"
        if key in seen:
            continue
        seen.add(key)
        days = (_as_dt(d["date"]) - issue).days
        doc = {
            "project_key": f"prob:{f.get('ada')}",
            "from_stage": "included",
            "to_stage": "tendered",
            "days_elapsed": days,
            "authority": f.get("organization"),
            "confidence": round(j, 2),
            "method": "probabilistic_title",
            "funding_ada": f.get("ada"),
            "tender_id": str(d["ref"]),
            "match_source": d.get("source"),
            "created_at": datetime.now(timezone.utc),
        }
        await db[COLLECTION].update_one(
            {"project_key": doc["project_key"], "from_stage": "included",
             "to_stage": "tendered", "method": "probabilistic_title"},
            {"$set": doc},
            upsert=True,
        )
        added += 1
    logger.info("probabilistic transitions: added={}", added)
    return {"added": added,
            "total_included_tendered": await db[COLLECTION].count_documents(
                {"from_stage": "included", "to_stage": "tendered"})}
