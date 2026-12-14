from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _source(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _function_block(source: str, name: str) -> str:
    start = source.index(f"async def {name}(")
    end = source.find("@router", start + 1)
    return source[start:end if end >= 0 else None]


def test_every_brief_endpoint_requires_intelligence() -> None:
    source = _source("backend/api/intel.py")
    for name in (
        "intel_brief",
        "intel_brief_feedback",
        "intel_brief_outcome",
        "intel_brief_reconcile",
        "intel_brief_metrics",
    ):
        assert 'require_feature("intelligence")' in _function_block(source, name), name


def test_intel_uses_central_tenant_resolver() -> None:
    source = _source("backend/api/intel.py")
    assert "resolve_org_for_user" in source
    assert "org_id=org_id" in source
    assert "card_id" in source


def test_cross_domain_contract_is_research_labeled() -> None:
    source = _source("backend/core/investsense/cross_domain_brief.py")
    assert '"label": "Research / Evidence"' in source
    assert '"disclaimer":' in source
    assert "deterministic" in source.lower()
    assert "not proof of causation" in source


def test_fresh_ratio_is_bounded() -> None:
    source = _source("backend/core/crawler/pending_queue.py")
    assert "crawler_fresh_ratio" in source
    assert "min(0.9" in source
    assert "max(0.1" in source
