"""Regression guard για τη νέα IA του sidebar (sidebarUX + review)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAV = (ROOT / "frontend" / "static" / "js" / "nav.js").read_text(encoding="utf-8")
MAIN = (ROOT / "backend" / "main.py").read_text(encoding="utf-8")


def test_nav_paths_are_live_routes() -> None:
    for path in ("/today", "/command", "/radar", "/opportunities", "/bid-rooms", "/drafts",
                 "/contract-rooms", "/insights", "/graph", "/app", "/capabilities",
                 "/knowledge", "/settings", "/admin", "/developer", "/contact",
                 "/company-bi"):
        assert path in NAV, path
        assert '"%s"' % path in MAIN, path


def test_pipeline_keeps_cases_radar_matches_opportunities() -> None:
    pipeline = NAV.split("{ label: 'Pipeline', items: [", 1)[1].split("] },", 1)[0]
    for path in ("/cases", "/radar", "/matches", "/opportunities"):
        assert "'%s'" % path in pipeline, path


def test_nav_has_sections_and_no_bi_flat_list() -> None:
    assert "NAV_SECTIONS" in NAV
    assert "ts-bi-children" not in NAV
    assert "ts-fullmenu-btn" in NAV
    assert "feature: 'company_bi'" in NAV
    assert "feature: 'project_graph'" in NAV
    for forbidden in ("📅", "🏠", "📡", "🕸"):
        assert forbidden not in NAV


def test_landing_lists_new_features_in_business_and_enterprise() -> None:
    landing = (ROOT / "frontend" / "landing.html").read_text(encoding="utf-8")
    assert "Company BI" in landing
    assert "AI Σύμβουλος" in landing
    assert "85 εργαλεία" in landing
    assert "Unified Cross-Graph" in landing
    assert "/blog/unified-cross-graph" in landing
    assert "/blog/pwin-den-einai-production" in landing


def test_landing_graph_metrics_exist_in_server_html() -> None:
    landing = (ROOT / "frontend" / "landing.html").read_text(encoding="utf-8")
    assert "1.270.000" in landing
    assert "652.443" in landing
    assert 'data-count="1270000">0' not in landing
    assert 'data-count="652443">0' not in landing


def test_llms_canonical_identity_is_decision_intelligence() -> None:
    llms = (ROOT / "frontend" / "llms.txt").read_text(encoding="utf-8")
    assert "Decision Intelligence Infrastructure" in llms
    assert "InvestSense & RiskSense" in llms
    assert "Greek B2G Operating System" not in llms


def test_user_guide_documents_new_features() -> None:
    guide = (ROOT / "USER_GUIDE.md").read_text(encoding="utf-8")
    assert "Company BI" in guide
    assert "AI Σύμβουλος" in guide
    assert "company_bi_snapshot" in guide


def test_all_nav_pages_use_bumped_version() -> None:
    pages = list((ROOT / "frontend").glob("*.html"))
    refs = [p for p in pages if "nav.js" in p.read_text(encoding="utf-8", errors="ignore")]
    assert refs
    for page in refs:
        text = page.read_text(encoding="utf-8", errors="ignore")
        assert "nav.js?v=20261029-nav1" in text, page.name


def test_hub_tabs_on_four_pages() -> None:
    for name in ("cases.html", "opportunities.html", "matches.html",
                 "tenders.html"):
        text = (ROOT / "frontend" / name).read_text(encoding="utf-8", errors="ignore")
        assert "opps_hub.js" in text, name


def test_home_hub_on_four_pages() -> None:
    for name in ("today.html", "overview.html", "command.html", "cockpit.html"):
        text = (ROOT / "frontend" / name).read_text(encoding="utf-8", errors="ignore")
        assert "home_hub.js" in text, name


def test_margin_sentinel_is_bold_sidebar_entry() -> None:
    assert "/company-bi#margin" in NAV
    assert "Margin Sentinel" in NAV
    assert "ts-hot" in NAV


def test_advisor_sidebar_has_invest_risksense_accordion() -> None:
    assert "acc('InvestSense/RiskSense'" in NAV
    assert "'ts-acc-invest'" in NAV
    assert '.ts-acc-invest > summary' in NAV


def test_advisor_shell_is_app_not_standalone_portal() -> None:
    app = (ROOT / "frontend" / "app.html").read_text(encoding="utf-8")
    portal = (ROOT / "frontend" / "investsense.html").read_text(encoding="utf-8")
    assert "nav.js?v=" in app
    assert "nav.js" not in portal
    assert "acc('TenderSense'" in NAV
    assert "acc('FundSense'" in NAV


def test_today_gets_standard_sidebar() -> None:
    text = (ROOT / "frontend" / "today.html").read_text(encoding="utf-8", errors="ignore")
    assert 'data-ts-app="1"' in text
    assert "nav.js?v=20261029-nav1" in text


def test_intel_room_cross_links_and_back() -> None:
    insights = (ROOT / "frontend" / "insights.html").read_text(
        encoding="utf-8")
    company_bi = (ROOT / "frontend" / "company-bi.html").read_text(
        encoding="utf-8")
    darkroom = (ROOT / "frontend" / "darkroom.html").read_text(
        encoding="utf-8")
    darkroom_js = (ROOT / "frontend" / "static" / "js" / "darkroom.js").read_text(
        encoding="utf-8")
    assert "/darkroom?tab=intel" in insights
    assert "from=insights" in insights
    assert "/darkroom?tab=intel" in company_bi
    assert "from=company-bi" in company_bi
    assert 'id="dr-back"' in darkroom
    assert "setBackTarget" in darkroom_js


def test_ai_intel_is_wired_into_drawer_and_darkroom() -> None:
    drawer = (ROOT / "frontend" / "static" / "js" / "drawer.js").read_text(
        encoding="utf-8")
    darkroom = (ROOT / "frontend" / "darkroom.html").read_text(
        encoding="utf-8")
    darkroom_js = (ROOT / "frontend" / "static" / "js" / "darkroom.js").read_text(
        encoding="utf-8")
    assert "intel_ai" in drawer
    assert "tsdRunIntelAI" in drawer
    assert "renderChainGraph" in drawer
    assert 'id="dr-ai-card"' in darkroom
    assert "AI Assessments" in darkroom
    assert "runAI" in darkroom_js
    assert 'id="dr-chain-card"' in darkroom
    assert "loadChain" in darkroom_js
    assert "company-chain" in darkroom_js


def test_nav_data_status_badge_is_defined() -> None:
    # Regression (19/10): η κλήση setTimeout(_tsMountDataStatus) χωρίς ορισμό έσκαγε το render()
    # πριν από sidebar layout/logout/agent widget.
    assert 'function _tsMountDataStatus()' in NAV
    assert 'typeof _tsMountDataStatus' in NAV


def test_advisor_shell_has_capabilities() -> None:
    assert "plink('/capabilities'" in NAV


def test_advisor_tendersense_accordion_has_families() -> None:
    advisor = NAV.split("if (org && org.edition === 'advisor')", 1)[1]
    advisor = advisor.split("if (segment === 'institution')", 1)[0]
    for label in ("Pipeline", "Workspaces", "Intelligence", "Company Knowledge"):
        assert f'<div class="ts-subsec-label">{label}</div>' in advisor
    assert ".ts-subsec-label" in NAV
    assert "nav.js?v=20261029-nav1" in (
        ROOT / "frontend" / "app.html").read_text(encoding="utf-8")
