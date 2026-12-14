"""Tests για INTEL WATCH (pure functions + profile drafting helpers)."""
from __future__ import annotations

import asyncio

from fastapi import HTTPException

from backend.api import intel_watch as intel_api
from backend.core.investsense import intel_watch


def test_fold_removes_accents_and_case():
    assert intel_watch._fold("ΨΗΦΙΑΚΕΣ ΤΑΥΤΟΤΗΤΕΣ") == "ψηφιακες ταυτοτητες"
    assert intel_watch._fold("Ταυτότητα") == "ταυτοτητα"


def test_clean_keywords_filters_short_and_dupes():
    out = intel_watch._clean_keywords(
        ["ab", "ΓΕΚ ΤΕΡΝΑ", "γεκ τερνα", "Idemia", "  ", "ΟΤΕ"])
    assert out == ["ΓΕΚ ΤΕΡΝΑ", "Idemia", "ΟΤΕ"]


def test_clean_keywords_caps_max():
    out = intel_watch._clean_keywords([f"keyword{i}" for i in range(60)])
    assert len(out) == intel_watch.MAX_KEYWORDS


def test_clean_entities_dedup_and_normalize():
    out = intel_watch._clean_entities([
        {"name": "ΑΚΤΩΡ ΑΤΕ", "afm": "094-123-456", "role": "competitor"},
        {"name": "ακτωρ ατε", "afm": "094123456"},
        "ΓΕΚ ΤΕΡΝΑ",
        {"name": ""},
        "ab",
    ])
    assert out == [
        {"name": "ΑΚΤΩΡ ΑΤΕ", "afm": "094123456", "role": "competitor"},
        {"name": "ΓΕΚ ΤΕΡΝΑ", "afm": None, "role": None},
    ]


def test_clean_sources_only_catalog():
    out = intel_watch._clean_sources(
        ["telegram", "RSS", "unknown", "telegram", "paste"])
    assert out == ["telegram", "rss", "paste"]
    assert set(out) <= intel_watch._SOURCE_KEYS


def test_entity_hits_by_afm_and_name():
    entities = [
        {"name": "ΑΚΤΩΡ", "afm": "094123456"},
        {"name": "ΓΕΚ ΤΕΡΝΑ", "afm": None},
    ]
    linked = [
        {"name": "AKTOR ATE", "afm": "094123456", "kind": "company"},
        {"name": "ΓΕΚ ΤΕΡΝΑ Α.Ε.", "afm": "", "kind": "company"},
        {"name": "ΑΛΛΗ ΕΤΑΙΡΕΙΑ", "afm": "999999999"},
    ]
    hits = intel_watch._entity_hits(linked, entities)
    assert "ΑΚΤΩΡ" in hits
    assert "ΓΕΚ ΤΕΡΝΑ" in hits
    assert len(hits) == 2


def test_strip_json_obj_handles_fences():
    raw = '```json\n{"name": "x", "keywords": []}\n```'
    assert intel_watch._strip_json_obj(raw) == '{"name": "x", "keywords": []}'


def test_clamp_draft_bounds_and_defaults():
    d = intel_watch._clamp_draft({
        "name": "  ΒΟΑΚ  ",
        "intent": "οδικά έργα",
        "keywords": ["ΒΟΑΚ", "aktΩr", "αβ"],
        "entities": [{"name": "AKTOR", "afm": None}],
        "exclusions": ["akt"],
        "sources": ["telegram", "nope"],
        "min_credibility": 5,
    })
    assert d["name"] == "ΒΟΑΚ"
    assert d["keywords"] == ["ΒΟΑΚ", "aktΩr"]
    assert d["entities"] == [{"name": "AKTOR", "afm": None, "role": None}]
    assert d["sources"] == ["telegram"]
    assert d["min_credibility"] == 0.8

def test_url_from_text_prefers_anchor_and_has_bare_fallback():
    assert intel_watch._url_from_text(
        'text <a href="https://example.test/a">source</a>') == "https://example.test/a"
    assert intel_watch._url_from_text(
        "source https://example.test/b more") == "https://example.test/b"
    assert intel_watch._url_from_text("no link") is None


def test_serialize_backfills_url_for_old_hits():
    row = intel_watch._serialize({
        "_id": "hit1",
        "text": '[RSS:news] <a href="https://example.test/story">story</a>',
    })
    assert row["url"] == "https://example.test/story"


def test_org_id_does_not_fallback_without_org(monkeypatch):
    class Request:
        headers = {}

    async def no_org(host, user_id):
        return None

    monkeypatch.setattr('backend.core.tenancy.resolve_org_for_user', no_org)
    try:
        asyncio.run(intel_api._org_id(Request(), type('U', (), {'id': 'u'})()))
    except HTTPException as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError('expected HTTPException')
