"""Tests για participation extractor (evidence-locked validation)."""
from __future__ import annotations

from backend.core.company_bi.participation import validate_participants

TEXT = (
    "ΠΡΑΚΤΙΚΟ ΑΞΙΟΛΟΓΗΣΗΣ. Υποβλήθηκαν προσφορές από: "
    "ALPHA TECH Α.Ε., BETA SYSTEMS Ι.Κ.Ε. και GAMMA Ο.Ε. "
    "Απορρίφθηκε η προσφορά της DELTA ΛΤΔ λόγω ελλιπούς φακέλου."
)


def test_keeps_only_verbatim_quoted_participants() -> None:
    data = {
        "participants": [
            {"name": "ALPHA TECH Α.Ε.", "quote": "ALPHA TECH Α.Ε.", "status": "participant"},
            {"name": "BETA SYSTEMS Ι.Κ.Ε.", "quote": "BETA SYSTEMS Ι.Κ.Ε.", "status": "winner"},
            {"name": "ΦΑΝΤΑΣΤΙΚΗ ΕΤΑΙΡΕΙΑ", "quote": "δεν υπάρχει στο κείμενο", "status": "participant"},
            {"name": "ΧΩΡΙΣ QUOTE", "status": "participant"},
        ],
        "note": "3 προσφορές",
    }
    out = validate_participants(data, TEXT)
    names = [p["name"] for p in out["participants"]]
    assert names == ["ALPHA TECH Α.Ε.", "BETA SYSTEMS Ι.Κ.Ε."]
    assert out["participants"][1]["status"] == "winner"
    assert out["note"] == "3 προσφορές"


def test_normalizes_whitespace_and_dedupes() -> None:
    data = {"participants": [
        {"name": "  ALPHA   TECH Α.Ε. ", "quote": "ALPHA   TECH Α.Ε.", "status": "x"},
        {"name": "alpha tech α.ε.", "quote": "ALPHA TECH Α.Ε.", "status": "participant"},
    ]}
    out = validate_participants(data, TEXT)
    assert len(out["participants"]) == 1
    assert out["participants"][0]["status"] == "participant"  # άγνωστο status → participant


def test_empty_payload() -> None:
    out = validate_participants({}, TEXT)
    assert out == {"participants": [], "note": ""}
