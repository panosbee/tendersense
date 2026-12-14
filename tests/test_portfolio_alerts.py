"""Tests: 🔔 Portfolio alerts (pure diff) + 📤 export rows."""
from __future__ import annotations

from backend.core.investsense import portfolio_alerts as pa
from backend.core.investsense import portfolio_export as px


def _curr(**kw):
    base = {"vat": "094222211", "name": "X ΑΕ", "sanctions_hit": False,
            "n_contracts": 10, "z20": 0.1, "quote_date": "2026-10-18"}
    base.update(kw)
    return base


def test_baseline_no_alerts():
    assert pa.build_alerts(None, _curr()) == []


def test_sanctions_new():
    out = pa.build_alerts(_curr(), _curr(sanctions_hit=True))
    assert len(out) == 1
    assert out[0]["type"] == "sanctions_new"
    assert out[0]["dedup_key"] == "094222211:sanctions"


def test_new_contracts():
    out = pa.build_alerts(_curr(n_contracts=10), _curr(n_contracts=13))
    assert len(out) == 1
    assert out[0]["type"] == "new_contracts"
    assert "+3" in out[0]["message"]


def test_stock_move_once_per_day():
    out = pa.build_alerts(_curr(z20=0.2), _curr(z20=2.4))
    assert len(out) == 1 and out[0]["type"] == "stock_move"
    assert out[0]["dedup_key"].endswith(":2026-10-18")
    # παραμένει πάνω από 2 αλλά το prev ήταν ήδη >2 → κανένα νέο
    out2 = pa.build_alerts(_curr(z20=2.2), _curr(z20=2.6))
    assert out2 == []


def test_no_change():
    assert pa.build_alerts(_curr(), _curr()) == []


def test_export_rows_and_csv():
    cards = [{
        "vat": "094222211", "name": "ΠΛΑΙΣΙΟ", "source": "graph",
        "in_graph": True, "ticker": None, "last_close": None, "z20": None,
        "n_contracts": 699, "total_eur": 100.0, "decayed_eur": 50.0,
        "n_orgs": 188, "top_pct": 1, "sector": "IT", "partners_n": 6,
        "sanctions_hit": False, "intel_hits": 3,
    }]
    rows = px.rows(cards)
    assert len(rows) == 1 and len(rows[0]) == len(px.HEADERS)
    raw = px.to_csv_bytes(rows)
    assert raw.startswith(b"\xef\xbb\xbf")  # BOM
    assert "ΠΛΑΙΣΙΟ" in raw.decode("utf-8-sig")
