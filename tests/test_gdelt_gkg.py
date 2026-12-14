from __future__ import annotations

import csv
import io
import zipfile

from backend.core.investsense.gdelt_gkg import parse_zip, relevance_score


def _zip(rows: list[list[str]]) -> bytes:
    data = io.StringIO()
    writer = csv.writer(data, delimiter="\t", lineterminator="\n")
    writer.writerows(rows)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("sample.gkg.csv", data.getvalue())
    return out.getvalue()


def _row(record_id: str, location: str, org: str = "") -> list[str]:
    row = [""] * 16
    row[0] = record_id
    row[1] = "20261031180000"
    row[3] = "example.com"
    row[4] = "https://example.com/" + record_id
    row[7] = "ECON_STOCKMARKET"
    row[9] = location
    row[11] = ""
    row[13] = org
    row[15] = "1.0,2.0,3.0"
    return row


def test_gkg_keeps_only_watch_countries() -> None:
    rows = parse_zip(_zip([
        _row("gr", "1#GR#GR##"),
        _row("zz", "1#ZZ#ZZ##"),
    ]))
    assert [row["gkg_record_id"] for row in rows] == ["gr"]
    assert rows[0]["countries"] == ["GR"]


def test_gkg_normalizes_companies_for_exact_linking() -> None:
    from backend.core.investsense.gdelt_gkg import _link_companies

    rows = parse_zip(_zip([_row(
        "link", "1#GR#GR##", "SPACE HELLAS S.A.")]))
    linked = _link_companies(
        rows[0],
        {"space hellas s a": {"vat": "094006030", "name": "SPACE HELLAS"}},
    )
    assert linked == [{"vat": "094006030", "name": "SPACE HELLAS"}]


def test_gkg_relevance_prefers_linked_company_or_country() -> None:
    linked = {"linked_companies": [{"vat": "1"}], "countries": [], "themes": []}
    country = {"linked_companies": [], "countries": ["GR"], "themes": []}
    theme_only = {"linked_companies": [], "countries": [], "themes": ["CYBER"]}
    assert relevance_score(linked) == 2
    assert relevance_score(country, country="GR") == 2
    assert relevance_score(theme_only, theme="CYBER") == 1
