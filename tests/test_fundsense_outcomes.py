"""Tests για FundSense outcome tracking (pure helpers)."""
from __future__ import annotations

from backend.core.fundsense.outcomes import (
    OutcomeIn,
    evaluate_forecast,
    hash_question,
    state_from_actions,
    validate_payload,
)


def test_state_priority() -> None:
    assert state_from_actions(["saved", "applied"]) == "applied"
    assert state_from_actions(["lost", "applied"]) == "lost"
    assert state_from_actions(["won", "lost"]) == "won"
    assert state_from_actions(["saved"]) == "saved"
    assert state_from_actions([]) is None
    assert state_from_actions(["thumbs_up"]) is None


def test_hash_question_normalizes_accents_and_case() -> None:
    assert hash_question("  Τι ΠΑΊΖΕΙ; ") == hash_question("τι παιζει;")
    assert hash_question("a") != hash_question("b")
    assert len(hash_question("x")) == 24


def test_validate_payload_rules() -> None:
    assert validate_payload(OutcomeIn(action="applied")) is not None
    assert validate_payload(
        OutcomeIn(action="applied", source_id="X")) is None
    assert validate_payload(OutcomeIn(action="thumbs_up")) is not None
    assert validate_payload(
        OutcomeIn(action="thumbs_up", question="q?")) is None
    assert validate_payload(
        OutcomeIn(action="thumbs_down", question=" ")) is not None


def test_evaluate_forecast_verdicts() -> None:
    forecast = {"p25": 100.0, "p75": 200.0}
    assert evaluate_forecast(forecast, 150) == "in_range"
    assert evaluate_forecast(forecast, 100) == "in_range"
    assert evaluate_forecast(forecast, 200) == "in_range"
    assert evaluate_forecast(forecast, 50) == "below"
    assert evaluate_forecast(forecast, 250) == "above"
    assert evaluate_forecast({}, 100) == "unknown"


def test_outcome_amount_validation() -> None:
    payload = OutcomeIn(action="won", source_id="X", amount_eur=1000.0)
    assert payload.amount_eur == 1000.0
    assert validate_payload(payload) is None
