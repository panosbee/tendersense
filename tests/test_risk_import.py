"""CSV import for the exposure/limits ledger."""
from __future__ import annotations

from backend.core.investsense.risk_ledger import (
    parse_exposure_file,
    parse_limit_file,
)


def test_parse_exposure_csv_greek_headers_and_numbers() -> None:
    data = (
        "ΑΦΜ;Επωνυμία;Ποσό;Τύπος;Ημερομηνία\n"
        "094265075;BYTE;1.234,56;απαίτηση;2026-10-27\n"
        "111111111;TEST;500;credit;2026-10-27\n"
    ).encode("utf-8")
    rows = parse_exposure_file(data, "exposures.csv")
    assert len(rows) == 2
    assert rows[0]["counterparty_vat"] == "094265075"
    assert rows[0]["amount_eur"] == 1234.56
    assert rows[0]["exposure_type"] == "trade_receivable"
    assert rows[1]["exposure_type"] == "credit_line"


def test_parse_exposure_csv_mitigation() -> None:
    data = (
        "VAT;Name;Amount;Mitigation;Type\n"
        "094265075;BYTE;1000;300;credit_line\n"
    ).encode("utf-8")
    rows = parse_exposure_file(data, "exposures.csv")
    assert rows[0]["mitigation_eur"] == 300
    assert rows[0]["amount_eur"] == 1000


def test_parse_limit_csv() -> None:
    data = (
        "scope_type;scope_key;scope_label;limit_eur;warning_pct\n"
        "company;094265075;BYTE;500000;80\n"
        "sector;J;IT;1000000;90\n"
    ).encode("utf-8")
    rows = parse_limit_file(data, "limits.csv")
    assert len(rows) == 2
    assert rows[0]["scope_type"] == "company"
    assert rows[0]["limit_eur"] == 500000
    assert rows[1]["scope_key"] == "J"
