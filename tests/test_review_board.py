"""Tests για το Agent Review Board consensus (καθαρή λογική, χωρίς I/O)."""
from __future__ import annotations

from backend.core.ai.match_gate import MatchGateResult
from backend.core.ai.review_board import consensus_verdict


def _r(decision: str, conf: float, *, task: str = "") -> MatchGateResult:
    return MatchGateResult(decision=decision, confidence=conf, reason=task)


def _board(*verdicts: MatchGateResult):
    return consensus_verdict(
        list(verdicts), veto_confidence=0.85, min_confidence=0.72)


def test_unanimous_accept() -> None:
    board = _board(
        _r("compatible", 0.95),
        _r("possible_equivalent", 0.80),
        _r("compatible", 0.90),
    )
    assert board.agreement == "unanimous"
    assert board.verdict.accepted
    assert board.verdict.decision == "compatible"
    assert 0.80 <= board.verdict.confidence <= 0.95


def test_unanimous_reject() -> None:
    board = _board(
        _r("incompatible", 0.90),
        _r("incompatible", 0.80),
        _r("incompatible", 0.70),
    )
    assert board.agreement == "unanimous_reject"
    assert not board.verdict.accepted
    assert board.verdict.decision == "incompatible"


def test_majority_accept_without_veto() -> None:
    """2/3 accept, ο skeptic λέει incompatible αλλά με ΧΑΜΗΛΗ βεβαιότητα."""
    board = _board(
        _r("compatible", 0.90),
        _r("compatible", 0.85),
        _r("incompatible", 0.60),  # skeptic, κάτω από veto
    )
    assert board.agreement == "majority"
    assert board.verdict.accepted
    # Συντηρητικό: confidence = min των accepts
    assert board.verdict.confidence == 0.85


def test_skeptic_veto() -> None:
    """2/3 accept αλλά ο skeptic απορρίπτει με ΥΨΗΛΗ βεβαιότητα → veto."""
    board = _board(
        _r("compatible", 0.95),
        _r("possible_equivalent", 0.80),
        _r("incompatible", 0.90),  # skeptic veto
    )
    assert board.agreement == "vetoed"
    assert not board.verdict.accepted
    assert board.verdict.decision == "incompatible"
    assert "VETO" in board.verdict.reason


def test_one_of_three_accept_majority_reject() -> None:
    board = _board(
        _r("compatible", 0.95),
        _r("incompatible", 0.85),
        _r("incompatible", 0.70),
    )
    assert not board.verdict.accepted
    assert board.verdict.decision == "incompatible"


def test_low_confidence_accept_not_counted() -> None:
    """Accept κάτω από το min_confidence (0.72) ΔΕΝ μετράει ως accept."""
    board = _board(
        _r("compatible", 0.60),  # κάτω από το floor
        _r("incompatible", 0.80),
        _r("incompatible", 0.75),
    )
    assert board.agreement == "unanimous_reject"


def test_empty_reviewers_fail_closed() -> None:
    board = consensus_verdict([], veto_confidence=0.85, min_confidence=0.72)
    assert not board.verdict.accepted


def test_tie_decision_prefers_conservative() -> None:
    """Ισοπαλία compatible/possible_equivalent → συντηρητικό (possible)."""
    board = _board(
        _r("compatible", 0.80),
        _r("possible_equivalent", 0.80),
        _r("compatible", 0.80),
    )
    # 2 compatible vs 1 possible → compatible (πλειοψηφία, όχι tie)
    assert board.verdict.decision == "compatible"

    board2 = _board(
        _r("compatible", 0.80),
        _r("possible_equivalent", 0.80),
        _r("possible_equivalent", 0.80),
    )
    assert board2.verdict.decision == "possible_equivalent"


def test_cost_accumulates() -> None:
    a = _r("compatible", 0.9)
    a.cost_eur = 0.01
    b = _r("compatible", 0.9)
    b.cost_eur = 0.02
    c = _r("compatible", 0.9)
    c.cost_eur = 0.03
    board = _board(a, b, c)
    assert abs(board.cost_eur - 0.06) < 1e-9
    assert abs(board.verdict.cost_eur - 0.06) < 1e-9
