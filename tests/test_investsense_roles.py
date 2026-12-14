"""Configurable Roles v1 — pure tests."""

from backend.core.investsense.roles import (BUSINESS_ROLES, is_business_role,
                                            nav_sections_for, role_addendum,
                                            role_labels)


def test_five_business_roles():
    assert len(BUSINESS_ROLES) == 5
    for code in ("executive", "commercial", "bid", "technical", "analyst"):
        assert code in BUSINESS_ROLES


def test_no_role_means_all():
    assert nav_sections_for(None) is None
    assert role_addendum(None) is None
    assert not is_business_role(None)
    assert not is_business_role("owner")


def test_sections_labels_match_nav():
    for code in ("executive", "commercial", "bid", "technical"):
        secs = nav_sections_for(code)
        assert secs and "Pipeline" in secs  # όλοι βλέπουν αγορά
    assert "Σήμερα" in nav_sections_for("bid")  # προθεσμίες!
    assert "Workspaces" in nav_sections_for("bid")
    assert "Company Knowledge" in nav_sections_for("technical")
    assert "Workspaces" not in nav_sections_for("executive")  # no draft noise
    assert nav_sections_for("analyst") is None  # όλα!


def test_addendums_mention_role():
    for code in BUSINESS_ROLES:
        txt = role_addendum(code)
        assert txt and BUSINESS_ROLES[code]["label"] in txt


def test_role_labels_config():
    labels = role_labels()
    assert labels["executive"] == "Executive"
    assert set(labels) == set(BUSINESS_ROLES)
