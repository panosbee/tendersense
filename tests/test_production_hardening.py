"""Regression guards for the 22/10 production hardening fixes."""
from __future__ import annotations

from backend.config import Settings
from backend.core.web.local_fetch import _host_is_public


def test_intel_has_greek_business_feeds() -> None:
    d = Settings.model_fields["darkweb_gr_media_feeds"].default
    for host in ("euro2day.gr", "insider.gr", "newmoney.gr",
                 "naftemporiki.gr", "banks.com.gr", "politic.gr"):
        assert host in d, host
    assert "news.google.com" in d


def test_ssrf_blocks_private_and_allows_public_literal() -> None:
    assert _host_is_public("http://127.0.0.1/") is False
    assert _host_is_public("http://10.0.0.1/") is False
    assert _host_is_public("http://169.254.169.254/") is False
    assert _host_is_public("https://1.1.1.1/") is True
