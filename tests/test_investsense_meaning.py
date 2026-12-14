"""Tests: THE EYE — Meaning Engine (chains + scoring)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.investsense import meaning


class _Cur:
    def __init__(self, items):
        self._it = iter(items)

    def sort(self, *a, **k):
        return self

    def limit(self, n):
        return self

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None


class _Coll:
    def __init__(self, docs=()):
        self.docs = list(docs)

    def find(self, q=None, proj=None):
        return _Cur(self.docs)

    async def find_one(self, q=None, proj=None, sort=None):
        return None

    def aggregate(self, pipeline):
        return _Cur(self.docs)


class _Db(dict):
    def __getitem__(self, name):
        if name not in self:
            self[name] = _Coll()
        return dict.__getitem__(self, name)


async def test_project_chains_builds_links_and_gaps() -> None:
    now = datetime.now(timezone.utc)
    db = _Db({
        "invest_signals": _Coll([{
            "title": "Ένταξη έργου Χ στο ΕΣΠΑ", "mis": "5229857",
            "linked_to_project": "ops:5229857", "link_method": "identifier",
            "link_confidence": 1.0, "first_seen": now}]),
        "projects": _Coll([{
            "key": "ops:5229857", "canonical_title": "ΕΡΓΟ Χ",
            "mis_codes": ["5229857"], "ada_refs": [],
            "adam_refs": ["24AWRD0001"], "current_stage": "tendered",
            "budget_current": 5_000_000.0, "first_seen": now,
            "last_seen": now}]),
        "tenders": _Coll([{
            "title": "Διαγωνισμός Χ", "extra_metadata": {"adam": "24AWRD0001"},
            "estimated_value_eur": 4_500_000.0, "published_at": now,
            "url": "https://example.gr/x"}]),
    })
    chains = await meaning.project_chains(db)
    assert len(chains) == 1
    ch = chains[0]
    assert ch["kind"] == "project"
    assert len(ch["links"]) == 3  # signal + project + tender
    assert ch["value_eur"] == 5_000_000.0
    assert ch["gaps"]  # ανάθεση εκκρεμεί (tendered != awarded)
    assert ch["links"][2]["refs"]["adam"] == "24AWRD0001"


async def test_project_chains_no_tender_declares_gap() -> None:
    now = datetime.now(timezone.utc)
    db = _Db({
        "invest_signals": _Coll([{
            "title": "Ένταξη", "linked_to_project": "ops:1",
            "first_seen": now}]),
        "projects": _Coll([{
            "key": "ops:1", "canonical_title": "ΕΡΓΟ 1",
            "mis_codes": ["1"], "adam_refs": [], "current_stage": "approved",
            "first_seen": now, "last_seen": now}]),
        "tenders": _Coll([]),
    })
    chains = await meaning.project_chains(db)
    assert len(chains) == 1
    assert len(chains[0]["links"]) == 2
    assert any(g["expected"] == "tender" for g in chains[0]["gaps"])


def test_score_chains_orders_value_completeness_recency() -> None:
    now = datetime.now(timezone.utc)
    fresh_big = {"kind": "project", "links": [1, 2, 3, 4],
                 "value_eur": 20_000_000.0, "last_date": now}
    old_small = {"kind": "project", "links": [1, 2],
                 "value_eur": 50_000.0,
                 "last_date": now - timedelta(days=400)}
    out = meaning.score_chains([old_small, fresh_big])
    assert out[0] is fresh_big
    assert out[0]["score"] > out[1]["score"]
    assert out[0]["reasons"]


def test_format_meaning_has_icons_and_gaps() -> None:
    text = meaning._format_meaning({
        "title": "ΕΡΓΟ Χ", "score": 0.8,
        "links": [{"type": "project", "label": "ΕΡΓΟ Χ",
                   "value_eur": 5_000_000.0}],
        "gaps": [{"note": "Εκκρεμεί ανάθεση"}],
        "reasons": ["οικονομικό μέγεθος €5.000.000"],
    })
    assert "1 in a billion" in text
    assert "Εκκρεμεί ανάθεση" in text
    assert "score 0.8" in text


def test_org_profile_reads_invest_collections() -> None:
    import asyncio

    from backend.core.investsense.relevance import org_profile

    class Cursor:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    class Collection:
        def find(self, *args, **kwargs):
            return Cursor()

    class DB:
        def __init__(self):
            self.names = []

        def __getitem__(self, name):
            self.names.append(name)
            return Collection()

    db = DB()
    asyncio.run(org_profile(db, "org"))
    assert db.names == ["invest_advisory_clients", "invest_mandates"]


def test_relevance_client_afm_exact() -> None:
    from backend.core.investsense.relevance import relevance_for_chain

    chain = {"title": "ΕΡΓΟ", "value_eur": 2_000_000,
             "links": [{"type": "company", "label": "ΑΡΙΟΝΑ",
                        "refs": {"afm": "099731160"}}]}
    profile = {"clients": [{"name": "ΑΡΙΟΝΑ ΕΛΛΑΣ", "vat": "099731160"}],
               "mandates": []}
    rel = relevance_for_chain(chain, profile)
    assert rel["score"] == 1.0
    assert rel["hits"][0]["type"] == "client"


def test_relevance_mandate_sector_and_ticket() -> None:
    from backend.core.investsense.relevance import relevance_for_chain

    chain = {"title": "Data center στην Κρήτη", "value_eur": 5_000_000,
             "links": [{"type": "project", "label": "Data center Κρήτης",
                        "refs": {}}]}
    profile = {"clients": [],
               "mandates": [{"title": "DC fund", "sectors": ["data center"],
                             "ticket_min_eur": 1_000_000.0,
                             "ticket_max_eur": 10_000_000.0}]}
    rel = relevance_for_chain(chain, profile)
    assert rel["score"] == 0.7
    assert "Mandate" in rel["reasons"][0]


def test_relevance_none_when_no_match() -> None:
    from backend.core.investsense.relevance import relevance_for_chain

    chain = {"title": "Έργο νερού", "value_eur": 100,
             "links": [{"type": "project", "label": "Ύδρευση", "refs": {}}]}
    profile = {"clients": [{"name": "ΑΛΛΟΣ", "vat": "111111111"}],
               "mandates": [{"title": "DC", "sectors": ["data center"],
                             "ticket_min_eur": 1_000_000.0,
                             "ticket_max_eur": 10_000_000.0}]}
    rel = relevance_for_chain(chain, profile)
    assert rel["score"] == 0.0


def test_chain_to_mermaid_flow() -> None:
    from backend.core.investsense.meaning import chain_to_mermaid

    chain = {
        "links": [
            {"type": "funding_signal", "label": "Ένταξη €5M", "value_eur": 5e6},
            {"type": "project", "label": "ΕΡΓΟ Χ", "value_eur": None},
            {"type": "tender", "label": "Διαγωνισμός", "value_eur": None},
        ],
        "gaps": [{"expected": "award", "note": "Αναμένεται ανάθεση"}],
        "candidates": [{"name": "ΑΞΙΟΝ", "n": 3, "total_eur": 1e6,
                        "basis": "cpv:72000000"}],
        "relevance": {"hits": [{"type": "client", "label": "x"}]},
    }
    flow = chain_to_mermaid(chain)
    assert flow.startswith("flowchart LR")
    assert "💰" in flow and "🏗" in flow and "📢" in flow
    assert "-->" in flow
    assert "-.->" in flow          # gaps/candidates = διακεκομμένα
    assert "classDef hot" in flow  # relevance highlight


def test_score_prioritizes_relevance() -> None:
    now = datetime.now(timezone.utc)
    personal = {"kind": "project", "links": [1, 2, 3], "value_eur": 1_000_000.0,
                "last_date": now,
                "relevance": {"score": 1.0, "reasons": ["Ο πελάτης σου"]}}
    generic_big = {"kind": "project", "links": [1, 2, 3, 4],
                   "value_eur": 100_000_000.0, "last_date": now}
    out = meaning.score_chains([generic_big, personal])
    assert out[0] is personal
    assert any("ΓΙΑ ΣΕΝΑ" in r for r in personal["reasons"])
