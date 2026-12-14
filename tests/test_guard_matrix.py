"""Guard matrix regressions for Invest/Risk-facing routers."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_every_investsense_route_has_guard() -> None:
    source = _text("backend/api/investsense.py")
    assert source.count("@router.") == source.count(
        "Depends(require_investsense)")


def test_org_resolvers_use_central_tenancy_helper() -> None:
    for rel in (
        "backend/api/findings.py",
        "backend/api/link_hypotheses.py",
        "backend/api/intel_watch.py",
        "backend/api/portfolio_sentinel.py",
        "backend/api/drawer.py",
        "backend/api/morning.py",
        "backend/api/intel.py",
    ):
        source = _text(rel)
        assert "resolve_org_for_user" in source, rel


def test_intel_include_guard_is_present() -> None:
    main = _text("backend/main.py")
    assert 'app.include_router(findings_api.router' in main
    assert 'app.include_router(link_hypotheses_api.router' in main
    assert 'require_section("Intelligence")' in main
