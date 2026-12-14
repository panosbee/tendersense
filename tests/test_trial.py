"""Tests για free trial (pure): 14 ημέρες Pro, μία φορά ανά λογαριασμό/ΑΦΜ."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.billing.trial import TRIAL_DAYS, TRIAL_PLAN, trial_rejection

NOW = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)


def _call(**kw):
    base = dict(
        is_admin=False, license_status="pending", license_expires_at=None,
        trial_started_at=None, vat_clash=False, now=NOW,
    )
    base.update(kw)
    return trial_rejection(**base)


def test_constants() -> None:
    assert TRIAL_DAYS == 14
    assert TRIAL_PLAN == "pro"


def test_admin_rejected() -> None:
    assert _call(is_admin=True) is not None


def test_active_subscription_rejected() -> None:
    msg = _call(license_status="active",
                license_expires_at=NOW + timedelta(days=5))
    assert msg == "Έχεις ήδη ενεργή συνδρομή."


def test_expired_subscription_allows() -> None:
    assert _call(license_status="expired",
                 license_expires_at=NOW - timedelta(days=1)) is None


def test_trial_already_used_rejected() -> None:
    msg = _call(trial_started_at=NOW - timedelta(days=30))
    assert msg is not None and "λογαριασμό" in msg


def test_vat_clash_rejected() -> None:
    msg = _call(vat_clash=True)
    assert msg is not None and "ΑΦΜ" in msg


def test_happy_path_allows() -> None:
    assert _call() is None


def test_naive_expiry_treated_as_utc() -> None:
    naive_future = (NOW + timedelta(days=3)).replace(tzinfo=None)
    assert _call(license_status="active",
                 license_expires_at=naive_future) is not None
