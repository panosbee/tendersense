"""Unit tests for packages pricing (plan × duration) and license key gen."""
from __future__ import annotations

from backend.models.license import generate_key
from backend.models.packages import (
    PACKAGES,
    get_package,
    list_packages,
    quote_price,
)


class TestPackages:
    def test_known_packages(self):
        pkgs = list_packages()
        codes = {p.code for p in pkgs}
        assert {"PKG_1M", "PKG_6M", "PKG_12M"} <= codes

    def test_quote_starter(self):
        assert quote_price("starter", "PKG_1M") == 150.0
        assert quote_price("starter", "PKG_2M") == 300.0

    def test_quote_pro(self):
        assert quote_price("pro", "PKG_2M") == 600.0

    def test_quote_business_and_enterprise_negotiated(self):
        assert quote_price("business", "PKG_1M") == 900.0
        assert quote_price("enterprise", "PKG_1M") is None
        assert quote_price("enterprise", "PKG_12M") is None

    def test_six_month_discount(self):
        assert quote_price("starter", "PKG_6M") == 810.0
        assert quote_price("pro", "PKG_6M") == 1620.0
        assert get_package("PKG_6M").discount_percent == 10

    def test_twelve_month_discount(self):
        assert quote_price("starter", "PKG_12M") == 1530.0
        assert quote_price("pro", "PKG_12M") == 3060.0
        assert get_package("PKG_12M").discount_percent == 15

    def test_duration_days(self):
        assert get_package("PKG_12M").duration_days == 12 * 30

    def test_unknown_package_returns_none(self):
        assert get_package("PKG_999M") is None
        assert quote_price("starter", "PKG_999M") is None
        assert quote_price("gold", "PKG_1M") is None

    def test_packages_have_no_base_price(self):
        assert not hasattr(PACKAGES["PKG_1M"], "price_eur")


class TestLicenseKey:
    def test_format(self):
        key = generate_key()
        parts = key.split("-")
        assert len(parts) == 5
        assert parts[0] == "TS"
        for part in parts[1:]:
            assert len(part) == 4

    def test_no_ambiguous_chars(self):
        for _ in range(50):
            key = generate_key()
            assert not any(ch in key for ch in "IO10")
            assert key.replace("-", "").replace("TS", "").isalnum()

    def test_uniqueness(self):
        keys = {generate_key() for _ in range(200)}
        assert len(keys) == 200
