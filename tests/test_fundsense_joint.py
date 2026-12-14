"""Tests για Joint Project draft (pure)."""
from __future__ import annotations

from backend.core.fundsense.joint import _not_own, build_joint_draft


def _twin() -> dict:
    return {
        "declared": {"services_count": 4, "cpv_divisions": ["72", "48"],
                     "sectors": ["ai", "software"]},
        "verified": {"awards_count": 7},
    }


def _inst() -> dict:
    return {
        "name": "Πανεπιστήμιο Κρήτης", "vat": "123", "country": "GR",
        "departments": [
            {"name": "Πληροφορική",
             "keywords": ["machine learning", "cybersecurity"]},
            {"name": "Ιατρική", "keywords": ["public health"]},
        ],
    }


def test_build_joint_draft_prefills_everything() -> None:
    draft = build_joint_draft(
        company_name="Nova ICT", company_vat="170631901",
        company_country=None, twin=_twin(), institution=_inst())
    project = draft["project"]
    assert project["title"].startswith("Κοινό έργο Nova ICT")
    assert [c["role"] for c in project["consortium"]] == [
        "coordinator", "partner"]
    assert project["consortium"][1]["name"] == "Πανεπιστήμιο Κρήτης"
    assert "machine learning" in project["keywords"]
    assert "ai" in project["keywords"]
    assert project["research_fields"] == ["Πληροφορική", "Ιατρική"]
    assert "7 αναθέσεις" in project["summary"]
    assert "4 δηλωμένες" in project["summary"]
    assert "institution" not in draft["missing"]
    assert draft["prefilled"]


def test_build_joint_draft_missing_institution() -> None:
    draft = build_joint_draft(
        company_name="X", company_vat=None, company_country=None,
        twin=None, institution=None)
    assert "institution" in draft["missing"]
    assert draft["project"]["consortium"] == [
        {"name": "X", "country": None, "role": "coordinator"}]


def test_keywords_capped_and_deduped() -> None:
    inst = _inst()
    # 30 keywords → το cap των 20 ισχύει
    inst["departments"][0]["keywords"] = [f"kw{i}" for i in range(30)]
    draft = build_joint_draft(
        company_name="C", company_vat=None, company_country=None,
        twin=_twin(), institution=inst)
    assert len(draft["project"]["keywords"]) <= 20

    # «ai» υπάρχει και στα δύο (τμήμα + κλάδοι) → μία φορά, μέσα στο cap
    inst["departments"][0]["keywords"] = ["ai"] + [
        f"kw{i}" for i in range(10)]
    draft2 = build_joint_draft(
        company_name="C", company_vat=None, company_country=None,
        twin=_twin(), institution=inst)
    assert draft2["project"]["keywords"].count("ai") == 1


def test_not_own_matching() -> None:
    assert _not_own("Nova ICT", ["Nova ICT"]) is False
    assert _not_own("NOVAICT S.A.", ["Nova ICT"]) is True
    assert _not_own("Other Org", ["Nova ICT"]) is True
    assert _not_own("", ["X"]) is False
    assert _not_own("Πανεπιστήμιο Κρήτης", ["ΠΑΝΕΠΙΣΤΗΜΙΟ ΚΡΗΤΗΣ"]) is False
