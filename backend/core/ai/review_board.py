"""Agent Review Board — 3 εξειδικευμένοι reviewers αποφασίζουν με consensus.

ΓΙΑΤΙ: το single AI gate (thinking OFF για να μη κόβεται το JSON) έχει
non-determinism στα borderline ζεύγη — το ίδιο input μπορεί να κριθεί
accept ή reject ανάλογα με την κλήση. Για «τέλειο» (πελάτες 2k€) τα borderline
πρέπει να κρίνονται σταθερά και τεκμηριωμένα.

ΛΥΣΗ: 3 reviewers με ΔΙΑΦΟΡΕΤΙΚΟΥΣ ρόλους (όχι κλώνους — τα correlated errors
των ίδιων prompts δεν εξομαλύνονται με ψηφοφορία):
  1. domain_expert  — το ΑΝΤΙΚΕΙΜΕΝΟ είναι το σωστό είδος;
  2. scope_auditor  — καλύπτονται ΟΛΕΣ οι κρίσιμες απαιτήσεις;
  3. skeptic        — ψάχνει ενεργά λόγους ΑΠΟΡΡΙΨΗΣ (devil's advocate).
Consensus: ομοφωνία ή πλειοψηφία· ο Skeptic έχει VETO μόνο με υψηλή
βεβαιότητα (>= veto_confidence) — ασυμμετρία υπέρ της ασφάλειας.

Τρέχει ΜΟΝΟ στο escalation window (borderline), όχι σε όλα τα ζεύγη.
"""
from __future__ import annotations

import asyncio
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import get_llm_client
from backend.core.ai.match_gate import (
    _SYSTEM_PROMPT as _BASE_SYSTEM_PROMPT,
)
from backend.core.ai.match_gate import (
    MatchGateResult,
    _build_user_prompt,
    _gate_call,
    _tender_digest,
)
from backend.models.catalog import CatalogProduct
from backend.models.tender import Tender
from backend.core.matching.engine import ScoreBreakdown

_ROLE_PREAMBLE = """\

=== Ο ΡΟΛΟΣ ΣΟΥ ΣΕ ΑΥΤΗ ΤΗΝ ΚΡΙΣΗ ===
"""

REVIEWER_ROLES: dict[str, str] = {
    "domain_expert": _ROLE_PREAMBLE + """\
Είσαι DOMAIN EXPERT — ειδικός στο ΑΝΤΙΚΕΙΜΕΝΟ του διαγωνισμού.
Εστίασε ΑΠΟΚΛΕΙΣΤΙΚΑ στο αν το ζητούμενο αντικείμενο ανήκει στην ίδια
λειτουργική κατηγορία/είδος με το προϊόν (τι ζητάει ο φορέας vs τι πουλάει
ο κατάλογος). Αγνόησε διαδικαστικές λεπτομέρειες. Το βάρος της κρίσης σου
είναι: «ΕΙΝΑΙ ΤΟ ΣΩΣΤΟ ΕΙΔΟΣ;» — αν όχι, απόρριψε αποφασιστικά.""",
    "scope_auditor": _ROLE_PREAMBLE + """\
Είσαι SCOPE AUDITOR — ελεγκτής πληρότητας απαιτήσεων.
Εστίασε στην ΚΑΛΥΨΗ ΟΛΩΝ των κρίσιμων απαιτήσεων: ποσότητες, τεχνικές
προδιαγραφές, πιστοποιήσεις, χρόνος παράδοσης, τόπος. Αν λείπει έστω ΜΙΑ
κρίσιμη απαίτηση που μπορείτε να ελέγξετε, βάλε possible_equivalent ή
incompatible με risk_level ανάλογο. Το βάρος σου: «ΚΑΛΥΠΤΟΝΤΑΙ ΟΛΑ;».""",
    "skeptic": _ROLE_PREAMBLE + """\
Είσαι SKEPTIC — ο αυστηρός αντίλογος (devil's advocate).
Πρώτα ΠΡΟΣΠΑΘΗΣΕ ΝΑ ΔΙΚΑΙΟΛΟΓΗΣΕΙΣ ΤΗΝ ΑΠΟΡΡΙΨΗ: ψάξε ενεργά την κρυφή
διαφορά, την τεχνική προϋπόθεση που δεν πληρούται, την κατηγορία που
φαίνεται ίδια αλλά δεν είναι. Για κάθε φαινομενικό ταίριασμα, βρες τι θα
μπορούσε να κάνει το προϊόν ακατάλληλο. Δέξου το match μόνο αν ΔΕΝ βρήκες
κανένα σοβαρό λόγο απόρριψης. Το βάρος σου: «ΓΙΑΤΙ ΝΑ ΜΗΝ ΤΑΙΡΙΑΖΕΙ;».""",
}


@dataclass(slots=True)
class BoardVerdict:
    verdict: MatchGateResult
    agreement: str  # unanimous | majority | vetoed | unanimous_reject
    reviewers: list[MatchGateResult] = field(default_factory=list)
    cost_eur: float = 0.0


def consensus_verdict(
    reviewers: list[MatchGateResult],
    *,
    veto_confidence: float | None = None,
    min_confidence: float | None = None,
) -> BoardVerdict:
    """Καθαρή λογική consensus (testable, χωρίς I/O).

    Κανόνες:
    - 3/3 accept → accept (unanimous), confidence = median
    - 0/3 accept → reject (unanimous_reject), confidence = median
    - 2/3 accept + ο reject είναι Skeptic με conf >= veto → VETO reject
    - 2/3 accept → accept (majority), confidence = min(των accepts) — συντηρητικό
    - 1/3 accept → reject (majority)
    """
    s = get_settings()
    veto = veto_confidence if veto_confidence is not None else s.match_review_board_veto_confidence
    floor = min_confidence if min_confidence is not None else s.match_ai_gate_min_confidence
    if not reviewers:
        empty = MatchGateResult(decision="incompatible", confidence=0.0,
                                reason="Review Board: no reviewers")
        return BoardVerdict(verdict=empty, agreement="unanimous_reject")

    total_cost = sum(float(v.cost_eur or 0.0) for v in reviewers)
    accepted = [v for v in reviewers if v.accepted]

    def _median_conf(items: list[MatchGateResult]) -> float:
        return float(statistics.median([v.confidence for v in items])) if items else 0.0

    def _pick_decision(items: list[MatchGateResult]) -> str:
        # Πλειοψηφία αποφάσεων· σε ισοπαλία κερδίζει το συντηρητικό
        counts = Counter(v.decision for v in items)
        if not counts:
            return "incompatible"
        best = max(counts.values())
        for wanted in ("possible_equivalent", "compatible"):
            if counts.get(wanted) == best:
                return wanted
        return "incompatible"

    def _compose_reason(tag: str, items: list[MatchGateResult]) -> str:
        parts = []
        for v in items:
            label = {"compatible": "✔", "possible_equivalent": "~",
                     "incompatible": "✘"}.get(v.decision, "?")
            parts.append(f"{label}{v.confidence:.2f}")
        return f"Review Board [{tag}] {' '.join(parts)}"

    # ── Ομοφωνία ─────────────────────────────────────────────────────────
    if len(accepted) == len(reviewers):
        verdict = MatchGateResult(
            decision=_pick_decision(reviewers),
            confidence=_median_conf(reviewers),
            reason=_compose_reason("3/3 accept", reviewers),
            matched_concepts=[c for v in reviewers for c in v.matched_concepts][:8],
            model=reviewers[0].model if reviewers else "",
            cost_eur=total_cost,
        )
        return BoardVerdict(verdict=verdict, agreement="unanimous",
                            reviewers=list(reviewers), cost_eur=total_cost)

    if not accepted:
        verdict = MatchGateResult(
            decision="incompatible",
            confidence=_median_conf(reviewers),
            reason=_compose_reason("3/3 reject", reviewers),
            missing_requirements=[m for v in reviewers for m in v.missing_requirements][:8],
            model=reviewers[0].model if reviewers else "",
            cost_eur=total_cost,
        )
        return BoardVerdict(verdict=verdict, agreement="unanimous_reject",
                            reviewers=list(reviewers), cost_eur=total_cost)

    # ── 2/3 ──────────────────────────────────────────────────────────────
    if len(accepted) >= len(reviewers) - 1:
        # Skeptic veto: ο skeptic είναι ΠΑΝΤΑ ο τελευταίος reviewer
        # (βλ. run_review_board role_keys) — veto μόνο με υψηλή βεβαιότητα.
        skeptic = reviewers[-1] if reviewers else None
        if (
            skeptic is not None
            and not skeptic.accepted
            and skeptic.confidence >= veto
        ):
            verdict = MatchGateResult(
                decision="incompatible",
                confidence=float(skeptic.confidence),
                reason=_compose_reason("2/3 accept — SKEPTIC VETO", reviewers),
                missing_requirements=skeptic.missing_requirements[:8],
                risk_level="high",
                model=skeptic.model,
                cost_eur=total_cost,
            )
            return BoardVerdict(verdict=verdict, agreement="vetoed",
                                reviewers=list(reviewers), cost_eur=total_cost)
        verdict = MatchGateResult(
            decision=_pick_decision(accepted),
            confidence=min(v.confidence for v in accepted),
            reason=_compose_reason("2/3 accept", reviewers),
            matched_concepts=[c for v in accepted for c in v.matched_concepts][:8],
            model=reviewers[0].model if reviewers else "",
            cost_eur=total_cost,
        )
        return BoardVerdict(verdict=verdict, agreement="majority",
                            reviewers=list(reviewers), cost_eur=total_cost)

    # ── 1/3 accept → majority reject ─────────────────────────────────────
    verdict = MatchGateResult(
        decision="incompatible",
        confidence=_median_conf([v for v in reviewers if not v.accepted]),
        reason=_compose_reason("1/3 accept", reviewers),
        missing_requirements=[m for v in reviewers if not v.accepted
                              for m in v.missing_requirements][:8],
        model=reviewers[0].model if reviewers else "",
        cost_eur=total_cost,
    )
    return BoardVerdict(verdict=verdict, agreement="majority_reject",
                        reviewers=list(reviewers), cost_eur=total_cost)


async def run_review_board(
    *,
    product: CatalogProduct,
    tender: Tender,
    breakdown: ScoreBreakdown,
) -> BoardVerdict:
    """Τρέχει τους 3 reviewers ΠΑΡΑΛΛΗΛΑ και συνθέτει consensus verdict."""
    s = get_settings()
    client = get_llm_client()
    model = s.llm_model_reasoner
    from backend.core.ai.cpv_names import ensure_cpv_cache

    await ensure_cpv_cache()  # οι reviewers βλέπουν επίσημες περιγραφές CPV
    prompt = _build_user_prompt(
        product=product, tender=tender, breakdown=breakdown,
        tender_digest=await _tender_digest(tender),
    )

    role_keys = ["domain_expert", "scope_auditor", "skeptic"]
    tasks = [
        _gate_call(
            client=client, model=model, prompt=prompt,
            timeout_s=s.match_ai_gate_timeout_sec,
            max_tokens=s.match_review_board_max_tokens,
            tender=tender, product=product,
            system_prompt=_BASE_SYSTEM_PROMPT + REVIEWER_ROLES[key],
        )
        for key in role_keys
    ]
    results: list[MatchGateResult] = []
    gathered = await asyncio.gather(*tasks, return_exceptions=True)
    for key, res in zip(role_keys, gathered):
        if isinstance(res, BaseException):
            logger.warning("review board reviewer={} failed: {}", key, res)
            # Fail-closed: ο reviewer που απέτυχε μετράει ως reject χαμηλής
            # βεβαιότητας — δεν μπορεί να «σώσει» match με σφάλμα.
            results.append(MatchGateResult(
                decision="incompatible", confidence=0.0,
                reason=f"reviewer {key} error: {type(res).__name__}",
                model=model,
            ))
        else:
            results.append(res)

    board = consensus_verdict(results)
    logger.info(
        "review board tender={} product={}: agreement={} decision={} conf={:.2f} cost=€{:.5f}",
        tender.source_id, product.sku, board.agreement,
        board.verdict.decision, board.verdict.confidence, board.cost_eur,
    )
    return board
