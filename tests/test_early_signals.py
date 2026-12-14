"""Tests: early signals ranking and domain scoping (pure functions)."""
from __future__ import annotations

from backend.core.ai.domain_scope import DomainScope
from backend.core.investsense.early import rank_signals, signal_in_scope


def test_relevance_first():
    signals = [
        {"title": "Έξυπνες γέφυρες", "stage": "announced", "budget_eur": 1000},
        {"title": "Προμήθεια εκτυπωτών γραφείου", "stage": "announced",
         "budget_eur": 50},
    ]
    vocab = {"εκτυπωτ"}
    out = rank_signals(signals, vocab)
    assert out[0]["title"] == "Προμήθεια εκτυπωτών γραφείου"
    assert out[0]["relevance_score"] == 1
    assert out[0]["matched_terms"] == ["εκτυπωτ"]


def test_stopwords_do_not_count_as_relevance():
    signals = [{"title": "Επενδύσεις για και της που", "stage": "tender"}]
    vocab = {"για", "και", "της", "που", "εκτυπωτ"}
    out = rank_signals(signals, vocab)
    assert out == []


def test_stage_breaks_tie():
    signals = [
        {"title": "A έργο", "stage": "announced"},
        {"title": "B έργο", "stage": "tender"},
        {"title": "C έργο", "stage": "market_testing"},
    ]
    out = rank_signals(signals, set())
    assert [s["title"] for s in out] == ["B έργο", "C έργο", "A έργο"]


def test_budget_breaks_tie():
    signals = [
        {"title": "Μικρό", "stage": "tender", "budget_eur": 100},
        {"title": "Μεγάλο", "stage": "tender", "budget_eur": 2_000_000},
    ]
    out = rank_signals(signals, set())
    assert out[0]["title"] == "Μεγάλο"


def test_limit_and_shape():
    signals = [{"title": f"έργο {i}", "stage": "tender"} for i in range(30)]
    out = rank_signals(signals, set(), limit=5)
    assert len(out) == 5
    assert set(out[0]) >= {"title", "stage", "budget_eur", "authority",
                           "source_url", "matched_terms", "relevance_score",
                           "contractors"}


def test_contractors_included():
    signals = [{"title": "Ανάπτυξη δικτύου", "stage": "awarded",
                "contractors": ["SPACE HELLAS ΑΕ", "INTRACOM"]}]
    out = rank_signals(signals, set())
    assert out[0]["contractors"] == ["SPACE HELLAS ΑΕ", "INTRACOM"]


def test_unknown_stage_last():
    signals = [
        {"title": "X", "stage": "closed"},
        {"title": "Y", "stage": "planning"},
    ]
    out = rank_signals(signals, set())
    assert out[0]["title"] == "Y"


def _scope(roots: set[str], *, ict: bool) -> DomainScope:
    return DomainScope(user_id="test", roots=roots, is_ict=ict)


def test_scope_filters_foreign_environmental_signal():
    scope = _scope({"30", "32", "48", "72"}, ict=True)
    signal = {
        "title": "Νέα ΑΕΠΟ Αιολικός Σταθμός Παραγωγής Ηλεκτρικής Ενέργειας",
        "authority": "Τμήμα Περιβάλλοντος",
    }
    assert signal_in_scope(signal, scope) is False


def test_scope_filters_ma_signal():
    scope = _scope({"30", "32", "48", "72"}, ict=True)
    signal = {
        "title": "Απόκτηση ελέγχου εταιρείας λογισμικού",
        "signal_type": "ma",
    }
    assert signal_in_scope(signal, scope) is False


def test_scope_filters_environmental_network_only_signal():
    scope = _scope({"30", "32", "48", "72"}, ict=True)
    signal = {
        "title": "Ανανέωση ΑΕΠΟ για έργα δικτύων και τεχνικών υποδομών",
        "authority": "Τμήμα Περιβάλλοντος",
    }
    assert signal_in_scope(signal, scope) is False


def test_scope_keeps_ict_hardware_signal():
    scope = _scope({"30", "32", "48", "72"}, ict=True)
    signal = {
        "title": "Προμήθεια οθονών, εκτυπωτών και περιφερειακών Η/Υ",
        "authority": "Δήμος Αθηναίων",
    }
    assert signal_in_scope(signal, scope) is True


def test_scope_keeps_cross_domain_ict_signal():
    scope = _scope({"30", "32", "48", "72"}, ict=True)
    signal = {
        "title": "Αναβάθμιση νοσοκομειακού πληροφοριακού συστήματος",
        "authority": "Γενικό Νοσοκομείο",
    }
    assert signal_in_scope(signal, scope) is True


def test_scope_keeps_ict_software_signal():
    scope = _scope({"30", "32", "48", "72"}, ict=True)
    signal = {
        "title": "Ανανέωση αδειών και υποστήριξη SAP",
        "authority": "Υπουργείο",
    }
    assert signal_in_scope(signal, scope) is True


def test_scope_without_profile_keeps_signal():
    assert signal_in_scope({"title": "Οτιδήποτε"}, None) is True


def test_rank_drops_zero_relevance_when_vocab_exists():
    signals = [
        {"title": "Αιολικό πάρκο", "stage": "announced"},
        {"title": "Προμήθεια εκτυπωτών", "stage": "announced"},
    ]
    out = rank_signals(signals, {"εκτυπωτ"})
    assert [s["title"] for s in out] == ["Προμήθεια εκτυπωτών"]
