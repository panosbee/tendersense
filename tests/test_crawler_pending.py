"""Tests για το bounded crawl queue (progressive index/match)."""
from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import pytest
from bson import ObjectId

from backend.core.crawler import pending_queue
from backend.models.tender import Tender


async def _aiter(docs):
    for d in docs:
        yield d


class _Cursor:
    def __init__(self, docs: list[dict]) -> None:
        self._docs = list(docs)

    def sort(self, key: str, direction: int = 1) -> "_Cursor":
        self._docs.sort(key=lambda d: d.get(key), reverse=direction < 0)
        return self

    def limit(self, n: int) -> "_Cursor":
        self._docs = self._docs[:n]
        return self

    def __aiter__(self):
        return _aiter(self._docs)


class _Coll:
    def __init__(self) -> None:
        self.docs: list[dict] = []
        self.updates: list[tuple[dict, dict]] = []

    async def update_one(self, flt: dict, update: dict, upsert: bool = False):  # noqa: ANN001
        self.updates.append((flt, update))
        for d in self.docs:
            if all(d.get(k) == v for k, v in flt.items()):
                return SimpleNamespace(upserted_id=None)
        doc = dict(update.get("$setOnInsert", {}))
        doc.update(update.get("$set", {}))
        doc["_id"] = ObjectId()
        self.docs.append(doc)
        return SimpleNamespace(upserted_id=doc["_id"])

    def _match(self, d: dict, flt: dict) -> bool:
        if "$or" in flt:
            return any(all(d.get(k) == v for k, v in sub.items()) for sub in flt["$or"])
        return all(d.get(k) == v for k, v in flt.items())

    def find(self, flt: dict | None = None) -> _Cursor:
        flt = flt or {}
        return _Cursor([d for d in self.docs if self._match(d, flt)])

    async def count_documents(self, flt: dict) -> int:
        return len([d for d in self.docs if self._match(d, flt)])

    async def delete_many(self, flt: dict) -> None:
        ids = set(flt["_id"]["$in"])
        self.docs = [d for d in self.docs if d.get("_id") not in ids]


class _DB(dict):
    pass


@pytest.fixture()
def fake_db(monkeypatch):
    db = _DB({pending_queue.COLLECTION: _Coll(), "tenders": _Coll()})
    monkeypatch.setattr(pending_queue, "get_db", lambda: db)
    return db


@pytest.fixture()
def stub_pipeline(monkeypatch):
    calls = {"index": [], "match": []}
    indexer = types.ModuleType("backend.core.embeddings.tender_indexer")

    def fake_index(tenders):  # noqa: ANN001
        calls["index"].append(list(tenders))
        return len(list(tenders))

    indexer.index_tenders = fake_index
    matcher = types.ModuleType("backend.core.matching.service")

    async def fake_match(tenders, **_kwargs):  # noqa: ANN001
        calls["match"].append(list(tenders))
        return {"matches_persisted": len(list(tenders))}

    matcher.match_tenders = fake_match
    monkeypatch.setitem(sys.modules, "backend.core.embeddings.tender_indexer", indexer)
    monkeypatch.setitem(sys.modules, "backend.core.matching.service", matcher)
    return calls


def _tender(source_id: str, source: str = "manual") -> Tender:
    return Tender(source=source, source_id=source_id,
                  authority_name="Δήμος Δοκιμής", title=f"Έργο {source_id}")


@pytest.mark.asyncio
async def test_enqueue_dedups(fake_db) -> None:
    t = _tender("T1")
    assert await pending_queue.enqueue_tenders([t, t], op="match") == 1
    assert await pending_queue.enqueue_tenders([_tender("T1")], op="match") == 0
    assert await pending_queue.pending_count() == 1


@pytest.mark.asyncio
async def test_enqueue_match_upgrade_has_no_path_conflict(fake_db) -> None:
    await pending_queue.enqueue_tenders([_tender("T1")], op="index")
    await pending_queue.enqueue_tenders([_tender("T1")], op="match")

    _flt, update = fake_db[pending_queue.COLLECTION].updates[-1]
    assert "op" not in update["$setOnInsert"]
    assert update["$set"]["op"] == "match"


@pytest.mark.asyncio
async def test_drain_respects_budget_and_clears(fake_db, stub_pipeline) -> None:
    for sid in ("T1", "T2", "T3"):
        fake_db["tenders"].docs.append({
            "_id": ObjectId(), "source": "manual", "source_id": sid,
            "authority_name": "Δήμος", "title": sid,
        })
    await pending_queue.enqueue_tenders([_tender("T1"), _tender("T2"), _tender("T3")])

    first = await pending_queue.drain_pending(budget=2)
    assert first["processed"] == 2
    assert first["remaining"] == 1
    assert len(stub_pipeline["index"][0]) == 2
    assert sum(len(call) for call in stub_pipeline["match"]) == 2

    second = await pending_queue.drain_pending(budget=2)
    assert second["processed"] == 1
    assert second["remaining"] == 0
    assert await pending_queue.pending_count() == 0


@pytest.mark.asyncio
async def test_index_only_items_skip_matching(fake_db, stub_pipeline) -> None:
    fake_db["tenders"].docs.append({
        "_id": ObjectId(), "source": "manual", "source_id": "T9",
        "authority_name": "Δήμος", "title": "T9",
    })
    await pending_queue.enqueue_tenders([_tender("T9")], op="index")
    stats = await pending_queue.drain_pending(budget=5)
    assert stats["indexed"] == 1
    assert stub_pipeline["match"] == []


@pytest.mark.asyncio
async def test_index_phase_not_blocked_by_match_backlog(fake_db, stub_pipeline) -> None:
    """Τα φθηνά index items ΔΕΝ περιμένουν τα ακριβά LLM matches (incident!)."""
    for i in range(3):
        fake_db["tenders"].docs.append({
            "_id": ObjectId(), "source": "kimdis", "source_id": f"I{i}",
            "authority_name": "Δήμος", "title": f"I{i}",
        })
        await pending_queue.enqueue_tenders(
            [Tender(source="kimdis", source_id=f"I{i}",
                    authority_name="Δήμος", title=f"I{i}")], op="index")
    fake_db["tenders"].docs.append({
        "_id": ObjectId(), "source": "diavgeia", "source_id": "M1",
        "authority_name": "Δήμος", "title": "M1",
    })
    await pending_queue.enqueue_tenders(
        [Tender(source="diavgeia", source_id="M1",
                authority_name="Δήμος", title="M1")], op="match")

    stats = await pending_queue.drain_pending(budget=1)
    assert stats["processed"] == 4      # 3 index + 1 match — ΟΛΑ!
    assert stats["remaining"] == 0
    assert len(stub_pipeline["index"]) == 2  # index phase + match phase
    assert len(stub_pipeline["match"]) == 1


@pytest.mark.asyncio
async def test_failure_keeps_items_in_queue(fake_db, stub_pipeline, monkeypatch) -> None:
    fake_db["tenders"].docs.append({
        "_id": ObjectId(), "source": "manual", "source_id": "T1",
        "authority_name": "Δήμος", "title": "T1",
    })
    await pending_queue.enqueue_tenders([_tender("T1")])

    def broken_index(_tenders):  # noqa: ANN001
        raise RuntimeError("embed down")

    monkeypatch.setattr(
        sys.modules["backend.core.embeddings.tender_indexer"], "index_tenders", broken_index)
    stats = await pending_queue.drain_pending(budget=5)
    assert stats["processed"] == 0
    assert stats["remaining"] == 1
    assert await pending_queue.pending_count() == 1


@pytest.mark.asyncio
async def test_missing_doc_is_pruned(fake_db, stub_pipeline) -> None:
    await pending_queue.enqueue_tenders([_tender("GONE")])
    stats = await pending_queue.drain_pending(budget=5)
    assert stats["processed"] == 1
    assert stats["remaining"] == 0


@pytest.mark.asyncio
async def test_drain_deadline_stops_between_slices(fake_db, stub_pipeline) -> None:
    for i in range(200):
        sid = f"T{i}"
        fake_db["tenders"].docs.append({
            "_id": ObjectId(), "source": "manual", "source_id": sid,
            "authority_name": "Δήμος", "title": sid,
        })
        await pending_queue.enqueue_tenders([_tender(sid)])
    stats = await pending_queue.drain_pending(budget=300, deadline_sec=0)
    assert stats["processed"] == 40
    assert stats["remaining"] == 160
    rest = await pending_queue.drain_pending(budget=300)
    assert rest["processed"] == 160
    assert rest["remaining"] == 0


def test_authority_batch_rotation_with_wrap() -> None:
    from backend.core.crawler.service import _select_authority_batch

    docs = [{"_id": i} for i in range(10)]
    batch, nxt = _select_authority_batch(docs, 0, 4)
    assert [d["_id"] for d in batch] == [0, 1, 2, 3]
    assert nxt == 4
    batch, nxt = _select_authority_batch(docs, 8, 4)
    assert [d["_id"] for d in batch] == [8, 9, 0, 1]
    assert nxt == 2
    batch, nxt = _select_authority_batch(docs, 2, 50)
    assert len(batch) == 10
    assert nxt == 0
    batch, nxt = _select_authority_batch([], 0, 4)
    assert batch == [] and nxt == 0


class _RunColl:
    """Ελάχιστο fake της crawler_runs για finish_run idempotency."""

    def __init__(self, doc: dict) -> None:
        self.doc = doc

    async def find_one(self, flt: dict):
        if self.doc and flt.get("_id") == self.doc["_id"]:
            return dict(self.doc)
        return None

    async def find_one_and_update(self, flt: dict, update: dict, return_document=None):  # noqa: ANN001
        if (self.doc and flt.get("_id") == self.doc["_id"]
                and flt.get("status") == self.doc.get("status")):
            self.doc.update(update.get("$set", {}))
            return dict(self.doc)
        return None


@pytest.mark.asyncio
async def test_finish_run_closes_while_running(monkeypatch) -> None:
    from backend.db.repositories import crawler_run_repo as repo

    rid = ObjectId()
    coll = _RunColl({"_id": rid, "status": "running"})
    monkeypatch.setattr(repo, "get_db", lambda: {repo.COLLECTION: coll})
    out = await repo.finish_run(rid, stats={"discovered": 7})
    assert out["status"] == "succeeded"
    assert coll.doc["status"] == "succeeded"
    assert coll.doc["discovered"] == 7


@pytest.mark.asyncio
async def test_finish_run_never_downgrades_terminal(monkeypatch) -> None:
    """Post-processing exception (π.χ. NameError στο logging) ΔΕΝ επιτρέπεται
    να μετατρέψει succeeded run σε failed — πρώτη ολοκλήρωση κερδίζει."""
    from backend.db.repositories import crawler_run_repo as repo

    rid = ObjectId()
    coll = _RunColl({"_id": rid, "status": "succeeded"})
    monkeypatch.setattr(repo, "get_db", lambda: {repo.COLLECTION: coll})
    out = await repo.finish_run(rid, error="NameError: name 'indexed' is not defined")
    assert out["status"] == "succeeded"
    assert coll.doc["status"] == "succeeded"
    assert "error" not in coll.doc


@pytest.mark.asyncio
async def test_crawls_use_small_inline_drain(monkeypatch) -> None:
    """Η Φάση 1 (crawl) κάνει inline drain ΜΟΝΟ με το μικρό budget — το βαρύ
    σκέλος το αναλαμβάνει ο pending_drain job."""
    from backend.core.crawler import service as svc

    captured: dict = {}

    async def fake_drain(deadline_sec=None, budget=None, **_kwargs):  # noqa: ANN001
        captured["sec"] = deadline_sec
        return {"processed": 0, "indexed": 0, "matches_persisted": 0, "remaining": 0}

    class _Settings:
        crawler_inline_drain_sec = 42

    monkeypatch.setattr(pending_queue, "drain_pending", fake_drain)
    monkeypatch.setattr(svc, "get_settings", lambda: _Settings())

    out = await svc._index_and_match_changed([])
    assert captured["sec"] == 42
    assert out["matches_persisted"] == 0


@pytest.mark.asyncio
async def test_diavgeia_does_not_enqueue_match(monkeypatch) -> None:
    from backend.core.crawler import service as svc

    enqueued: list = []

    async def fake_enqueue(tenders, *, op="match"):  # noqa: ANN001
        enqueued.extend(list(tenders))
        return len(enqueued)

    async def fake_drain(deadline_sec=None, budget=None, **_kwargs):  # noqa: ANN001
        return {"processed": 0, "indexed": 0, "matches_persisted": 0,
                "remaining": 0}

    monkeypatch.setattr(pending_queue, "enqueue_tenders", fake_enqueue)
    monkeypatch.setattr(pending_queue, "drain_pending", fake_drain)

    await svc._index_and_match_changed(
        [_tender("D1", source="diavgeia")], drain_sec=0, enqueue_match=False)
    assert enqueued == []
