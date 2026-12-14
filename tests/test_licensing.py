"""Tests: On-prem licensing (issue/verify/heartbeat — pure)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.investsense.licensing import (heartbeat_doc, issue_license,
                                                verify_license)

SECRET = "test-secret-123"


def test_issue_and_verify_roundtrip() -> None:
    tok = issue_license(org="Space Hellas", edition="tender",
                        features=["scout", "api_access"], days=30, seats=25,
                        secret=SECRET)
    out = verify_license(tok, secret=SECRET)
    assert out is not None
    assert out["org"] == "Space Hellas"
    assert out["seats"] == 25
    assert out["in_grace"] is False


def test_tampered_token_rejected() -> None:
    tok = issue_license(org="X", secret=SECRET)
    body, sig = tok.split(".", 1)
    assert verify_license(body + ".deadbeef", secret=SECRET) is None
    assert verify_license(tok, secret="other-secret") is None


def test_expired_but_grace() -> None:
    tok = issue_license(org="X", days=1, grace_days=10, secret=SECRET)
    later = datetime.now(timezone.utc) + timedelta(days=5)
    out = verify_license(tok, secret=SECRET, now=later)
    assert out is not None and out["in_grace"] is True
    after_grace = datetime.now(timezone.utc) + timedelta(days=40)
    assert verify_license(tok, secret=SECRET, now=after_grace) is None


def test_heartbeat_doc_filters_counters() -> None:
    lic = verify_license(issue_license(org="X", secret=SECRET), secret=SECRET)
    doc = heartbeat_doc(lic, version="1.0", counters={
        "tenders": 100, "ai_actions_month": 5, "mandates": 3,
        "SECRET_PAYLOAD": "must-not-pass", "clients": "not-a-number"})
    assert doc["counters"]["tenders"] == 100
    assert doc["counters"]["mandates"] == 3
    assert "SECRET_PAYLOAD" not in doc["counters"]
    assert "clients" not in doc["counters"]  # string → εκτός
