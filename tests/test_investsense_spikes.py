"""Tests: Spike detection (pure — tokenize/stem + hot compute)."""
from __future__ import annotations

from backend.core.investsense.spikes import (MIN_SPIKE_COUNT, compute_spikes,
                                             tokenize)


def test_tokenize_greek_accents_normalized() -> None:
    a = tokenize("Ενέργεια και Ανάπτυξη στην Ελλάδα")
    b = tokenize("ενεργεια αναπτυξη ελλαδα")
    assert a == b
    assert "ενεργεια" in a
    assert "ελλαδα" not in a  # stopword!


def test_tokenize_compound_and_stem() -> None:
    toks = tokenize("Νέα κέντρα δεδομένων στην Κρήτη")
    assert "κεντρα δεδομενων" in toks  # compound!
    assert "νεα" not in toks  # stopword
    assert "κρητ" in toks  # stem-lite (κρητη -> κρητ)


def test_tokenize_admin_noise_stemmed() -> None:
    toks = tokenize("Πρόγραμμα ενίσχυσης της επιχείρησης")
    assert not any(tok.startswith("ενισχ") for tok in toks)
    assert not any(tok.startswith("επιχειρ") for tok in toks)


def test_tokenize_min_length() -> None:
    toks = tokenize("ΔΕΗ και ΟΤΕ και ΔΕΔΔΗΕ")
    assert "δεδδηε" in toks
    assert "δεη" not in toks  # 3 chars — φιλτράρεται


def test_compute_spikes_hot_rule() -> None:
    counts7 = {"δεδδηε": 6, "κρητ": 2, "θορυβ": 5}
    counts90 = {"δεδδηε": 6, "κρητ": 20, "θορυβ": 80}
    sources = {"δεδδηε": 3, "κρητ": 2, "θορυβ": 2}
    out = compute_spikes(counts7, counts90, sources)
    terms = [s["term"] for s in out]
    assert "δεδδηε" in terms      # 6 count + 3 πηγές -> hot!
    assert "θορυβ" in terms       # 5 count + 2 πηγές -> hot
    assert "κρητ" not in terms    # κάτω από MIN count


def test_compute_spikes_source_requirement() -> None:
    out = compute_spikes({"καλωδι": 10}, {"καλωδι": 0}, {"καλωδι": 1})
    assert out == []  # 1 πηγή — όχι hot!


def test_compute_spikes_heat_sorted() -> None:
    out = compute_spikes({"αααα": 3, "ββββ": 10}, {}, {"αααα": 2, "ββββ": 3})
    assert len(out) == 1
    assert out[0]["term"] == "ββββ"
    assert MIN_SPIKE_COUNT == 5


def test_parse_themes_valid() -> None:
    from backend.core.investsense.spikes import _parse_themes

    txt = '{"themes": [{"title": "Υδρογόνο", "category": "Ενέργεια & ΑΠΕ",' \
          ' "heat": "high", "why": "3 έργα", "evidence": ["Έργο παραγωγής"]},' \
          ' {"title": "DC", "category": "Άγνωστη", "heat": "weird"}]}'
    out = _parse_themes(txt)
    assert len(out) == 2
    assert out[0]["category"] == "Ενέργεια & ΑΠΕ"
    assert out[0]["heat"] == "high"
    assert out[1]["category"] == "Άλλο"  # invalid → Άλλο
    assert out[1]["heat"] == "medium"    # invalid → medium


def test_parse_themes_garbage_and_caps() -> None:
    from backend.core.investsense.spikes import _parse_themes

    assert _parse_themes("no json here") == []
    assert _parse_themes("") == []
    many = '{"themes": [' + ",".join(
        '{"title": "t%d"}' % i for i in range(20)) + ']}'
    assert len(_parse_themes(many)) <= 8  # cap!


def test_parse_themes_truncated_json_recovery() -> None:
    from backend.core.investsense.spikes import _parse_themes

    # JSON ΚΟΜΜΕΝΟ στη μέση (ό,τι έγινε με max_tokens!) — σώζει τα ολοκληρωμένα!
    truncated = ('{"themes": [{"title": "Data Centers", "category": '
                 '"Data Centers / Ψηφιακός Μετασχηματισμός", "heat": "high", '
                 '"why": "Αττική", "evidence": ["α", "β"]}, {"title": "Υδρογόνο", '
                 '"category": "Ενέργεια & ΑΠΕ", "heat": "high", "why": "3 έργα"')
    out = _parse_themes(truncated)
    assert len(out) == 2  # και τα 2 σώθηκαν!
    assert out[0]["title"] == "Data Centers"
    assert out[1]["title"] == "Υδρογόνο"
