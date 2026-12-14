"""Tests — sanctions: parsers + matcher + engine (fake DB)."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.core.sanctions import lists as S

NOW = datetime(2026, 10, 15, tzinfo=UTC)

UN_XML = """<?xml version="1.0" encoding="UTF-8"?>
<CONSOLIDATED_LIST>
  <INDIVIDUALS>
    <INDIVIDUAL>
      <DATAID>110001</DATAID>
      <FIRST_NAME>IVAN</FIRST_NAME>
      <SECOND_NAME>SIDORENKO</SECOND_NAME>
      <UN_LIST_TYPE>UKRAINE</UN_LIST_TYPE>
      <LISTED_ON>2022-03-01</LISTED_ON>
      <ALIASES><ALIAS><QUALITY>Good</QUALITY>
        <FIRST_NAME>IVAN IVANOVICH</FIRST_NAME>
        <SECOND_NAME>SIDORENKO</SECOND_NAME></ALIAS></ALIASES>
    </INDIVIDUAL>
  </INDIVIDUALS>
  <ENTITIES>
    <ENTITY>
      <DATAID>220002</DATAID>
      <FIRST_NAME>VOLGA SHIPPING LTD</FIRST_NAME>
      <UN_LIST_TYPE>UKRAINE</UN_LIST_TYPE>
    </ENTITY>
  </ENTITIES>
</CONSOLIDATED_LIST>"""

OFAC_CSV = (
    '1,"SIDORENKO, Ivan",-0-,"UKRAINE-EO13660",-0-,-0-,-0-,-0-,-0-,-0-,-0-\n'
    '2,"VOLGA SHIPPING LTD",-1-,"UKRAINE-EO13662",-0-,-0-,-0-,-0-,-0-,-0-,-0-\n'
    '3,-0-,-0-,-0-,-0-,-0-,-0-,-0-,-0-,-0-,-0-\n')


# ── parsers ──────────────────────────────────────────────────────────────


def test_parse_un_xml():
    entries = S.parse_un_xml(UN_XML)
    assert len(entries) == 2
    ind = entries[0]
    assert ind["type"] == "individual" and ind["uid"] == "110001"
    assert ind["name"] == "IVAN SIDORENKO"
    assert ind["aliases"] == ["IVAN IVANOVICH SIDORENKO"]
    ent = entries[1]
    assert ent["type"] == "entity" and ent["name"] == "VOLGA SHIPPING LTD"


def test_parse_ofac_csv():
    entries = S.parse_ofac_csv(OFAC_CSV)
    assert len(entries) == 2
    assert entries[0]["name"] == "SIDORENKO, Ivan"
    assert entries[0]["type"] == "individual"
    assert entries[1]["type"] == "entity"
    assert entries[1]["program"] == "UKRAINE-EO13662"


# ── matcher ──────────────────────────────────────────────────────────────


def test_fold_and_tokens():
    assert S.fold("Α.Ε.Β.Ε. «ΔΕΘ»") == "α ε β ε δεθ"
    toks = S.name_tokens("VOLGA SHIPPING LTD")
    assert "ltd" not in toks and "volga" in toks and "shipping" in toks


def test_strong_match_exact_and_subset():
    assert S.strong_match("VOLGA SHIPPING LTD", "volga shipping") == "exact"
    assert S.strong_match(
        "VOLGA SHIPPING LTD", "VOLGA SHIPPING AND TRADING LTD") == "subset"
    assert S.strong_match("VOLGA", "VOLGA SHIPPING LTD") is None  # 1 token


def test_strong_match_no_false_positives():
    # νομικές μορφές ΜΟΝΕΣ δεν ταιριάζουν
    assert S.strong_match("LIMITED", "ΑΕΒΕ ΕΛΛΑΣ Ο.Ε.") is None
    # substring ΟΧΙ
    assert S.strong_match("PORT", "SUPPORT SERVICES LTD") is None
    # κοινές γενικές λέξεις
    assert S.strong_match("TRADING COMPANY", "SHIPPING COMPANY LTD") is None


def test_index_match():
    entries = S.parse_un_xml(UN_XML) + S.parse_ofac_csv(OFAC_CSV)
    idx = S.SanctionsIndex(entries)
    # exact μέσω alias/un (fold)
    m = idx.match("Volga Shipping Лтд", ["VOLGA SHIPPING LTD"])
    assert any(x["match"] == "exact" for x in m)
    # subset
    m2 = idx.match("VOLGA SHIPPING AND TRADING LTD")
    assert any(x["match"] in ("exact", "subset") for x in m2)
    # καθαρή εταιρεία — τίποτα
    assert idx.match("ΔΕΘ-HELEXPO Α.Ε.") == []


def _ent(name, typ="entity", uid="1", aliases=None):
    return {"source": "ofac", "uid": uid, "name": name,
            "aliases": aliases or [], "type": typ, "program": ""}


def test_index_precision_rules_v11():
    """Τα live FPs: AVAX(4), BAXTER(individual), INDUSTRIAL SOLUTIONS(generic)."""
    # single-token entity <5 chars → ΠΟΤΕ
    idx = S.SanctionsIndex([_ent("AVAX")])
    assert idx.match("ΑΒΑΞ Α.Ε.", ["AVAX"]) == []
    # individual με ένα token → ΠΟΤΕ
    idx2 = S.SanctionsIndex([_ent("BAXTER", typ="individual")])
    assert idx2.match("ΜΠΑΞΤΕΡ ΕΛΛΑΣ ΕΠΕ", ["BAXTER"]) == []
    # company ⊆ entry → ΠΟΤΕ (A.L.D. Management Services Inc)
    idx3 = S.SanctionsIndex([_ent("SOUTHPORT MANAGEMENT SERVICES LIMITED")])
    assert idx3.match("A.L.D. Management Services Inc",
                      ["ALD Management Services"]) == []
    # generic tokens (μη-distinctive) → ΠΟΤΕ subset
    idx4 = S.SanctionsIndex(
        [_ent("INDUSTRIAL SOLUTIONS")],
        token_freq={"industrial": 200, "solutions": 350}, distinct_max=40)
    assert idx4.match("2Μ INDUSTRIAL SOLUTIONS ΑΝΩΝΥΜΗ ΕΤΑΙΡΕΙΑΣ") == []
    # v1.3: single-token exact → ΠΟΤΕ (BAXTER/MARIA brand collisions!)
    idx5 = S.SanctionsIndex([_ent("BAXTER")], token_freq={"baxter": 1})
    assert idx5.match("ΜΠΑΞΤΕΡ ΕΛΛΑΣ ΕΠΕ", ["BAXTER"]) == []
    idx5b = S.SanctionsIndex([_ent("MARIA")], token_freq={"maria": 3})
    assert idx5b.match("MARIA") == []
    # distinctive shared token σε subset → ΕΠΙΤΡΕΠΕΤΑΙ (VOLGA!)
    idx6 = S.SanctionsIndex(
        [_ent("VOLGA SHIPPING")],
        token_freq={"volga": 2, "shipping": 300}, distinct_max=40)
    m6 = idx6.match("DELTA VOLGA SHIPPING HELLAS LTD")
    assert any(x["match"] == "subset" for x in m6)


def test_index_generic_blocklist_v12():
    """Live FPs v1.2: REAL ESTATE, CLOUD SOLUTIONS, COMPUTER SYSTEMS."""
    idx = S.SanctionsIndex([_ent("RG REAL ESTATE GMBH & CO. KG")])
    assert idx.match("GRAVIA REAL ESTATE HOLDINGS ΜΟΝΟΠΡΟΣΩΠΗ ΑΕ") == []
    assert idx.match("DOVAS – Real Estate") == []
    idx2 = S.SanctionsIndex([_ent("CLOUD SOLUTIONS LLC")])
    assert idx2.match("DO IT HELLAS CLOUD SOLUTIONS PC") == []
    idx3 = S.SanctionsIndex([_ent("L D S COMPUTER SYSTEMS TRADING LLC")])
    assert idx3.match("LEX COMPUTER SYSTEMS ΕΠΕ") == []
    idx4 = S.SanctionsIndex([_ent("T.F.M.C. THE FOOD MANAGEMENT CORPORATION LTD")])
    assert idx4.match("FOOD TRUCK MANAGEMENT ΕΕ") == []
    # το 100% generic-only subset ΔΕΝ επιτρέπεται πια
    idx5 = S.SanctionsIndex([_ent("INDUSTRIAL SOLUTIONS")])
    assert idx5.match("2Μ INDUSTRIAL SOLUTIONS ΑΝΩΝΥΜΗ ΕΤΑΙΡΕΙΑΣ") == []
    # «INFORMATICS SERVICES» generic combo → ΟΧΙ (live FP v1.2b)
    idx6 = S.SanctionsIndex([_ent("INFORMATICS SERVICES CORPORATION")])
    assert idx6.match("HEALTH INFORMATICS SERVICES IKE") == []


def test_index_greek_generics_v13():
    """Live FP: ΟΡΙΖΟΝΤΑΣ ↔ «Κέντρο Καινοτομίας και Τεχνολογίας» (IR!)."""
    idx = S.SanctionsIndex([_ent("Κέντρο Καινοτομίας και Τεχνολογίας")])
    assert idx.match(
        "ΚΕΝΤΡΟ ΕΡΕΥΝΑΣ ΤΕΧΝΟΛΟΓΙΑΣ ΚΑΙ ΚΑΙΝΟΤΟΜΙΑΣ ΟΡΙΖΟΝΤΑΣ Ε.Ε.") == []
    # NIS-style multi-token exact → ΕΠΙΤΡΕΠΕΤΑΙ (το πραγματικό TP!)
    idx2 = S.SanctionsIndex([_ent("NIS AD NOVI SAD")])
    m = idx2.match("NIS AD NOVI SAD", ["NIS"])
    assert any(x["match"] == "exact" for x in m)


def test_index_no_generic_in_subset_v14():
    """Live FP: GOLDEN LIMO ↔ alias «International Golden Services» (PRK!)."""
    idx = S.SanctionsIndex([_ent(
        "Wonbang Trading Co.",
        aliases=["International Golden Services", "Glocom"])])
    assert idx.match(
        "GOLDEN LIMO SERVICES ΜΟΝΟΠΡΟΣΩΠΗ ΙΔΙΩΤΙΚΗ ΚΕΦΑΛΑΙΟΥΧΙΚΗ ΕΤΑΙΡΕΙΑ"
    ) == []


def test_build_hit_doc_sort_and_cap():
    hits = [{"source": "ofac", "uid": str(i), "name": f"N{i}",
             "match": "subset" if i < 4 else "exact"} for i in range(8)]
    doc = S.build_hit_doc(hits, now=NOW)
    assert doc["hit"] is True and len(doc["entries"]) == 5
    assert doc["entries"][0]["match"] == "exact"


# ── engine (fake DB) ─────────────────────────────────────────────────────


class _CoCol:
    def __init__(self, docs):
        self.docs = docs
        self.updates = []

    def find(self, query=None, projection=None, **kw):
        docs = self.docs
        if query and query.get("sanctions.hit") is True:
            docs = [d for d in docs
                    if (d.get("sanctions") or {}).get("hit") is True]
        return _Cur(docs)

    async def update_one(self, query, update, upsert=False, **kw):
        self.updates.append((query, update))
        return SimpleNamespace(modified_count=1)


class _Cur:
    def __init__(self, docs):
        self._docs = list(docs)

    def __aiter__(self):
        self._it = iter(self._docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration

    def limit(self, *a, **kw):
        return self


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.updates = []
        self.deleted = []
        self.bulk_docs = []

    def find(self, query=None, projection=None, **kw):
        return _Cur(self.docs)

    async def delete_many(self, q):
        self.deleted.append(q)
        return SimpleNamespace(deleted_count=0)

    async def bulk_write(self, ops, ordered=False):
        self.bulk_docs.extend(getattr(op, "_doc", None) for op in ops)
        return SimpleNamespace(upserted_count=len(ops), modified_count=0)

    async def update_one(self, query, update, upsert=False, **kw):
        self.updates.append((query, update))
        return SimpleNamespace(upserted_id="x", modified_count=1)


class _Db(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


@pytest.mark.asyncio
async def test_engine_end_to_end_fake(monkeypatch):
    from backend.core.sanctions import engine as eng

    companies = _CoCol([
        {"_id": 1, "vat": "111", "name": "DELTA VOLGA SHIPPING LTD",
         "aliases": ["VOLGA SHIPPING LTD"]},
        {"_id": 2, "vat": "222", "name": "ΚΑΘΑΡΗ ΕΤΑΙΡΕΙΑ ΑΕ", "aliases": []},
        {"_id": 3, "vat": "333", "name": "PALIA",
         "sanctions": {"hit": True}},  # stale
    ])
    ents = _Col([
        # FISMA-style doc (EU) — πρέπει να μπει στο ENIAIO index!
        {"logical_id": "eu:1", "source": None, "subject_type": "entity",
         "programme": "EU-LIST", "names": ["NORD STREAM TURBINES"]},
    ])
    db = _Db({
        "market_companies": companies,
        "sanctions_entities": ents,
        "sanctions_state": _Col(),
    })
    monkeypatch.setattr(eng, "get_db", lambda: db)

    async def fake_fetch(sources):
        entries = S.parse_un_xml(UN_XML) + S.parse_ofac_csv(OFAC_CSV)
        return entries, {"un": 2, "ofac": 2}

    monkeypatch.setattr(eng, "_fetch_entries", fake_fetch)

    stats = await eng.refresh_market_sanctions()
    assert stats["hits"] >= 1
    assert stats["index_entities"] == 5  # 4 UN/OFAC fetched + 1 FISMA
    hit_vats = [q["vat"] for q, u in companies.updates
                if "sanctions" in u.get("$set", {})]
    assert "111" in hit_vats and "222" not in hit_vats
    # stale cleanup για το 333 (unset)
    assert any(u.get("$unset", {}).get("sanctions") == ""
               for _, u in companies.updates)
    assert stats["stale_cleared"] == 1
    # ΚΟΙΝΟ schema: τα νέα docs έχουν logical_id + names (για το FISMA flow!)
    assert any(d.get("logical_id", "").startswith("un:") for d in ents.bulk_docs)
    assert any(d.get("names") for d in ents.bulk_docs)
    assert any(d.get("name_norms") for d in ents.bulk_docs)
    # legacy cleanup query + per-source delete
    assert any(q.get("logical_id") == {"$exists": False} for q in ents.deleted)
    state_q, state_upd = db["sanctions_state"].updates[0]
    assert state_q == {"key": "state"}
    assert state_upd["$set"]["hits"] == stats["hits"]


@pytest.mark.asyncio
async def test_engine_dry_run_writes_nothing(monkeypatch):
    from backend.core.sanctions import engine as eng

    companies = _CoCol([{"vat": "111", "name": "VOLGA SHIPPING LTD"}])
    db = _Db({"market_companies": companies,
              "sanctions_entities": _Col(), "sanctions_state": _Col()})
    monkeypatch.setattr(eng, "get_db", lambda: db)

    async def fake_fetch(sources):
        return S.parse_un_xml(UN_XML), {"un": 2}

    monkeypatch.setattr(eng, "_fetch_entries", fake_fetch)
    stats = await eng.refresh_market_sanctions(dry_run=True)
    assert stats["hits"] == 1 and stats["sample_hits"][0]["company"] == (
        "VOLGA SHIPPING LTD")
    assert companies.updates == []
    assert db["sanctions_entities"].deleted == []
    assert db["sanctions_entities"].bulk_docs == []
