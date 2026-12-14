"""Γέφυρα CPV: κωδικός → επίσημη περιγραφή (Mongo cpv_codes) με cache.

ΓΙΑΤΙ: το AI gate έβλεπε σκέτους αριθμούς («CPV: 35121700-5») — το μοντέλο
έπρεπε να μαντέψει τι σημαίνει ο κωδικός. Ο πλήρης κατάλογος (9.454 κωδικοί,
με επίσημες περιγραφές el/en) υπάρχει στο Mongo· εδώ τον φτάνουμε στους
reviewers/gates ώστε να κρίνουν το ΕΙΔΟΣ με δομημένη γνώση, όχι μαντεψιά.

Normalization: τα tenders έχουν «35121700-5» (check digit), ο κατάλογος
«35121700» — κόβουμε στο «-». Cache in-process· graceful degradation (αν δεν
έχει φορτωθεί, επιστρέφεται ο σκέτος κωδικός).
"""
from __future__ import annotations

from typing import Iterable

from loguru import logger

from backend.db.mongo import get_db

_CACHE: dict[str, str] = {}
_LOADED = False


def normalize(code: str) -> str:
    """«35121700-5» → «35121700»· ανθεκτικό σε κενά/None."""
    return str(code or "").split("-")[0].strip()


def _format_label(doc: dict) -> str:
    el = (doc.get("description_el") or "").strip()
    en = (doc.get("description_en") or "").strip()
    return el or en


async def ensure_cpv_cache() -> None:
    """Φορτώνει ΟΛΟΝ τον κατάλογο μία φορά ανά process (μικρός, ~9.5k)."""
    global _LOADED
    if _LOADED:
        return
    try:
        docs = await get_db().cpv_codes.find(
            {}, {"code": 1, "description_el": 1, "description_en": 1},
        ).to_list(length=20000)
        for d in docs:
            code = normalize(d.get("code"))
            label = _format_label(d)
            if code and label:
                _CACHE[code] = label
        _LOADED = True
        logger.info("cpv_names: cached {} CPV descriptions", len(_CACHE))
    except Exception as exc:  # noqa: BLE001 — fail-open: χωρίς labels δουλεύει
        logger.warning("cpv_names: cache load failed (συνεχίζουμε χωρίς labels): {}", exc)


def label_for(code: str) -> str:
    """Sync lookup· κενό string αν ο cache δεν έχει φορτωθεί ή λείπει ο κωδικός."""
    return _CACHE.get(normalize(code), "")


def format_codes(codes: Iterable[str]) -> str:
    """«35121700-5 (Πυροσβεστικά οχήματα), 34100000-7 (Μηχανοκίνητα οχήματα)»."""
    out: list[str] = []
    for code in codes or []:
        name = label_for(code)
        out.append(f"{code} ({name})" if name else str(code))
    return ", ".join(out)
