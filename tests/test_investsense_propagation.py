"""Tests: Propagation (pure — pipelines + labels!)."""
from __future__ import annotations

from backend.core.investsense.propagation import (MIN_AUTHORITIES,
                                                  _authority_pipeline,
                                                  _contractor_pipeline)


def test_contractor_pipeline_shape() -> None:
    p = _contractor_pipeline(10)
    assert isinstance(p, list) and len(p) == 6
    # Το match του μονόδρομου!
    assert any("$match" in s and "authorities" in str(s) for s in p)
    assert MIN_AUTHORITIES == 3  # «μονόδρομος» = 3+ φορείς!


def test_authority_pipeline_share() -> None:
    p = _authority_pipeline(2, 10)
    assert any("top_share" in str(s) for s in p)
    assert any("0.6" in str(s) for s in p)  # εξάρτηση ≥60%!


def test_pipelines_are_json_safe() -> None:
    import json

    json.dumps(_contractor_pipeline(5))
    json.dumps(_authority_pipeline(2, 5))
