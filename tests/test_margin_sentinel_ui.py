"""Regression: Margin Sentinel must be first-class in Company BI."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_margin_sentinel_is_before_kpis() -> None:
    html = (ROOT / "frontend" / "company-bi.html").read_text(encoding="utf-8")
    assert html.index('id="cb-margin-card"') < html.index('id="kpi-interest"')
    assert "Ανέβασε τιμολόγια" in html


def test_margin_cancel_uses_delete_api() -> None:
    js = (ROOT / "frontend" / "static" / "js" / "margin.js").read_text(
        encoding="utf-8")
    assert "/api/margin/invoices/" in js
    assert "method: 'DELETE'" in js
