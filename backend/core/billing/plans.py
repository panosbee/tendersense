"""Subscription plans — η ΜΟΝΗ πηγή αλήθειας για tiers, features και όρια.

- Τιμές: €/μήνα. Οι διάρκειες/εκπτώσεις ζουν στο `backend/models/packages.py`.
- Η έκδοση κλειδιών είναι ΧΕΙΡΟΚΙΝΗΤΗ από το admin (τιμολόγιο κατόπιν
  αιτήματος) — εδώ ορίζεται ΜΟΝΟ τι ξεκλειδώνει κάθε πλάνο.
- Όλα τα gating περνούν από εδώ: `has_feature`, `limit_for`,
  `bi_report_allowed`. Admins βλέπουν τα πάντα (bypass).

Αλλαγή τιμής/features = ένα edit εδώ, χωρίς migrations.
"""
from __future__ import annotations

from typing import Any, Literal

PlanKey = Literal["starter", "pro", "business", "enterprise"]

PLAN_ORDER: tuple[str, ...] = ("starter", "pro", "business", "enterprise")

# Feature keys — χρησιμοποιούνται σε require_feature() και UI gating.
FEATURE_KEYS: tuple[str, ...] = (
    "compliance",
    "telegram",
    "agent_events",
    "exports",
    "market_intelligence",
    "project_graph",
    "scout",
    "company_bi",
    "intel_findings",
    "intelligence",
    "cpv_reports",
    "api_access",
    "custom_onboarding",
    "webhooks",
    "capital_allocation",
    "fundsense_bridge",
    "obsidian_vault",
    "cross_domain",
)

# Τα 11 BI reports — min plan ανά report (keys = insights tabs).
BI_REPORTS: dict[str, dict[str, str]] = {
    "radar": {"label": "Ραντάρ λήξης", "min_plan": "starter"},
    "recurring": {"label": "Περιοδικές προμήθειες", "min_plan": "starter"},
    "payments": {"label": "Πληρωμές φορέων", "min_plan": "starter"},
    "discounts": {"label": "Εκπτώσεις", "min_plan": "pro"},
    "incumbency": {"label": "Ισχύς κατόχου", "min_plan": "pro"},
    "whitespots": {"label": "Λευκά σημεία", "min_plan": "pro"},
    "network": {"label": "Κοινοπραξίες", "min_plan": "business"},
    "restrictiveness": {"label": "Προδιαγραφές", "min_plan": "business"},
    "prices": {"label": "Τιμές ανά μονάδα", "min_plan": "business"},
    "share": {"label": "Μερίδια αγοράς", "min_plan": "business"},
    "competitor": {"label": "Ανταγωνιστές", "min_plan": "business"},
}

_PRO_FEATURES = {"compliance", "telegram", "agent_events", "exports"}
_BIZ_FEATURES = _PRO_FEATURES | {
    "market_intelligence", "project_graph", "scout", "company_bi", "api_access",
    "fundsense_bridge",
}
_ENT_FEATURES = _BIZ_FEATURES | {
    "custom_onboarding", "webhooks", "capital_allocation",
    "intel_findings", "intelligence", "cpv_reports",
    # 📓 Ο «Δεύτερος Εγκέφαλος» (Obsidian Vault) — Enterprise/Enterprise+/FundSense!
    "obsidian_vault",
    "cross_domain",
}

PLANS: dict[str, dict[str, Any]] = {
    "starter": {
        "label": "Starter",
        "price_eur_month": 150,
        "tagline": "Για μικρές εμπορικές ομάδες που ξεκινούν στο δημόσιο.",
        "features": set(),
        "limits": {
            "bid_rooms_active": 5,
            "ai_actions_month": 100,
            "api_calls_month": 0,
            "graph_nodes": 0,
        },
    },
    "pro": {
        "label": "Pro",
        "price_eur_month": 300,
        "tagline": "Για ενεργές ομάδες πωλήσεων με καθημερινή ροή διαγωνισμών.",
        "features": set(_PRO_FEATURES),
        "limits": {
            "bid_rooms_active": 25,
            "ai_actions_month": 400,
            "api_calls_month": 0,
            "graph_nodes": 100,
        },
    },
    "business": {
        "label": "Business",
        "price_eur_month": 900,
        "tagline": "Για οργανισμούς με ανάγκες BI, semantic αγοράς και integrations.",
        "features": set(_BIZ_FEATURES),
        "limits": {
            "bid_rooms_active": None,
            "ai_actions_month": 2000,
            "api_calls_month": 20000,
            "graph_nodes": None,
        },
    },
    "enterprise": {
        "label": "Enterprise",
        # ΚΑΤΟΠΙΝ ΣΥΝΕΝΝΟΗΣΗΣ — ΠΟΤΕ αριθμός! (ήταν τεχνικό default 2000
        # και διέρρευσε στο my_plan/Κάλχα — «κατόπιν συνεννόησης» παντού!)
        "price_eur_month": None,
        "tagline": "Χωρίς όρια, custom onboarding, webhooks και SLA.",
        "features": set(_ENT_FEATURES),
        "limits": {
            "bid_rooms_active": None,
            "ai_actions_month": None,
            "api_calls_month": 100000,
            "graph_nodes": None,
        },
    },
}

DEFAULT_PLAN = "starter"


def plan_rank(plan_key: str | None) -> int:
    key = plan_key if plan_key in PLANS else DEFAULT_PLAN
    return PLAN_ORDER.index(key)


def get_plan(plan_key: str | None) -> dict[str, Any]:
    key = plan_key if plan_key in PLANS else DEFAULT_PLAN
    return PLANS[key]


def effective_plan(user: Any) -> str:
    key = getattr(user, "plan", None)
    return key if key in PLANS else DEFAULT_PLAN


def _bypass(user: Any) -> bool:
    """Admins + λογαριασμοί φορέα δεν υπόκεινται σε supplier tiers."""
    if getattr(user, "is_admin", False):
        return True
    return (getattr(user, "role", None) or "supplier") == "public_authority"


def has_feature(user: Any, feature: str) -> bool:
    if _bypass(user):
        return True
    return feature in get_plan(effective_plan(user))["features"]


def limit_for(user: Any, limit_key: str) -> int | None:
    if _bypass(user):
        return None
    return get_plan(effective_plan(user))["limits"].get(limit_key)


def bi_report_allowed(user: Any, report_key: str) -> bool:
    if _bypass(user):
        return True
    report = BI_REPORTS.get(report_key)
    if not report:
        return False
    return plan_rank(effective_plan(user)) >= plan_rank(report["min_plan"])


def quote_eur(plan_key: str | None, months: int, discount_percent: int = 0) -> float:
    """Αυτόματη τιμή πακέτου = τιμή πλάνου × μήνες − έκπτωση.

    Enterprise (price=None) = ΚΑΤΟΠΙΝ ΣΥΝΕΝΝΟΗΣΗΣ → ValueError (καμία
    αυτόματη τιμή — δεν αγοράζεται self-service!).
    """
    price_month = get_plan(plan_key)["price_eur_month"]
    if price_month is None:
        raise ValueError(
            "Enterprise: κατόπιν συνεννόησης — δεν υπάρχει αυτόματη τιμή.")
    price = float(price_month) * max(0, months)
    return round(price * (1 - max(0, discount_percent) / 100), 2)


def public_catalog() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for key in PLAN_ORDER:
        plan = PLANS[key]
        out.append({
            "key": key,
            "label": plan["label"],
            "price_eur_month": plan["price_eur_month"],
            "tagline": plan["tagline"],
            "features": sorted(plan["features"]),
            "limits": plan["limits"],
        })
    return out


def features_for(user: Any) -> list[str]:
    if _bypass(user):
        return sorted(FEATURE_KEYS)
    return sorted(get_plan(effective_plan(user))["features"])


def limits_for(user: Any) -> dict[str, int | None]:
    if _bypass(user):
        return {k: None for k in PLANS[DEFAULT_PLAN]["limits"]}
    return dict(get_plan(effective_plan(user))["limits"])
