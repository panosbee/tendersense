"""Tests — Target Radar: growth + scoring + FDI bridge (καθαρά)."""
from __future__ import annotations

from backend.core.market_graph.companies import growth_pct
from backend.core.market_graph.radar import fdi_flag, score_target


# ── growth_pct ───────────────────────────────────────────────────────────


def test_growth_pct_basic():
    assert growth_pct(150.0, 100.0) == 50.0
    assert growth_pct(100.0, 200.0) == -50.0
    assert growth_pct(100.0, 0.0) is None
    assert growth_pct(0.0, 0.0) is None
    assert growth_pct(33.33, 100.0) == -66.7


# ── fdi_flag (γέφυρα με τους πίνακες του ν.5202/2025) ────────────────────


def test_fdi_flag_sensitive_and_critical():
    assert fdi_flag("ενέργεια")["level"] == "sensitive"
    assert fdi_flag("Υπηρεσίες μεταφορών")["level"] == "sensitive"
    crit = fdi_flag("Συστήματα κυβερνοασφάλειας")
    assert crit["level"] == "critical"
    assert "κυβερνο" in crit["label"]


def test_fdi_flag_no_match():
    assert fdi_flag("Είδη κιγκαλερίας") is None
    assert fdi_flag("") is None
    assert fdi_flag(None) is None


def test_fdi_no_false_positive_exoplismos():
    # «εξοπλισμός» ΔΕΝ είναι «όπλα» (word boundary fix!)
    r = fdi_flag("Μηχανήματα γραφείου και υπολογιστές, εξοπλισμός")
    assert r is None or r["level"] != "critical", r


def test_fdi_no_false_positive_support():
    # «support» δεν είναι λιμάνι
    assert fdi_flag("Υπηρεσίες support") is None


# ── score_target ─────────────────────────────────────────────────────────


def _company(**over):
    base = {"growth_pct": None, "decayed_eur": 0.0, "n_orgs": 0,
            "n_suspect": 0, "cpv2_name": None}
    base.update(over)
    return base


def test_score_target_growth_tiers():
    assert score_target(_company(growth_pct=80))["score"] == 30.0
    assert score_target(_company(growth_pct=25))["score"] == 18.0
    assert score_target(_company(growth_pct=5))["score"] == 6.0
    assert score_target(_company(growth_pct=-30))["score"] == -12.0


def test_score_target_size_and_orgs():
    s = score_target(_company(decayed_eur=6_000_000, n_orgs=6))
    assert s["score"] == 30.0  # 20 + 10
    labels = [f["label"] for f in s["factors"]]
    assert any("≥5 εκ" in label for label in labels)
    assert any("Πολλοί φορείς" in label for label in labels)


def test_score_target_espa_and_suspect():
    s = score_target(_company(espa=True, n_suspect=1), espa=True)
    # espa=True διπλό: score_target(espa=True) + n_suspect -5
    assert s["score"] == 7.0
    labels = [f["label"] for f in s["factors"]]
    assert any("ΕΣΠΑ" in label for label in labels)
    assert any("ύποπτα" in label for label in labels)


def test_score_target_fdi_factor_label():
    s = score_target(_company(cpv2_name="Υπηρεσίες πληροφορικής"))
    labels = [f["label"] for f in s["factors"]]
    assert any("Ευαίσθητος τομέας (FDI)" in label for label in labels)

    c = score_target(_company(cpv2_name="όπλα και πυρομαχικά"))
    labels = [f["label"] for f in c["factors"]]
    assert any("Ιδιαίτερα ευαίσθητος (FDI)" in label for label in labels)


def test_score_target_empty():
    assert score_target(_company())["score"] == 0.0
