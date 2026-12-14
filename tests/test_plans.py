"""Unit tests για subscription plans catalog + entitlements."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.core.billing.plans import (
    FEATURE_KEYS,
    PLAN_ORDER,
    PLANS,
    bi_report_allowed,
    effective_plan,
    features_for,
    get_plan,
    has_feature,
    limit_for,
    limits_for,
    plan_rank,
    public_catalog,
    quote_eur,
)


def _user(plan: str | None = None, is_admin: bool = False) -> SimpleNamespace:
    return SimpleNamespace(plan=plan, is_admin=is_admin)


def test_catalog_four_tiers_ascending_prices() -> None:
    prices = [PLANS[k]["price_eur_month"] for k in PLAN_ORDER]
    assert prices[:3] == [150, 300, 900]
    assert prices[3] is None
    assert len(public_catalog()) == 4


def test_features_monotonic_and_complete() -> None:
    prev: set[str] = set()
    for key in PLAN_ORDER:
        cur = PLANS[key]["features"]
        assert prev <= cur, key
        prev = cur
    assert set(FEATURE_KEYS) == PLANS["enterprise"]["features"]


def test_effective_plan_fallbacks() -> None:
    assert effective_plan(_user(None)) == "starter"
    assert effective_plan(_user("weird")) == "starter"
    assert get_plan("weird")["label"] == "Starter"
    assert plan_rank(None) == 0
    assert plan_rank("enterprise") == 3


def test_has_feature_by_tier() -> None:
    assert not has_feature(_user("starter"), "compliance")
    assert has_feature(_user("pro"), "compliance")
    assert not has_feature(_user("pro"), "market_intelligence")
    assert has_feature(_user("business"), "market_intelligence")
    assert has_feature(_user("business"), "company_bi")
    assert not has_feature(_user("pro"), "company_bi")
    assert has_feature(_user("business"), "api_access")
    assert has_feature(_user("business"), "fundsense_bridge")
    assert has_feature(_user("enterprise"), "fundsense_bridge")
    assert not has_feature(_user("pro"), "fundsense_bridge")
    assert not has_feature(_user("business"), "capital_allocation")
    assert has_feature(_user("enterprise"), "capital_allocation")
    assert not has_feature(_user("business"), "webhooks")
    assert has_feature(_user("enterprise"), "webhooks")
    assert has_feature(_user("starter", is_admin=True), "webhooks")
    assert not has_feature(_user("business"), "intelligence")
    assert has_feature(_user("enterprise"), "intelligence")
    assert not has_feature(_user("business"), "cross_domain")
    assert has_feature(_user("enterprise"), "cross_domain")


def test_limits_by_tier() -> None:
    assert limit_for(_user("starter"), "ai_actions_month") == 100
    assert limit_for(_user("pro"), "bid_rooms_active") == 25
    assert limit_for(_user("business"), "bid_rooms_active") is None
    assert limit_for(_user("business"), "api_calls_month") == 20000
    assert limit_for(_user("enterprise"), "api_calls_month") == 100000
    assert limit_for(_user("starter", is_admin=True), "api_calls_month") is None
    assert limits_for(_user("starter"))["graph_nodes"] == 0


def test_bi_report_allowed_by_tier() -> None:
    starter = _user("starter")
    pro = _user("pro")
    business = _user("business")
    assert bi_report_allowed(starter, "radar")
    assert bi_report_allowed(starter, "payments")
    assert not bi_report_allowed(starter, "discounts")
    assert bi_report_allowed(pro, "discounts")
    assert not bi_report_allowed(pro, "network")
    assert bi_report_allowed(business, "network")
    assert bi_report_allowed(business, "competitor")
    assert not bi_report_allowed(starter, "unknown")
    assert bi_report_allowed(starter, "unknown") is False
    assert bi_report_allowed(_user("starter", is_admin=True), "competitor")


def test_features_for_and_quote() -> None:
    assert "webhooks" in features_for(_user("enterprise"))
    assert features_for(_user("starter")) == []
    assert quote_eur("starter", 1) == 150.0
    assert quote_eur("pro", 12, discount_percent=15) == round(300 * 12 * 0.85, 2)
    assert quote_eur("weird", 1) == 150.0


def test_enterprise_price_is_negotiated_never_a_number() -> None:
    from backend.core.billing.plans import PLANS

    assert PLANS["business"]["price_eur_month"] == 900
    assert PLANS["enterprise"]["price_eur_month"] is None
    try:
        quote_eur("enterprise", 12)
        raise AssertionError("quote_eur έπρεπε να σηκώσει ValueError")
    except ValueError:
        pass


def test_authority_role_bypasses_tiers() -> None:
    authority = SimpleNamespace(plan="starter", is_admin=False, role="public_authority")
    assert has_feature(authority, "market_intelligence")
    assert bi_report_allowed(authority, "competitor")
    assert limit_for(authority, "ai_actions_month") is None


@pytest.mark.asyncio
async def test_require_feature_dependency() -> None:
    from backend.deps import require_feature

    dep = require_feature("market_intelligence")
    with pytest.raises(HTTPException) as exc:
        await dep(_user("starter"))
    assert exc.value.status_code == 402
    assert exc.value.detail["code"] == "upgrade_required"
    allowed = await dep(_user("business"))
    assert allowed is not None


@pytest.mark.asyncio
async def test_require_bi_report_dependency() -> None:
    from backend.deps import require_bi_report

    dep = require_bi_report("competitor")
    with pytest.raises(HTTPException) as exc:
        await dep(_user("starter"))
    assert exc.value.status_code == 402
    ok = await dep(_user("business"))
    assert ok is not None
