"""Tests: Change password payload validation (pure!)."""
from __future__ import annotations

from backend.api.auth import ChangePasswordPayload


def test_payload_requires_min_length() -> None:
    import pytest
    from pydantic import ValidationError

    ChangePasswordPayload(old_password="x", new_password="12345678")
    with pytest.raises(ValidationError):
        ChangePasswordPayload(old_password="x", new_password="1234567")  # 7!


def test_payload_requires_old() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ChangePasswordPayload(old_password="", new_password="12345678")
