"""Registry key matching — όνομα γράφου → key invest_companies.

Το risk/scenarios είναι key-based· το Live Object δίνει ΑΦΜ/όνομα γράφου.
Deterministic: fold + αφαίρεση εταιρικών καταλήξεων (ΑΕΒΕ/AEBE/Α.Ε.Β.Ε.!) +
containment (min 6). ΠΟΤΕ fuzzy μαντεψιά χωρίς σαφή βάση.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any

logger = logging.getLogger(__name__)

_SUFFIX_TOKENS = frozenset({
    "αεβε", "αε", "αεε", "ετε", "ικε", "οε", "εε", "σα", "λτδ",
    "aebe", "aebee", "ae", "sae", "sa", "plc", "ltd", "inc", "co",
    "αεβε", "μονοπροσωπη", "ιδιωτικη", "κεφαλαιουχικη",
    # ναυτιλιακές/λοιπές καταλήξεις — ΑΝΕ (ελληνικά) ↔ ANE (λατινικά)!
    "ανε", "ane", "αεε", "aee", "επε", "epe", "αεκ", "aek",
    "οε", "oe", "εε", "ee",
})
_MIN_CONTAIN = 6


def _norm(s: Any) -> list[str]:
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("ς", "σ").replace(".", "").lower()
    return re.findall(r"[a-z0-9α-ω]+", s)


def base_name(s: Any) -> str:
    """Pure: «ΠΛΑΙΣΙΟ COMPUTERS Α.Ε.Β.Ε.» → «πλαισιο computers»."""
    return " ".join(t for t in _norm(s) if t not in _SUFFIX_TOKENS)


def best_key(mc_name: str,
             candidates: list[tuple[str, str]]) -> str | None:
    """Pure: πιο σίγουρο key (exact base → containment min 6)."""
    target = base_name(mc_name)
    if not target or len(target) < _MIN_CONTAIN:
        return None
    exact = [k for k, n in candidates if base_name(n) == target]
    if exact:
        return exact[0]
    subs: list[tuple[int, str]] = []
    t_toks = target.split()
    for k, n in candidates:
        b = base_name(n)
        if len(b) < _MIN_CONTAIN or b == target:
            continue
        if b.startswith(target + " ") or target.startswith(b + " "):
            subs.append((len(b), k))
            continue
        # ΑΝΕ↔ANE κ.λπ.: ίδια πρώτα 2 tokens (min 4 γράμματα το καθένα)
        b_toks = b.split()
        if (len(t_toks) >= 2 and len(b_toks) >= 2
                and all(len(t) >= 4 for t in t_toks[:2])
                and t_toks[:2] == b_toks[:2]):
            subs.append((len(b), k))
    if subs:
        subs.sort()
        return subs[0][1]
    return None


async def find_registry_key(db: Any, mc_name: str) -> str | None:
    """Αναζήτηση key στο invest_companies (batch, fail-safe)."""
    if not mc_name:
        return None
    try:
        cands = [(str(r.get("key")), str(r.get("name") or ""))
                 async for r in db["invest_companies"].find(
                     {}, {"key": 1, "name": 1}).limit(6000)]
        return best_key(mc_name, cands)
    except Exception as exc:  # noqa: BLE001
        logger.warning("registry key lookup skipped: %s", exc)
        return None
