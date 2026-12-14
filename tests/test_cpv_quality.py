"""Regression: ποιότητα CPV suggester — ICT προϊόντα ΠΡΕΠΕΙ να παίρνουν
μόνο ICT CPV. Το ιστορικό bug: «Υπηρεσίες τεχνικής υποστήριξης λογισμικού»
→ 33180000 (ιατρικές συσκευές υποστήριξης) μέσω lexical σκουπιδιών.
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from backend.core.ingestion.cpv_suggester import (
    _is_ict_query,
    _is_medical_query,
    SYSTEM,
    _shortlist_for_query,
    sanitize_cpv_codes,
)


def test_ict_detection() -> None:
    assert _is_ict_query("ΥΠΗΡΕΣΙΕΣ ΤΕΧΝΙΚΗΣ ΥΠΟΣΤΗΡΙΞΗΣ ΕΞΕΙΔΙΚΕΥΜΕΝΟΥ ΛΟΓΙΣΜΙΚΟΥ")
    assert _is_ict_query("Custom software development services")
    assert _is_ict_query("Ψηφιακές υπηρεσίες πληροφορικής")
    assert not _is_ict_query("Χειρουργικά γάντια νιτριλίου")
    assert not _is_ict_query("Προμήθεια γάλακτος σχολείων")


def test_medical_detection() -> None:
    assert _is_medical_query("Χειρουργικά γάντια νιτριλίου αποστειρωμένα")
    assert _is_medical_query("surgical gloves sterile")
    assert _is_medical_query("Απορροφήσιμο ράμμα χειρουργικής ραφής")
    assert not _is_medical_query("Υπηρεσίες υποστήριξης λογισμικού")
    # Regression: «προγράμματα» περιέχει «ράμμα» — ΔΕΝ είναι ιατρικό.
    # Είχε σπάσει τις δορυφορικές υπηρεσίες (medical guardrail 33/38).
    assert not _is_medical_query(
        "Συμμετοχή σε εθνικά και ευρωπαϊκά διαστημικά προγράμματα, δορυφορικές επικοινωνίες"
    )
    assert not _is_medical_query("Πρόγραμμα εκπαίδευσης προσωπικού")


def test_ict_guardrail_blocks_medical_and_junk_codes() -> None:
    """ICT query → shortlist ΜΟΝΟ ICT roots (κόβει 33/22/42/45 κτλ)."""
    ict_query = "ΥΠΗΡΕΣΙΕΣ ΤΕΧΝΙΚΗΣ ΥΠΟΣΤΗΡΙΞΗΣ ΕΞΕΙΔΙΚΕΥΜΕΝΟΥ ΛΟΓΙΣΜΙΚΟΥ ΕΦΑΡΜΟΓΩΝ"
    semantic = [
        {"code": "72611000", "description": "Υπηρεσίες τεχνικής υποστήριξης Η/Υ", "source": "semantic"},
        {"code": "72230000", "description": "Ανάπτυξη λογισμικού", "source": "semantic"},
    ]
    junk = [
        {"code": "33180000", "description": "Ιατρικές συσκευές υποστήριξης", "source": "mongo"},
        {"code": "22314000", "description": "Έντυπα", "source": "mongo"},
        {"code": "45111300", "description": "Υπηρεσίες αποσυναρμολόγησης", "source": "mongo"},
    ]
    with patch(
        "backend.core.ingestion.cpv_suggester._semantic_shortlist_for_query",
        return_value=semantic,
    ), patch(
        "backend.core.ingestion.cpv_suggester._mongo_shortlist_for_query",
        new=AsyncMock(return_value=junk),
    ), patch(
        "backend.core.ingestion.cpv_suggester._jina_rerank_shortlist",
        side_effect=lambda q, c, k: c[:k],
    ):
        shortlist = asyncio.run(
            _shortlist_for_query(ict_query, use_jina_rerank=True)
        )
    codes = [c["code"] for c in shortlist]
    roots = {c[:2] for c in codes}
    # ιατρικά/άσχετα ΔΕΝ μπαίνουν ποτέ
    assert "33180000" not in codes
    assert "22314000" not in codes
    assert "45111300" not in codes
    assert roots.issubset({"30", "31", "32", "48", "64", "71", "72", "79"})
    assert codes[0].startswith(("72", "30", "48"))  # semantic σωστά πρώτα


def test_medical_query_keeps_33_family() -> None:
    medical_query = "Χειρουργικά γάντια νιτριλίου αποστειρωμένα"
    semantic = [
        {"code": "33141420", "description": "Γάντια χειρουργικά", "source": "semantic"},
    ]
    junk = [
        {"code": "18424300", "description": "Γάντια προστασίας", "source": "mongo"},
    ]
    with patch(
        "backend.core.ingestion.cpv_suggester._semantic_shortlist_for_query",
        return_value=semantic,
    ), patch(
        "backend.core.ingestion.cpv_suggester._mongo_shortlist_for_query",
        new=AsyncMock(return_value=junk),
    ), patch(
        "backend.core.ingestion.cpv_suggester._jina_rerank_shortlist",
        side_effect=lambda q, c, k: c[:k],
    ):
        shortlist = asyncio.run(
            _shortlist_for_query(medical_query, use_jina_rerank=True)
        )
    codes = [c["code"] for c in shortlist]
    assert codes[0].startswith("33")
    assert "33100000" in codes  # medical fallback


def test_works_guardrail_blocks_it_and_medical() -> None:
    """Οικοδομικό προϊόν → μόνο 44/45/71 roots (κόβει ICT 48, ιατρικά 33)."""
    works_query = "Κατασκευή κτιρίου και οικοδομικές εργασίες συντήρησης"
    semantic = [
        {"code": "45210000", "description": "Κατασκευαστικές εργασίες κτιρίων", "source": "semantic"},
    ]
    junk = [
        {"code": "48000000", "description": "Πακέτα λογισμικού", "source": "mongo"},
        {"code": "33100000", "description": "Ιατρικές συσκευές", "source": "mongo"},
        {"code": "45310000", "description": "Ηλεκτρολογικές εγκαταστάσεις", "source": "mongo"},
    ]
    with patch(
        "backend.core.ingestion.cpv_suggester._semantic_shortlist_for_query",
        return_value=semantic,
    ), patch(
        "backend.core.ingestion.cpv_suggester._mongo_shortlist_for_query",
        new=AsyncMock(return_value=junk),
    ), patch(
        "backend.core.ingestion.cpv_suggester._jina_rerank_shortlist",
        side_effect=lambda q, c, k: c[:k],
    ):
        shortlist = asyncio.run(
            _shortlist_for_query(works_query, use_jina_rerank=True)
        )
    codes = [c["code"] for c in shortlist]
    roots = {c[:2] for c in codes}
    assert roots.issubset({"44", "45", "71"})
    assert "48000000" not in codes
    assert "33100000" not in codes


def test_unknown_domain_abstains() -> None:
    """Άγνωστο domain → κανένα στενό φίλτρο (τίμια αποχή)."""
    from backend.core.ingestion.cpv_suggester import _guardrail_roots

    assert _guardrail_roots("Κατασκευή") is not None
    assert _guardrail_roots("Λογισμικό") is not None
    assert _guardrail_roots("Αεροπορικά ναύλα") is None


def test_sanitize_rejects_non_codes() -> None:
    assert sanitize_cpv_codes(["33141420-0", "γάντι", "3314142"]) == ["33141420"]
    assert sanitize_cpv_codes(["abc", ""]) == []

def test_cpv_prompt_is_domain_agnostic() -> None:
    lowered = SYSTEM.casefold()
    assert "ιατρ" not in lowered
    assert "33xxxxxx" not in lowered
    assert "αγαθ" in lowered
    assert "έργ" in lowered
    assert "υπηρεσ" in lowered

