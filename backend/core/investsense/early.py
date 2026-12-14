"""InvestSense early signals — personalized feed για TenderSense suppliers.

Τα invest signals (ΣΔΙΤ/RRF/Growthfund/Enterprise Greece) = **pre-tender**:
το ίδιο έργο που τώρα είναι «market_testing» μπορεί σε μήνες να βγει ΚΗΜΔΗΣ
διαγωνισμός. Το feed τα δείχνει **πριν** βγουν, με deterministic relevance
(stemmed token overlap με τον κατάλογο του χρήστη — μηδέν AI κόστος).
"""
from __future__ import annotations

from typing import Any

from backend.core.ai.domain_lexicons import (
    classify_domain_text,
    classify_other_domain,
    lexicons_for_roots,
)
from backend.core.matching.engine import GENERIC_KEYWORD_TERMS
from backend.utils.greek_morph import stem_set, stem_token
from backend.utils.greek_text import normalize as gnorm

STAGE_RANK = {
    "tender": 0, "market_testing": 1, "tender_preparation": 2,
    "announced": 3, "planning": 4,
}
HOT_STAGES = tuple(STAGE_RANK)

# Corporate/M&A news is not a pre-tender public-procurement signal.
_EXCLUDED_SIGNAL_TYPES = {"ma", "corporate_action", "news", "unknown"}

# Stop stems — κοινές λέξεις ΔΕΝ μετράνε ως «relevance» («για/και/απο»
# έβγαζαν ψευδή rel=5). Reuse του GENERIC_KEYWORD_TERMS του matcher + extras.
_EXTRA_STOP = {
    "που", "αυτο", "αυτη", "οπως", "μετα", "πανω", "κατω", "ολα", "ολες",
    "νεο", "νεα", "ετσι", "ισως", "ηδη", "μαζι", "ενω", "οταν", "επειδη",
}
_STOP_STEMS = {stem_token(gnorm(w))
               for w in (set(GENERIC_KEYWORD_TERMS) | _EXTRA_STOP)}

# ICT hardware is not fully represented by the software/network taxonomy.
# These tokens let a hardware-only signal pass without opening the door to
# environmental/energy permits that merely mention networks or infrastructure.
_ICT_STRONG_TERMS = (
    "υπολογιστ", "η/υ", "laptop", "notebook", "desktop", "workstation",
    "server", "εξυπηρετητ", "οθον", "εκτυπωτ", "περιφερειακ",
    "data center", "κεντρο δεδομενων", "storage", "αποθηκευτ",
    "switch", "router", "firewall", "cloud", "saas", "iaas", "paas",
    "λογισμικ", "software", "πληροφοριακ", "πληροφορικ",
    "κυβερνοασφαλ", "cybersecurity", "τηλεπικοινωνι", "telecom",
    "δικτυακο εξοπλισμο", "δικτυων δεδομενων", "δικτυ επικοινωνιων",
    "ψηφιακ", "sap", "erp", "siem", "soc",
)


def signal_in_scope(signal: dict[str, Any], scope: Any) -> bool:
    """Universal domain gate for early pre-tender signals.

    A user with a domain scope must not receive another domain's signals.
    ICT users additionally need an ICT sector or a concrete ICT hardware
    term; unclassified signals are not allowed to fill the feed. Users
    without a scope/profile keep the previous behaviour (honest abstention).
    """
    if str(signal.get("signal_type") or "") in _EXCLUDED_SIGNAL_TYPES:
        return False
    if scope is None or not getattr(scope, "roots", None):
        return True
    text = f"{signal.get('title') or ''} {signal.get('authority') or ''}"
    if getattr(scope, "is_ict", False):
        hay = gnorm(text).lower()
        if any(term in hay for term in _ICT_STRONG_TERMS):
            return True
        return False
    if classify_other_domain(text, scope.roots):
        return False
    lexicons = lexicons_for_roots(scope.roots)
    if not lexicons:
        return True
    return classify_domain_text(text, lexicons) is not None


def rank_signals(
    signals: list[dict[str, Any]], vocab: set[str], *, limit: int = 12,
) -> list[dict[str, Any]]:
    """Score = κοινά stems (signal title ↔ user vocabulary), χωρίς stopwords.

    Σειρά: score desc → stage rank (tender=πιο ζεστό) → budget desc.
    Επιστρέφει τα top-limit με `matched_terms`.
    """
    scored: list[tuple[int, int, float, dict[str, Any], list[str]]] = []
    for s in signals:
        tokens = stem_set(gnorm(str(s.get("title") or ""))) - _STOP_STEMS
        common = sorted((tokens & vocab) - _STOP_STEMS) if vocab else []
        stage = STAGE_RANK.get(str(s.get("stage") or ""), 9)
        budget = float(s.get("budget_eur") or 0.0)
        scored.append((len(common), stage, budget, s, common[:6]))
    if vocab:
        scored = [row for row in scored if row[0] > 0]
    scored.sort(key=lambda t: (-t[0], t[1], -t[2]))
    out = []
    for score, _stage, _budget, s, common in scored[:limit]:
        out.append({
            "id": str(s.get("_id") or ""),
            "title": s.get("title"),
            "stage": s.get("stage"),
            "signal_type": s.get("signal_type"),
            "budget_eur": s.get("budget_eur"),
            "authority": s.get("authority"),
            "source": s.get("source"),
            "source_id": s.get("source_id"),
            "source_url": s.get("source_url"),
            "mis": s.get("mis"),
            "linked_to_project": s.get("linked_to_project"),
            "contractors": (s.get("contractors") or [])[:3],
            "matched_terms": common,
            "relevance_score": score,
        })
    return out
