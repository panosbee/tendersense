"""Tests για FundSense F8a sources (pure): normalize EU F&T v2 / ΕΛΙΔΕΚ,
φίλτρα, checksum, SEDIA parsing."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

from backend.core.fundsense.sources.base import (
    checksum_of,
    content_checksum,
    extract_numbers,
)
from backend.core.fundsense.sources.cordis import (
    as_list,
    normalize as cordis_norm,
    parse_date,
)
from backend.core.fundsense.sources.elidek import is_funding_item, normalize as elidek_norm
from backend.core.fundsense.sources.eu_ft import (
    budget_from_overview,
    normalize as euft_norm,
    parse_sedia_datetime,
    readable_program,
    status_to_call_status,
)

EUFT_RAW = {
    "metadata": {
        "identifier": ["HORIZON-CL5-2026-10-D2-03"],
        "callIdentifier": ["HORIZON-CL5-2026-10"],
        "title": ["Integrated battery production"],
        "status": ["31094502"],
        "deadlineDate": ["2026-10-08T00:00:00.000+0000"],
        "esST_programmes": ["Horizon Europe"],
        "budgetOverview": json.dumps({
            "budgetTopicActionMap": {
                "x": {"action": "HORIZON-CL5-2026-10-D2-03",
                      "budget": [{"value": 5000000}]},
            },
        }),
    },
}


def test_euft_normalize_v2() -> None:
    item = euft_norm(EUFT_RAW)
    assert item is not None
    assert item["source"] == "eu_ft"
    assert item["source_id"] == "HORIZON-CL5-2026-10-D2-03"
    assert item["call_status"] == "open"
    assert item["instrument_family"] == "grant"
    assert item["program"] == "Horizon Europe"
    assert item["budget_eur"] == 5000000.0
    assert item["deadline"] == datetime(2026, 10, 8, tzinfo=timezone.utc)
    assert "topic-details" in item["source_url"]


def test_euft_status_codes_and_missing_id() -> None:
    raw = {**EUFT_RAW, "metadata": {**EUFT_RAW["metadata"],
                                   "status": ["31094503"]}}
    assert euft_norm(raw)["call_status"] == "closed"
    raw2 = {**EUFT_RAW, "metadata": {**EUFT_RAW["metadata"],
                                     "status": ["Forthcoming"]}}
    assert euft_norm(raw2)["call_status"] == "forecast"
    assert euft_norm({"metadata": {"title": ["x"]}}) is None


def test_sedia_datetime_and_status() -> None:
    dt = parse_sedia_datetime("2026-10-08T00:00:00.000+0000")
    assert dt == datetime(2026, 10, 8, tzinfo=timezone.utc)
    assert parse_sedia_datetime(None) is None
    assert status_to_call_status("31094502") == "open"
    assert status_to_call_status("31094501") == "forecast"
    assert status_to_call_status("Open") == "open"


def test_budget_from_overview() -> None:
    assert budget_from_overview(json.dumps(
        {"b": [{"value": "1.200.000"}]})) == 1200000.0
    assert budget_from_overview("not-json") is None
    assert budget_from_overview(None) is None


def test_readable_program() -> None:
    assert readable_program("Horizon Europe") == "Horizon Europe"
    assert readable_program("43251575") is None
    assert readable_program(["43251575"]) is None
    assert readable_program(None) is None


CORDIS_RAW = {
    "@attributes": {"score": "1.5E-5"},
    "project": {
        "id": "101285692",
        "rcn": "285338",
        "acronym": "QLAIM",
        "title": "Claiming 'Sexual Minority': A Transnational Political History.",
        "objective": "QLAIM challenges the established historiographical premise.",
        "keywords": "Queer History, Sexual Minority, East-Central Europe.",
        "startDate": "2027-12-01",
        "endDate": "2029-11-30",
        "duration": "24",
        "status": "SIGNED",
        "ecMaxContribution": "200400",
        "totalCost": "0",
        "identifiers": {"grantDoi": "10.3030/101285692"},
        "contenttype": "project",
        "language": "en",
    },
}


def test_cordis_normalize() -> None:
    item = cordis_norm(CORDIS_RAW)
    assert item is not None
    assert item["source"] == "cordis"
    assert item["source_id"] == "101285692"
    assert item["acronym"] == "QLAIM"
    assert item["status"] == "SIGNED"
    assert item["start_date"] == datetime(2027, 12, 1, tzinfo=timezone.utc)
    assert item["end_date"] == datetime(2029, 11, 30, tzinfo=timezone.utc)
    assert item["duration_months"] == 24
    assert item["ec_contribution_eur"] == 200400.0
    assert item["total_cost_eur"] is None  # 0 → None (όχι ψευδές μηδέν)
    assert item["keywords"] == ["Queer History", "Sexual Minority",
                                "East-Central Europe"]
    assert item["grant_doi"] == "10.3030/101285692"
    assert "cordis.europa.eu/project/id/101285692" in item["source_url"]


def test_cordis_helpers() -> None:
    assert as_list(None) == []
    assert as_list({"a": 1}) == [{"a": 1}]
    assert as_list([1, 2]) == [1, 2]
    assert parse_date("2027-12-01") is not None
    assert parse_date("2027-12-01 10:00:00") is not None
    assert parse_date("χωρίς") is None
    assert cordis_norm({"project": {"title": "x"}}) is None


def test_content_checksum_detects_changes() -> None:
    base = {"source": "cordis", "source_id": "1", "title": "A",
            "ec_contribution_eur": 100.0}
    assert content_checksum(base) == content_checksum(dict(base))
    assert content_checksum(base) != content_checksum(
        {**base, "ec_contribution_eur": 200.0})


def test_extract_numbers_nested() -> None:
    assert extract_numbers({"a": [{"v": "1.500,50"}], "b": 2}) == [1500.5, 2.0]


def test_elidek_filters() -> None:
    assert is_funding_item("Πρόσκληση χρηματοδότησης ερευνητικών έργων 2026")
    assert not is_funding_item(
        "Πρόσκληση εκδήλωσης ενδιαφέροντος για την πλήρωση δύο (2) θέσεων")
    assert not is_funding_item("Το ΕΛ.ΙΔ.Ε.Κ. συμμετέχει στην 90ή ΔΕΘ")


def test_elidek_normalize_with_deadline() -> None:
    raw = {
        "title": "Πρόσκληση χρηματοδότησης ερευνητικών έργων 2026",
        "link": "https://elidek.gr/prosklisi-xrimatodotisis-2026/",
        "pubDate": "Mon, 06 Jul 2026 08:00:00 +0000",
        "description": "προθεσμία υποβολής έως 30/09/2026",
    }
    item = elidek_norm(raw)
    assert item is not None
    assert item["source_id"] == "prosklisi-xrimatodotisis-2026"
    assert item["deadline"] == date(2026, 9, 30)
    assert item["region"] == "Ελλάδα"
    assert item["call_status"] == "unknown"
    assert elidek_norm({**raw, "title": "Νέα του ΕΛΙΔΕΚ"}) is None


def test_checksum_changes_with_content() -> None:
    base = {"source": "eu_ft", "source_id": "X", "title": "A",
            "call_status": "open", "budget_eur": 1.0, "deadline": None,
            "program": "P"}
    changed = {**base, "title": "B"}
    assert checksum_of(base) == checksum_of(dict(base))
    assert checksum_of(base) != checksum_of(changed)


def test_elidek_parse_wp_items_and_iso_date() -> None:
    from backend.core.fundsense.sources.elidek import (
        _parse_rfc822, parse_wp_items)

    payload = [
        {"title": {"rendered": "Νέα Προκήρυξη &amp; Υποτροφιών"},
         "link": "https://www.elidek.gr/nea-prokiryxi/",
         "date": "2026-09-04T08:19:16",
         "excerpt": {"rendered": "<p>Περιγραφή&nbsp;προκήρυξης</p>"}},
        {"title": {"rendered": ""}, "link": "https://x/empty"},
        "bad-row",
    ]
    items = parse_wp_items(payload)
    assert len(items) == 1
    assert items[0]["title"] == "Νέα Προκήρυξη & Υποτροφιών"
    assert items[0]["kind"] == "wp"
    assert "Περιγραφή προκήρυξης" in items[0]["description"]
    parsed = _parse_rfc822("2026-09-04T08:19:16")
    assert parsed is not None and parsed.year == 2026 and parsed.tzinfo
    assert _parse_rfc822("garbage") is None


def test_euft_extract_document_urls() -> None:
    from backend.core.fundsense.sources.eu_ft import extract_document_urls

    metadata = {
        "topicConditions": [
            '<a href="https://ec.europa.eu/info/funding-tenders/'
            'opportunities/docs/2021-2027/horizon/wp-call/2026-2027/'
            'wp-4-health_horizon-2026-2027_en.pdf">WP</a>',
            "https://ec.europa.eu/info/funding-tenders/opportunities/docs/"
            "2021-2027/horizon/guidance/programme-guide_horizon_en.pdf",
            "duplicate https://ec.europa.eu/info/funding-tenders/"
            "opportunities/docs/2021-2027/horizon/guidance/"
            "programme-guide_horizon_en.pdf",
        ],
        "supportInfo": [
            "https://ec.europa.eu/info/funding-tenders/opportunities/docs/"
            "2021-2027/common/ftp/tc_en.pdf",
        ],
    }
    docs = extract_document_urls(metadata)
    assert docs[0]["kind"] == "work_programme"
    assert docs[0]["name"] == "wp-4-health_horizon-2026-2027_en.pdf"
    kinds = [d["kind"] for d in docs]
    assert "programme_guide" in kinds
    urls = [d["url"] for d in docs]
    assert len(urls) == len(set(urls))
