"""Tests για FundSense Partner finder (pure): parser + aggregation."""
from __future__ import annotations

from backend.core.fundsense.partners import (
    aggregate_partners,
    matched_projects,
    needs_live_search,
)
from backend.core.fundsense.sources.cordis import parse_participants_html

HTML = (
    '<div data-se="org_coordinator"><h3>Coordinator</h3>'
    '<div class="c-organisation__name">UNIVERSITEIT ANTWERPEN</div>'
    '<a href="https://x/Organisation%20PIC/999902870">p</a>'
    '<p>Net EU contribution</p><span>&euro; 200 400,00</span>'
    '<p>Address</p><p>PRINSSTRAAT 13</p><p>2000 Antwerpen</p>'
    '<p>Belgium</p></div>'
    '<div data-se="org_participant"><h3>Participant</h3>'
    '<div class="c-organisation__name">'
    'FOUNDATION FOR RESEARCH AND TECHNOLOGY HELLAS</div>'
    '<a href="https://x/Organisation%20PIC/998937577">p</a>'
    '<p>Net EU contribution</p><span>&euro; 150 000,00</span>'
    '<p>Address</p><p>N PLASTIRA 100</p><p>Heraklion</p>'
    '<p>Greece</p></div>'
)


def test_parse_participants_html() -> None:
    parts = parse_participants_html(HTML)
    assert len(parts) == 2
    coord, part = parts
    assert coord["name"] == "UNIVERSITEIT ANTWERPEN"
    assert coord["role"] == "coordinator"
    assert coord["country"] == "BELGIUM"
    assert coord["pic"] == "999902870"
    assert coord["ec_contribution_eur"] == 200400.0
    assert part["role"] == "participant"
    assert part["country"] == "GREECE"
    assert part["pic"] == "998937577"
    assert part["ec_contribution_eur"] == 150000.0


NEW_HTML = (
    '<div data-se="org_coordinator">'
    '<div class="c-organisation c-part-info  ">'
    '<div class="c-part-info__title">UNIVERSITE DE STRASBOURG </div>'
    'France'
    '<p>Net EU contribution</p><span>&euro; 521 078,40</span>'
    '<a href="https://x/Organisation%20PIC/996569950">p</a>'
    '</div></div>'
    '<div><div class="c-organisation c-part-info expandable ">'
    '<div class="c-part-info__title">'
    'KARLSRUHER INSTITUT FUER TECHNOLOGIE </div>'
    'Germany'
    '<p>Net EU contribution</p><span>&euro; 100 000,00</span>'
    '<a href="https://x/Organisation%20PIC/990797674">p</a>'
    '</div></div>'
    '<div><div class="c-organisation c-part-info expandable ">'
    '<div class="c-part-info__title">'
    'UNIVERSITY OF PELOPONNESE <span>Greece</span></div>'
    'Greece'
    '<p>Net EU contribution</p><span>&euro; 80 000,00</span>'
    '<a href="https://x/Organisation%20PIC/999111222">p</a>'
    '</div></div>'
    '<div><div class="c-organisation c-part-info expandable ">'
    '<div class="c-part-info__title">UNIVERSITE DU LUXEMBOURG </div>'
    'Luxembourg'
    '<p>Net EU contribution</p><span>&euro; 90 000,00</span>'
    '<a href="https://x/Organisation%20PIC/999333444">p</a>'
    '</div></div>'
)


def test_parse_participants_new_layout() -> None:
    parts = parse_participants_html(NEW_HTML)
    assert len(parts) == 4
    assert parts[0]["name"] == "UNIVERSITE DE STRASBOURG"
    assert parts[0]["role"] == "coordinator"
    assert parts[0]["country"] == "FRANCE"
    assert parts[0]["pic"] == "996569950"
    assert parts[0]["ec_contribution_eur"] == 521078.4
    assert parts[1]["role"] == "participant"
    assert parts[1]["name"] == "KARLSRUHER INSTITUT FUER TECHNOLOGIE"
    assert parts[1]["country"] == "GERMANY"
    assert parts[1]["pic"] == "990797674"
    assert parts[2]["name"] == "UNIVERSITY OF PELOPONNESE"
    assert parts[2]["country"] == "GREECE"
    assert parts[2]["pic"] == "999111222"
    assert parts[3]["name"] == "UNIVERSITE DU LUXEMBOURG"
    assert parts[3]["country"] == "LUXEMBOURG"
    assert parts[3]["pic"] == "999333444"


def _doc(sid, title, keywords, participants=None):
    return {"source_id": sid, "title": title, "acronym": sid.upper(),
            "keywords": keywords, "source_url": f"https://c/{sid}",
            "start_date": None, "participants": participants or []}


def test_matched_projects_threshold() -> None:
    docs = [
        _doc("a", "Machine learning cybersecurity platform",
             ["machine learning", "cybersecurity"]),
        _doc("b", "Machine learning for health", ["machine learning"]),
        _doc("c", "Rail transport", []),
    ]
    matched, weak = matched_projects(["machine learning", "cybersecurity"],
                                     docs)
    # 1 hit αρκεί — το «a» (2 hits) πρώτο, μετά το «b».
    assert [d["source_id"] for d in matched] == ["a", "b"]
    assert weak == 1


def test_aggregate_partners_counts_and_sort() -> None:
    participants_a = [
        {"name": "UNIVERSITY A", "country": "GR", "role": "coordinator",
         "ec_contribution_eur": 100},
        {"name": "COMPANY B", "country": "DE", "role": "participant",
         "ec_contribution_eur": 50},
    ]
    participants_c = [
        {"name": "UNIVERSITY A", "country": "GR", "role": "participant",
         "ec_contribution_eur": 70},
    ]
    docs = [
        _doc("a", "A", [], participants_a),
        _doc("c", "C", [], participants_c),
    ]
    rows = aggregate_partners(docs)
    assert rows[0]["name"] == "UNIVERSITY A"
    assert rows[0]["projects_count"] == 2
    assert rows[0]["coordinator_count"] == 1
    assert rows[0]["total_ec_eur"] == 170.0
    assert rows[1]["name"] == "COMPANY B"


def test_aggregate_excludes_own_name() -> None:
    docs = [_doc("a", "A", [], [
        {"name": "ΠΑΝΕΠΙΣΤΗΜΙΟ ΚΡΗΤΗΣ", "country": "GR",
         "role": "coordinator", "ec_contribution_eur": 1},
        {"name": "OTHER ORG", "country": "FR", "role": "participant",
         "ec_contribution_eur": 1},
    ])]
    rows = aggregate_partners(docs, own_name="Πανεπιστήμιο Κρήτης")
    assert [r["name"] for r in rows] == ["OTHER ORG"]


def test_matched_uses_summary_text() -> None:
    docs = [
        {"source_id": "a", "title": "Project X", "acronym": None,
         "keywords": [],
         "summary": "We apply machine learning to cyber security problems."},
        {"source_id": "b", "title": "Project Y", "acronym": None,
         "keywords": ["machine learning"], "summary": None},
    ]
    matched, weak = matched_projects(["machine learning", "cyber security"],
                                     docs)
    assert [d["source_id"] for d in matched] == ["a", "b"]
    assert weak == 1


def test_phrase_space_normalization() -> None:
    docs = [{"source_id": "a",
             "title": "Cyber-security platform using machine learning",
             "acronym": None, "keywords": [], "summary": None}]
    matched, _ = matched_projects(["machine learning", "cyber security"],
                                  docs)
    assert [d["source_id"] for d in matched] == ["a"]


def _plain(sid, text):
    return {"source_id": sid, "title": text, "acronym": None,
            "keywords": [], "summary": None}


def test_needs_live_search_coverage() -> None:
    ml_docs = [_plain(str(i), "machine learning project") for i in range(6)]
    assert needs_live_search(
        ["machine learning", "cyber security"], ml_docs) is True
    both = ml_docs + [_plain("x", "cyber security platform")]
    assert needs_live_search(["machine learning"], both) is False
    assert needs_live_search(
        ["machine learning", "cyber security"], both) is False
    assert needs_live_search(
        ["machine learning", "cyber security"], []) is True
