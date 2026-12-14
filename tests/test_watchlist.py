"""Tests — Watchlist «Ακολουθώ» (pure functions, χωρίς DB).

Καλύπτει: prepare_item validation/normalization, deterministic matching
(tenders/signals/edges), CPV prefix logic, ς/σ & accent traps, entry
builders, notification texts, serialization + sweep time helpers.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from bson import ObjectId

from backend.core.watchlist import matching as M
from backend.core.watchlist.matching import WatchlistError
from backend.core.watchlist.sweep import _as_utc, _oid_dt
from backend.db.repositories.watchlist_repo import ser

# ── prepare_item ─────────────────────────────────────────────────────────

def test_prepare_authority_normalizes_key():
    out = M.prepare_item("authority", "Δήμος Αθηναίων")
    assert out["kind"] == "authority"
    assert out["key"] == M.norm_key("Δήμος Αθηναίων")
    assert out["label"] == "Δήμος Αθηναίων"


def test_prepare_company_final_sigma_collapses():
    a = M.prepare_item("company", "ΟΤΕ Α.Ε.")
    b = M.prepare_item("company", "ΟΤΕ α.ε.")
    assert a["key"] == b["key"]  # case δεν αλλάζει το key
    # τελικό σίγμα → σ: «Τράπεζας» == «Τράπεζασ»
    assert M.norm_key("Τράπεζας") == M.norm_key("Τράπεζασ")


def test_prepare_cpv_strips_hyphen_and_check_digit():
    out = M.prepare_item("cpv", "32420000-3")
    assert out["key"] == "32420000"
    assert out["label"] == "CPV 32420000"


def test_prepare_cpv_two_digits_ok():
    assert M.prepare_item("cpv", "32")["key"] == "32"


def test_prepare_cpv_single_digit_rejected():
    with pytest.raises(WatchlistError):
        M.prepare_item("cpv", "3")


def test_prepare_invalid_kind_rejected():
    with pytest.raises(WatchlistError):
        M.prepare_item("supplier", "ΟΤΕ")


def test_prepare_blank_name_rejected():
    with pytest.raises(WatchlistError):
        M.prepare_item("authority", "   ")


def test_prepare_short_name_rejected():
    with pytest.raises(WatchlistError):
        M.prepare_item("company", "ab")


def test_prepare_label_override_and_truncation():
    out = M.prepare_item("cpv", "32420000-3", "Δίκτυα")
    assert out["label"] == "Δίκτυα"
    long_label = "x" * 500
    out2 = M.prepare_item("company", "ΟΤΕ Α.Ε.", long_label)
    assert len(out2["label"]) == M.MAX_LABEL_LEN


def test_prepare_empty_label_falls_back_to_name():
    assert M.prepare_item("authority", "Δήμος Λαμιέων", "  ")["label"] == "Δήμος Λαμιέων"


# ── matches_key ──────────────────────────────────────────────────────────

def test_matches_key_exact():
    assert M.matches_key(["δημοσ αθηναιων"], "δημοσ αθηναιων")


def test_matches_key_token_subset():
    hay = M.norm_key("Δήμος Αθηναίων Διεύθυνση Προμηθειών")
    assert M.matches_key([hay], M.norm_key("Δήμος Αθηναίων"))


def test_matches_key_word_boundary_substring():
    hay = M.norm_key("ΟΤΕ Α.Ε. — Θυγατρικές")
    assert M.matches_key([hay], "οτε")


def test_matches_key_no_partial_word():
    # «λαμια» ΔΕΝ πιάνει «λαμιασ» (word boundary, αποφυγή ψευδών)
    assert not M.matches_key(["δημοσ λαμιασ"], "λαμια")


def test_matches_key_empty_key_false():
    assert not M.matches_key(["δημοσ αθηναιων"], "")


def test_matches_key_accent_insensitive():
    assert M.matches_key([M.norm_key("ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ")], M.norm_key("δήμος αθηναίων"))


def test_matches_key_sigma_trap_consistent():
    # «Τράπεζας» (τελικό ς) → norm «τραπεζασ» — ίδιο και στις δύο πλευρές
    assert M.matches_key([M.norm_key("Τράπεζας Πειραιώς")], M.norm_key("τραπεζας"))


# ── CPV ──────────────────────────────────────────────────────────────────

def test_cpv_root_variants():
    assert M.cpv_root("32420000-3") == "32420000"
    assert M.cpv_root("32") == "32"
    assert M.cpv_root("") == ""


def test_matches_cpv_prefix():
    assert M.matches_cpv(["32420000-3"], "3242")
    assert M.matches_cpv(["32420000-3"], "32")
    assert not M.matches_cpv(["32420000-3"], "33")


def test_matches_cpv_empty_root_false():
    assert not M.matches_cpv(["32420000-3"], "")


def test_matches_cpv_none_codes_false():
    assert not M.matches_cpv(None, "32")


# ── item_matches_tender ──────────────────────────────────────────────────

TENDER = {
    "title": "Προμήθεια μεταγωγέων",
    "authority_name": "Δήμος Λαμιέων",
    "cpv_codes": ["32420000-3"],
    "source": "kimdis",
    "source_id": "25PROC001",
    "published_at": datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc),
    "deadline": datetime(2026, 4, 10, 12, 0, tzinfo=timezone.utc),
    "estimated_value_eur": 45000,
}


def test_tender_matches_authority():
    key = M.prepare_item("authority", "δήμος λαμιέων")["key"]
    assert M.item_matches_tender("authority", key, TENDER)


def test_tender_matches_cpv_prefix():
    key = M.prepare_item("cpv", "32")["key"]
    assert M.item_matches_tender("cpv", key, TENDER)


def test_tender_company_never_matches():
    assert not M.item_matches_tender("company", "οτε", TENDER)


def test_tender_wrong_authority_no_match():
    key = M.prepare_item("authority", "Δήμος Πατρέων")["key"]
    assert not M.item_matches_tender("authority", key, TENDER)


# ── item_matches_signal ──────────────────────────────────────────────────

SIGNAL = {
    "_id": ObjectId("651f1c2ab8d4e2f1a0d3c9e1"),
    "source_type": "telegram",
    "sanitized_summary": "Αναφέρεται σύμβαση με τον Δήμο Λαμιέων…",
    "linked_entities": [
        {"name": "Δήμος Λαμιέων", "kind": "authority", "afm": None, "via": "afm_join"},
        {"name": "ΟΤΕ Α.Ε.", "kind": "company", "afm": "099000000", "via": "regex"},
    ],
}


def test_signal_returns_matched_names():
    key = M.prepare_item("authority", "δήμος λαμιέων")["key"]
    matched = M.item_matches_signal("authority", key, SIGNAL)
    assert matched == ["Δήμος Λαμιέων"]


def test_signal_company_matches():
    key = M.prepare_item("company", "οτε")["key"]
    assert M.item_matches_signal("company", key, SIGNAL) == ["ΟΤΕ Α.Ε."]


def test_signal_cpv_never_matches():
    assert M.item_matches_signal("cpv", "32", SIGNAL) == []


# ── item_matches_edge ────────────────────────────────────────────────────

EDGE = {
    "_id": ObjectId("651f1c2ab8d4e2f1a0d3c9ff"),
    "src_type": "authority",
    "src_normalized": "δημοσ λαμιασ",
    "src_text": "Δήμος Λαμιέων",
    "dst_type": "company",
    "dst_normalized": "οτε α.ε.",
    "dst_text": "ΟΤΕ Α.Ε.",
    "src_canonical_name": "γενικο νοσοκομειο λαμιασ",
    "dst_canonical": None,
    "relation": "PROCURES",
    "doc_kind": "award",
    "evidence_quote": "…αναθέτει στην ΟΤΕ Α.Ε…",
    "confidence": 0.9,
    "extracted_at": datetime(2026, 3, 2, 8, 30, tzinfo=timezone.utc),
}


def test_edge_matches_both_sides():
    key_a = M.prepare_item("authority", "Δήμος Λαμιέων")["key"]
    key_c = M.prepare_item("company", "ΟΤΕ")["key"]
    assert M.item_matches_edge("authority", key_a, EDGE)
    assert M.item_matches_edge("company", key_c, EDGE)


def test_edge_matches_canonical_name():
    # Το dst_normalized είναι «λαμιασ» — ο κανονικός κανόνας πιάνει
    # και το canonical name της γενικής νοσοκομείου.
    key = M.prepare_item("authority", "Γενικό Νοσοκομείο Λαμίας")["key"]
    assert M.item_matches_edge("authority", key, EDGE)


def test_edge_cpv_never_matches():
    assert not M.item_matches_edge("cpv", "32", EDGE)


def test_edge_wrong_company_no_match():
    key = M.prepare_item("company", "Nova")["key"]
    assert not M.item_matches_edge("company", key, EDGE)


# ── Entry builders ───────────────────────────────────────────────────────

def test_tender_entry_fields_and_url():
    item = M.prepare_item("authority", "δήμος λαμιέων")
    entry = M.tender_entry(item, TENDER)
    assert entry["source"] == "tender"
    assert entry["ref_key"] == "tender:kimdis:25PROC001"
    assert entry["url"] == "/tenders/25PROC001"
    assert "Δήμος Λαμιέων" in entry["subtitle"]
    assert "λήξη 10/04/2026" in entry["subtitle"]
    assert entry["ts"] == TENDER["published_at"]
    assert entry["meta"]["value_eur"] == 45000


def test_tender_entry_excludes_duplicates_flag():
    # meta κρατά ΜΟΝΟ cpv + value — ό,τι χρειάζεται το feed UI
    entry = M.tender_entry({"kind": "cpv", "key": "32", "label": "x"}, TENDER)
    assert set(entry["meta"].keys()) == {"cpv", "value_eur"}


def test_signal_entry_ref_and_matched():
    item = M.prepare_item("authority", "δήμος λαμιέων")
    entry = M.signal_entry(item, SIGNAL, ["Δήμος Λαμιέων"])
    assert entry["ref_key"] == f"signal:{SIGNAL['_id']}"
    assert entry["source"] == "signal"
    assert "Δήμος Λαμιέων" in entry["subtitle"]
    assert entry["meta"]["matched_entities"] == ["Δήμος Λαμιέων"]


def test_signal_entry_whitespace_collapsed():
    sig = dict(SIGNAL, sanitized_summary="Switch\nCisco\u00a0x  y")
    entry = M.signal_entry({}, sig, [])
    assert entry["title"] == "Switch Cisco x y"


def test_edge_entry_title_and_meta():
    item = M.prepare_item("authority", "δήμος λαμιέων")
    entry = M.edge_entry(item, EDGE)
    assert entry["title"].startswith("PROCURES: Δήμος Λαμιέων → ΟΤΕ Α.Ε.")
    assert entry["meta"]["confidence"] == 0.9
    assert entry["meta"]["evidence_quote"]


# ── notification_texts ───────────────────────────────────────────────────

def test_notification_texts_contain_count_and_link():
    entries = [
        M.tender_entry({"kind": "authority"}, TENDER),
        M.edge_entry({}, EDGE),
    ]
    tg, subject, html = M.notification_texts(
        "Δήμος Λαμιέων", "authority", entries, "https://app.example.com/")
    assert "2 νέες κινήσεις" in tg
    assert "Δήμος Λαμιέων" in tg
    assert "https://app.example.com/watchlist" in tg
    assert "2 νέες κινήσεις" in subject
    assert "watchlist" in html


def test_notification_texts_escape_html():
    entry = M.tender_entry({}, dict(TENDER, title="<script>x</script>"))
    tg, _s, html = M.notification_texts("x", "authority", [entry], "https://a.b")
    assert "<script>" not in tg
    assert "<script>" not in html
    assert "&lt;script&gt;" in tg


# ── ser() ────────────────────────────────────────────────────────────────

def test_ser_converts_ids_and_dates():
    oid = ObjectId("651f1c2ab8d4e2f1a0d3c9e1")
    dt = datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)
    out = ser({"_id": oid, "created_at": dt, "nested": {"x": oid}, "lst": [dt, oid]})
    assert out["id"] == str(oid)
    assert out["created_at"] == dt.isoformat()
    assert out["nested"]["x"] == str(oid)
    assert out["lst"] == [dt.isoformat(), str(oid)]


def test_ser_none_passthrough():
    assert ser(None) is None


# ── sweep helpers ────────────────────────────────────────────────────────

def test_oid_dt_is_utc():
    oid = ObjectId.from_datetime(datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc))
    assert _oid_dt(oid) == datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)


def test_oid_dt_epoch_fallback_for_garbage():
    assert _oid_dt("not-an-oid").year == 1970


def test_as_utc_naive_datetime_gets_utc():
    naive = datetime(2026, 3, 1, 9, 0)
    assert _as_utc(naive).tzinfo == timezone.utc


def test_as_utc_non_datetime_epoch():
    assert _as_utc(None).year == 1970
