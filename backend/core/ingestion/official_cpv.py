"""Official CPV index — τοπικό αρχείο `data/cpv.json` (9.454 codes).

Χρησιμοποιείται για **επικύρωση/κανονικοποίηση** των CPV που προτείνει
το AI (LLM + semantic shortlist) και για έλεγχο ύπαρξης στο επίσημο
αρχείο. **Καμία keyword/regex εικασία** — η επιλογή CPV γίνεται από το
AI matching (`cpv_suggester`) και την επιβεβαιώνει ο άνθρωπος.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).resolve().parents[3] / "data" / "cpv.json"


@lru_cache(maxsize=1)
def load_index() -> dict[str, str]:
    """{8ψήφιο code: ελληνική περιγραφή} από το επίσημο αρχείο."""
    try:
        data = json.loads(_DATA.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, str] = {}
    for row in data if isinstance(data, list) else []:
        code = re.sub(r"\D", "", str((row or {}).get("code") or ""))
        if len(code) >= 8:
            out[code[:8]] = str(row.get("description_el") or "")
    return out


@lru_cache(maxsize=1)
def cpv_prefixes() -> frozenset[str]:
    """2/4/8ψήφια prefixes που υπάρχουν στο επίσημο αρχείο."""
    out: set[str] = set()
    for code in load_index():
        out.update({code[:2], code[:4], code[:8]})
    return frozenset(out)


def resolve_cpv(code: str | None) -> str | None:
    """Κανονικοποίηση σε έγκυρο 8ψήφιο (ή root) — αλλιώς None."""
    digits = re.sub(r"\D", "", str(code or ""))
    if len(digits) < 2:
        return None
    index = load_index()
    if len(digits) >= 8 and digits[:8] in index:
        return digits[:8]
    for cand in (digits[:4] + "0000", digits[:2] + "000000"):
        if len(cand) == 8 and cand in index:
            return cand
    return None


def is_valid_cpv(code: str | None) -> bool:
    return resolve_cpv(code) is not None

def is_specific_cpv(code: str | None) -> bool:
    """False μόνο για division roots (xx000000) — π.χ. 72000000/79000000."""
    resolved = resolve_cpv(code)
    if not resolved:
        return False
    return resolved[2:] != "000000"


def label_for(code: str | None) -> str:
    resolved = resolve_cpv(code)
    return load_index().get(resolved, "") if resolved else ""
