"""Tests: Enterprise Greece adapter — WP JSON parsing + investment filter."""
from __future__ import annotations

from backend.core.investsense.sources.enterprise_greece import (
    EnterpriseGreeceAdapter,
)

_FIXTURE = [
    {
        "id": 100,
        "date": "2026-09-30T10:13:48",
        "link": "https://www.enterprisegreece.gov.gr/el/media-center/nea-ependysi-data-centers/",
        "title": {"rendered": "Νέα στρατηγική επένδυση για data centers εγκρίθηκε"},
        "excerpt": {"rendered": "<p>Επένδυση ύψους 500 εκατ. ευρώ.</p>"},
    },
    {
        "id": 101,
        "date": "2026-09-29T09:00:00",
        "link": "https://www.enterprisegreece.gov.gr/el/media-center/newsletter-septembriou/",
        "title": {"rendered": "Newsletter Σεπτεμβρίου 2026"},
        "excerpt": {"rendered": "<p>Τα νέα μας.</p>"},
    },
    {
        "id": 102,
        "date": "2026-09-28T08:00:00",
        "link": "https://www.enterprisegreece.gov.gr/el/media-center/elliniki-symmetochi-sth-deth-2026/",
        "title": {"rendered": "Ελληνική συμμετοχή στη ΔΕΘ 2026"},
        "excerpt": {"rendered": "<p>Εκθεσιακή συμμετοχή.</p>"},
    },
]


def test_filter_keeps_only_investment():
    adapter = EnterpriseGreeceAdapter()
    kept = [adapter.normalize(r) for r in _FIXTURE]
    kept = [k for k in kept if k]
    assert len(kept) == 1
    sig = kept[0]
    assert "data centers" in sig["title"]
    assert sig["signal_type"] == "strategic_investment"
    assert sig["stage"] == "announced"
    assert sig["wp_id"] == 100


def test_observed_at_from_post_date():
    adapter = EnterpriseGreeceAdapter()
    sig = adapter.normalize(_FIXTURE[0])
    assert sig["observed_at"] is not None
    assert sig["observed_at"].year == 2026


def test_normalize_rejects_empty():
    adapter = EnterpriseGreeceAdapter()
    assert adapter.normalize({"title": {"rendered": ""}, "link": "x"}) is None
    assert adapter.normalize({"title": {"rendered": "Επένδυση"}, "link": ""}) is None


def test_source_id_stable():
    adapter = EnterpriseGreeceAdapter()
    a = adapter.normalize(_FIXTURE[0])
    b = adapter.normalize(dict(_FIXTURE[0]))
    assert a["source_id"] == b["source_id"]


def test_adapter_registered():
    from backend.core.investsense.sources import ADAPTERS

    assert "enterprise_greece" in ADAPTERS
    assert "ppp_unit" in ADAPTERS
