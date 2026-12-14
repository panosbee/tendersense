"""Margin Sentinel — pure tests (invoice extraction sanitization)."""

from datetime import datetime, timezone

from backend.api.margin import (_clean_items, _iso_week,
                               _norm_item)


def test_clean_items_basic():
    out = _clean_items([{
        "description": "ΠΙΣΣΑ 50/70", "quantity": 30, "unit": "tn",
        "unit_price_eur": 500.0, "total_eur": 15000.0}])
    assert len(out) == 1
    assert out[0]["description"] == "ΠΙΣΣΑ 50/70"
    assert out[0]["quantity"] == 30.0
    assert out[0]["total_eur"] == 15000.0


def test_clean_items_computes_total_when_missing():
    out = _clean_items([{"description": "ΧΑΛΙΚΙ", "quantity": 20,
                         "unit_price_eur": 19.0}])
    assert out[0]["total_eur"] == 380.0


def test_clean_items_skips_empty_and_garbage():
    out = _clean_items([
        {"description": "", "quantity": 5},
        "not a dict",
        {"description": "ΤΣΙΜΕΝΤΟ", "quantity": "abc", "unit_price_eur": None},
        None,
    ])
    assert len(out) == 1
    assert out[0]["description"] == "ΤΣΙΜΕΝΤΟ"
    assert out[0]["quantity"] is None


def test_clean_items_rejects_negative():
    out = _clean_items([{"description": "ΕΚΠΤΩΣΗ", "quantity": -5,
                         "unit_price_eur": -10}])
    assert out[0]["quantity"] is None
    assert out[0]["unit_price_eur"] is None


def test_clean_items_caps_60():
    many = [{"description": f"ITEM {i}"} for i in range(100)]
    assert len(_clean_items(many)) == 60


def test_norm_item_canonical():
    assert _norm_item("Πίσσα 50/70 (BITUMEN)") == _norm_item("ΠΙΣΣΑ   50/70  BITUMEN")
    assert _norm_item("") == ""
    assert _norm_item(None) == ""


def test_iso_week_format():
    dt = datetime(2026, 10, 9, tzinfo=timezone.utc)
    assert _iso_week(dt) == "2026-W41"


def test_iso_week_pads():
    # 2026-01-05 = Δευτέρα, εβδομάδα 2!
    assert _iso_week(datetime(2026, 1, 5, tzinfo=timezone.utc)) == "2026-W02"
