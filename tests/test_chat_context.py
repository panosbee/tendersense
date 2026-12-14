"""Surface-aware Κάλχας context — pure mapping + prompt block."""
from __future__ import annotations

from backend.core.agent.context import context_block, surface_from_path


def test_surface_from_path() -> None:
    assert surface_from_path("/") == "tendersense"
    assert surface_from_path("/matches") == "tendersense"
    assert surface_from_path("/tenders/abc") == "tendersense"
    assert surface_from_path("/radar") == "tendersense"
    assert surface_from_path("/investsense") == "investsense"
    assert surface_from_path("/investsense#portfolio") == "investsense"
    assert surface_from_path("/company-bi") == "company_bi"
    assert surface_from_path("/fundsense") == "fundsense"
    assert surface_from_path("/authority") == "authority"
    assert surface_from_path("/admin/impersonation") == "admin"
    assert surface_from_path("/darkroom") == "admin"
    assert surface_from_path("/chat") is None


def test_context_block_contains_subject_and_note() -> None:
    block = context_block({
        "surface": "tendersense", "mode": "supplier",
        "label": "BYTE COMPUTER (ΑΦΜ 094265075)",
        "note": "Supplier context — μιλάς για την Byte.",
        "portfolio": [], "catalog_products": 11, "entity": None,
    })
    assert "BYTE COMPUTER" in block
    assert "094265075" in block
    assert "Supplier context" in block
    assert "catalog products: 11" in block
