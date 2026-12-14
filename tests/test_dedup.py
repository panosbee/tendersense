"""Unit tests for cross-source dedup key extraction (ΑΔΑ / ΑΔΑΜ)."""
from __future__ import annotations

from backend.core.crawler.dedup import (
    extract_ada_codes,
    extract_adam_codes,
    extract_dedup_keys_from_tender_doc,
    extract_dedup_keys_from_text,
)

ADA_VALID = "6Ψ4Σ46ΨΨ3Α-9ΟΜ"  # 10 chars + "-" + 3 chars


def test_extract_ada():
    assert ADA_VALID in extract_ada_codes(f"ΑΔΑ: {ADA_VALID} διακήρυξη")


def test_extract_multiple_ada():
    keys = extract_ada_codes(f"ΑΔΑ Α: {ADA_VALID}, ΑΔΑ Β: 7Ψ4Σ46ΨΨ3Β-9ΟΝ")
    assert len(keys) == 2


def test_extract_adam():
    assert "25PROC010000001" in extract_adam_codes("ΑΔΑΜ: 25PROC010000001")


def test_extract_adam_variants():
    assert extract_adam_codes("23REQ009876543")
    assert extract_adam_codes("24AWRD012345678")
    assert extract_adam_codes("22CON012345678")


def test_dedup_keys_prefix_format():
    keys = extract_dedup_keys_from_text(f"ΑΔΑ: {ADA_VALID}, ΑΔΑΜ: 25PROC010000001")
    assert f"ADA:{ADA_VALID}" in keys
    assert "ADAM:25PROC010000001" in keys


def test_tender_doc_dedup_keys_from_extra_metadata():
    doc = {
        "source": "isupplies",
        "source_id": "isupplies:pagni:1",
        "title": "Διακήρυξη",
        "description": "ΑΔΑΜ: 25PROC010000001",
        "extra_metadata": {"ada": ADA_VALID},
    }
    keys = extract_dedup_keys_from_tender_doc(doc)
    assert "ADAM:25PROC010000001" in keys
    assert f"ADA:{ADA_VALID}" in keys


def test_tender_doc_prioritizes_source_id():
    doc = {
        "source": "kimdis",
        "source_id": "25PROC010000001",
        "title": "t",
        "description": "",
        "extra_metadata": {},
    }
    keys = extract_dedup_keys_from_tender_doc(doc)
    assert "ADAM:25PROC010000001" in keys


# ── Project identity keys (ίδιο έργο, διαφορετικά ΑΔΑ/ΑΔΑΜ) ────────────────

from backend.core.crawler.dedup import project_identity_keys  # noqa: E402


def test_project_key_same_full_title():
    """2 ΚΗΜΔΗΣ εγγραφές (Διακήρυξη + Προκήρυξη) ίδιου έργου → ίδιο PROJ:T."""
    base = dict(
        title="Προμήθεια εξοπλισμού ανάπτυξης υποδομών του Ηλεκτρονικού "
              "Κρατικού Πιστοποιητικού Γλωσσομάθειας",
        value=1520160.0,
        authority="ΙΝΣΤΙΤΟΥΤΟ ΤΕΧΝΟΛΟΓΙΑΣ ΥΠΟΛΟΓΙΣΤΩΝ ΚΑΙ ΕΚΔΟΣΕΩΝ ΔΙΟΦΑΝΤΟΣ",
    )
    k1 = project_identity_keys(**base)
    k2 = project_identity_keys(**base)
    assert k1 == k2
    assert any(k.startswith("PROJ:T:") for k in k1)


def test_project_key_declaration_number_across_notice_types():
    """«Διακήρυξη 108/2026» vs «Περίληψη Διακήρυξης 108/2026» → κοινό PROJ:D."""
    a = project_identity_keys(
        title="Διακήρυξη 108/2026 προμήθειας ιατροτεχνολογικού εξοπλισμού "
              "για το Γ.Ν. Ιπποκράτειο Θεσσαλονίκης",
        value=419354.84,
        authority="ΠΕΡ.ΓΕΝ. ΝΟΣΟΚΟΜΕΙΟ ΘΕΣΣΑΛΟΝΙΚΗΣ ΙΠΠΟΚΡΑΤΕΙΟ",
    )
    b = project_identity_keys(
        title="Περίληψη Διακήρυξης 108/2026 προμήθειας ιατροτεχνολογικού "
              "εξοπλισμού για το Γ.Ν. Ιπποκράτειο Θεσσαλονίκης",
        value=419354.84,
        authority="ΠΕΡ.ΓΕΝ. ΝΟΣΟΚΟΜΕΙΟ ΘΕΣΣΑΛΟΝΙΚΗΣ ΙΠΠΟΚΡΑΤΕΙΟ",
    )
    shared = set(a) & set(b)
    assert any(k.startswith("PROJ:D:108/2026|") for k in shared)
    assert any(k.startswith("PROJ:T:") for k in shared)


def test_project_keys_require_value_and_authority():
    assert project_identity_keys(
        title="Μεγάλος ειδικός τίτλος έργου άνω των σαράντα χαρακτήρων εδώ",
        value=None, authority="Φορέας") == []
    assert project_identity_keys(
        title="Μεγάλος ειδικός τίτλος έργου άνω των σαράντα χαρακτήρων εδώ",
        value=100.0, authority="") == []


def test_project_keys_different_value_not_matched():
    k1 = project_identity_keys(
        title="Παροχή υπηρεσιών συντήρησης λογισμικού εφαρμογών και υποστήριξης",
        value=100.0, authority="ΔΗΜΟΣ ΔΟΚΙΜΗΣ")
    k2 = project_identity_keys(
        title="Παροχή υπηρεσιών συντήρησης λογισμικού εφαρμογών και υποστήριξης",
        value=200.0, authority="ΔΗΜΟΣ ΔΟΚΙΜΗΣ")
    assert not (set(k1) & set(k2))


def test_project_keys_short_title_no_proj_t():
    keys = project_identity_keys(title="Διακήρυξη", value=100.0,
                                 authority="ΔΗΜΟΣ")
    assert not any(k.startswith("PROJ:T:") for k in keys)


def test_tender_doc_includes_project_keys():
    doc = {
        "source": "kimdis",
        "source_id": "26PROC019830295",
        "title": "Διακήρυξη 108/2026 προμήθειας ιατροτεχνολογικού εξοπλισμού "
                 "για το Γ.Ν. Ιπποκράτειο",
        "description": "",
        "extra_metadata": {},
        "estimated_value_eur": 419354.84,
        "authority_name": "ΠΕΡ.ΓΕΝ. ΝΟΣΟΚΟΜΕΙΟ ΘΕΣΣΑΛΟΝΙΚΗΣ ΙΠΠΟΚΡΑΤΕΙΟ",
    }
    keys = extract_dedup_keys_from_tender_doc(doc)
    assert "ADAM:26PROC019830295" in keys
    assert any(k.startswith("PROJ:") for k in keys)
