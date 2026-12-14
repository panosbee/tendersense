"""Tests για τον LLM authority resolver (pure + mocked)."""
from __future__ import annotations

import asyncio

import pytest

from backend.core.authority import resolver


def test_fold_normalizes_accents_spaces_case():
    assert resolver.fold("Δήμος Αθηναίων") == "δημοςαθηναιων"
    assert resolver.fold("ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ") == "δημοςαθηναιων"
    assert resolver.fold("  ΠΕΡ.ΓΕΝ.  ΝΟΣΟΚΟΜΕΙΟ ") == \
        "περ.γεν.νοσοκομειο"


def test_norm_strips_punctuation():
    assert resolver._norm("ΠΕΡ.ΓΕΝ. ΝΟΣΟΚΟΜΕΙΟ") == "περγεννοσοκομειο"


def test_tokens_keep_spaces():
    toks = resolver._tokens("ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΧΕΠΑ")
    assert "αχεπα" in toks
    assert "νοσοκομειο" in toks


def test_similarity_high_for_variants():
    a = resolver._norm("ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ")
    b = resolver._norm("δημοςαθηναιων")
    assert resolver._sim(a, b) > 0.9


def test_recall_strong_token_for_acronym():
    universe = {"ΑΧΕΠΑ", "περιφερειακογενικονοσοκομειοαθηνων"}
    cands = asyncio.run(
        resolver._recall("ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΧΕΠΑ",
                         universe))
    names = [a for _, a in cands]
    assert "ΑΧΕΠΑ" in names


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: dict = {}

    async def find_one(self, q):
        return self.docs.get(q.get("_id"))

    async def update_one(self, q, update, upsert=False):
        self.docs[q["_id"]] = dict(update.get("$set") or {})


class _FakeDB:
    def __init__(self) -> None:
        self.coll = _FakeCollection()

    def __getitem__(self, name):
        return self.coll


def test_resolve_exact_match_without_llm(monkeypatch):
    db = _FakeDB()
    monkeypatch.setattr(resolver, "get_db", lambda: db)

    async def fake_universe():
        return {"δημοςαθηναιων"}

    monkeypatch.setattr(resolver, "_load_universe", fake_universe)
    called = {"llm": False}

    async def fake_llm(*args, **kwargs):
        called["llm"] = True
        return []

    monkeypatch.setattr(resolver, "_llm_verify", fake_llm)
    out = asyncio.run(resolver.resolve_authority_variants("Δήμος Αθηναίων"))
    assert out == ["δημοςαθηναιων"]
    assert not called["llm"]


def test_resolve_uses_llm_and_caches(monkeypatch):
    db = _FakeDB()
    monkeypatch.setattr(resolver, "get_db", lambda: db)

    async def fake_universe():
        return {"περιφερειακογενικονοσοκομειοαθηνωνγεννηματασ"}

    monkeypatch.setattr(resolver, "_load_universe", fake_universe)
    calls = {"n": 0}

    async def fake_llm(query, cands):
        calls["n"] += 1
        return [cands[0][1]]

    monkeypatch.setattr(resolver, "_llm_verify", fake_llm)
    q = "ΠΕΡ.ΓΕΝ. ΝΟΣΟΚΟΜΕΙΟ ΑΘΗΝΩΝ Γ. ΓΕΝΝΗΜΑΤΑΣ"
    first = asyncio.run(resolver.resolve_authority_variants(q))
    assert first == ["περιφερειακογενικονοσοκομειοαθηνωνγεννηματασ"]
    # Δεύτερη κλήση → cache (όχι νέο LLM)
    second = asyncio.run(resolver.resolve_authority_variants(q))
    assert second == first
    assert calls["n"] == 1


def test_resolve_falls_back_when_no_candidates(monkeypatch):
    db = _FakeDB()
    monkeypatch.setattr(resolver, "get_db", lambda: db)

    async def fake_universe():
        return {"ασχετοονομα"}

    monkeypatch.setattr(resolver, "_load_universe", fake_universe)
    out = asyncio.run(resolver.resolve_authority_variants("ΤΕΛΕΙΩΣ ΑΛΛΟ"))
    assert out == []
