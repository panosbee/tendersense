"""B2B subscription durations — η διάρκεια & η έκπτωση· η τιμή βγαίνει από το πλάνο.

Τιμή = `PLANS[plan].price_eur_month × months × (1 − discount/100)`.
Single source of truth για τιμές πλάνων: `backend.core.billing.plans.PLANS`.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

PackageCode = Literal["PKG_1M", "PKG_2M", "PKG_4M", "PKG_6M", "PKG_12M"]

# Self-serve αγορά: μόνο Starter & Pro· Business/Enterprise → επικοινωνία.
SELF_SERVE_PLANS: tuple[str, ...] = ("starter", "pro")


class Package(BaseModel):
    code: PackageCode
    label: str
    months: int
    duration_days: int
    discount_percent: int = 0


def _make(code: PackageCode, months: int, label: str, discount: int = 0) -> Package:
    return Package(
        code=code,
        label=label,
        months=months,
        duration_days=months * 30,
        discount_percent=discount,
    )


PACKAGES: dict[PackageCode, Package] = {
    "PKG_1M": _make("PKG_1M", 1, "1 μήνας"),
    "PKG_2M": _make("PKG_2M", 2, "2 μήνες"),
    "PKG_4M": _make("PKG_4M", 4, "4 μήνες"),
    "PKG_6M": _make("PKG_6M", 6, "6 μήνες", discount=10),
    "PKG_12M": _make("PKG_12M", 12, "1 χρόνος", discount=15),
}


def get_package(code: str) -> Package | None:
    return PACKAGES.get(code)  # type: ignore[arg-type]


def list_packages() -> list[Package]:
    return list(PACKAGES.values())


def quote_price(plan_key: str, package_code: str) -> float | None:
    """Τελική τιμή (χωρίς ΦΠΑ) για πλάνο × διάρκεια· None αν κάτι είναι άκυρο."""
    from backend.core.billing.plans import PLANS

    pkg = get_package(package_code)
    plan = PLANS.get(plan_key)
    if not pkg or not plan:
        return None
    if plan.get("price_eur_month") is None:
        # Enterprise = κατόπιν συνεννόησης — καμία αυτόματη τιμή!
        return None
    base = float(plan["price_eur_month"]) * pkg.months
    return round(base * (1 - pkg.discount_percent / 100), 2)
