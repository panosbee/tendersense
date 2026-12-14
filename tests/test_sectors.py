"""Tests: FundSense sector classification + aggregates (pure)."""
from datetime import datetime, timedelta, timezone

from backend.core.fundsense.sectors import build_sectors, classify

NOW = datetime(2026, 10, 19, tzinfo=timezone.utc)


def _opp(sid, title, status="open", budget=None, deadline=None,
         program=None, summary=None):
    return {"source_id": sid, "title": title, "summary": summary,
            "call_status": status, "budget_eur": budget,
            "deadline": deadline, "program": program, "raw": {}}


def test_classify_digital():
    assert "digital" in classify(_opp("1", "Πλατφόρμα cloud και "
                                           "κυβερνοασφάλειας"))


def test_classify_health():
    assert "health" in classify(_opp("1", "Καινοτόμα ιατρικά "
                                          "μηχανήματα για νοσοκομεία"))


def test_classify_energy():
    assert "energy" in classify(_opp(
        "1", "Ανανεώσιμες πηγές ενέργειας και κλιματική ουδετερότητα"))


def test_classify_multi_sector():
    keys = classify(_opp("1", "Ψηφιακή υγεία με τεχνητή νοημοσύνη"))
    assert "digital" in keys and "health" in keys


def test_classify_unclassified():
    assert classify(_opp("1", "Ανακοίνωση για γενική συνέλευση")) == []


def test_build_aggregates():
    opps = [
        _opp("a", "Ψηφιακός μετασχηματισμός", status="open",
             budget=1_000_000, deadline=NOW + timedelta(days=10),
             program="ΕΣΠΑ"),
        _opp("b", "Πληροφορική και cloud", status="forecast",
             budget=2_000_000, program="ΕΣΠΑ"),
        _opp("c", "Ιατρικός εξοπλισμός", status="closed",
             program="ΕΣΠΑ"),
    ]
    out = build_sectors(opps, now=NOW)
    assert out["total"] == 3
    assert out["classified"] == 3
    assert out["unclassified"] == 0
    digital = next(s for s in out["sectors"] if s["key"] == "digital")
    assert digital["n"] == 2 and digital["open"] == 1
    assert digital["closing_30d"] == 1
    assert digital["budget_total"] == 3_000_000
    assert digital["budget_n"] == 2
    assert digital["median_budget"] == 1_500_000
    assert digital["top_programs"][0] == {"program": "ΕΣΠΑ", "n": 2}


def test_unclassified_counted():
    out = build_sectors([
        _opp("a", "Cloud πλατφόρμα"),
        _opp("b", "Γενική ανακοίνωση"),
    ], now=NOW)
    assert out["unclassified"] == 1
    assert out["classified"] == 1


def test_closed_not_counted_in_closing():
    out = build_sectors([_opp(
        "a", "Ψηφιακό έργο", status="closed",
        deadline=NOW + timedelta(days=5))], now=NOW)
    digital = out["sectors"][0]
    assert digital["closing_30d"] == 0


def test_empty_sectors_excluded():
    out = build_sectors([_opp("a", "Γενικό κείμενο χωρίς όρους")],
                        now=NOW)
    assert out["sectors"] == []


def test_multisector_inflates_counts():
    out = build_sectors([
        _opp("a", "Ψηφιακή υγεία"), _opp("b", "Ψηφιακή υγεία")],
        now=NOW)
    keys = {s["key"]: s["n"] for s in out["sectors"]}
    assert keys["digital"] == 2 and keys["health"] == 2
