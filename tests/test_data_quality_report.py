"""Tests — data_quality/report (deterministic findings + LLM αφήγηση)."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.core.data_quality import report as dq

# ── fakes ────────────────────────────────────────────────────────────────


class _Cur:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, *a, **kw):
        return self

    def limit(self, *a, **kw):
        return self

    async def to_list(self, length=None):
        return list(self._docs)


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.upserts = []

    def find(self, query=None, projection=None, **kw):
        return _Cur(self.docs)

    async def find_one(self, query, projection=None, **kw):
        for d in self.docs:
            if all(d.get(k) == v for k, v in query.items()):
                return dict(d)
        return None

    async def count_documents(self, query=None, **kw):
        return len(self.docs)

    async def estimated_document_count(self):
        return len(self.docs)

    async def update_one(self, query, update, upsert=False, **kw):
        self.upserts.append((query, update))
        return SimpleNamespace(upserted_id="x", modified_count=1)


class _Db(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


FLAGGED_DOC = {
    "adam": "25SYMV018288827",
    "title": "ΣΥΜΒΑΣΗ απευθείας ανάθεσης",
    "organization_name": "ΥΠΟΥΡΓΕΙΟ ΠΕΡΙΒΑΛΛΟΝΤΟΣ ΚΑΙ ΕΝΕΡΓΕΙΑΣ",
    "contractors": [{"name": "ΦΥΤΟΤΕΧΝΙΚΗ ΑΧΑΙΑΣ"}],
    "total_cost_without_vat": 111_111_111_111,
    "contract_budget": 25931.38,
    "value_note": "⚠️ note",
}


def _setup(monkeypatch, *, flagged=None, companies=5, edges=5,
           cached=None, narr=None):
    db = _Db({
        "kimdis_contracts": _Col(flagged or []),
        "market_companies": _Col([{}] * companies),
        "market_graph_edges": _Col([{}] * edges),
        "data_quality_reports": _Col([cached] if cached else []),
    })
    monkeypatch.setattr(dq, "get_db", lambda: db)
    return db


# ── build_findings ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_build_findings_shape(monkeypatch):
    db = _setup(monkeypatch, flagged=[FLAGGED_DOC])
    f = await dq.build_findings(db)
    am = f["amounts"]
    assert am["n_contracts"] == 1
    c = am["contracts"][0]
    assert c["adam"] == "25SYMV018288827"
    assert c["value_text"] == "111.111.111.111 €"
    assert c["display_text"] == "25.931 €"
    assert c["kind"] == "placeholder"
    assert c["contractors"] == "ΦΥΤΟΤΕΧΝΙΚΗ ΑΧΑΙΑΣ"
    assert am["graph_companies"] == 5 and am["graph_edges"] == 5
    assert f["totals"]["contracts_scanned"] == 1


def test_summary_line_deterministic():
    f = {"amounts": {"n_contracts": 5}, "totals": {"contracts_scanned": 606510}}
    s = dq.summary_line(f)
    assert "5 συμβάσεις με λανθασμένο ποσό" in s
    assert "606.510" in s
    assert "⚠️" in s

    f0 = {"amounts": {"n_contracts": 0}, "totals": {"contracts_scanned": 606510}}
    s0 = dq.summary_line(f0)
    assert s0.startswith("✅")
    assert "606.510" in s0


# ── narrate (fake LLM) ───────────────────────────────────────────────────


class _LLM:
    def __init__(self, content="Εξήγηση.", calls=None):
        self._calls = calls if calls is not None else []

        async def create(**kw):
            self._calls.append(kw)
            return SimpleNamespace(
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10),
                choices=[SimpleNamespace(
                    message=SimpleNamespace(content=content))])

        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))


@pytest.mark.asyncio
async def test_narrate_prompt_contains_facts(monkeypatch):
    calls: list = []
    import backend.core.ai.llm_client as llm

    monkeypatch.setattr(llm, "get_llm_client", lambda: _LLM(calls=calls))
    monkeypatch.setattr(llm, "estimate_cost_eur", lambda *a, **k: 0.001)
    monkeypatch.setattr("backend.config.get_settings",
                        lambda: SimpleNamespace(llm_model_chat="m"))

    f = {"amounts": {"n_contracts": 1,
                     "contracts": [{"adam": "X1",
                                    "value_text": "111.111.111.111 €",
                                    "display_text": "25.931 €",
                                    "organization": "ΥΠΟΥΡΓΕΙΟ",
                                    "kind": "placeholder"}],
                     "graph_companies": 5, "graph_edges": 5},
         "totals": {"contracts_scanned": 100}}
    text, cost = await dq.narrate(f)
    assert text == "Εξήγηση."
    assert cost == 0.001
    user_msg = calls[0]["messages"][1]["content"]
    assert "111.111.111.111 €" in user_msg
    assert "ΜΗΝ εφεύρεις" in user_msg
    assert calls[0]["messages"][0]["content"] == dq._SYSTEM_PROMPT


@pytest.mark.asyncio
async def test_narrate_fail_safe(monkeypatch):
    import backend.core.ai.llm_client as llm

    def boom():
        raise RuntimeError("LLM down")

    monkeypatch.setattr(llm, "get_llm_client", boom)
    text, cost = await dq.narrate({"amounts": {}, "totals": {}})
    assert text is None and cost == 0.0


# ── get_report (cache + no-LLM when empty) ───────────────────────────────


@pytest.mark.asyncio
async def test_get_report_no_findings_skips_llm(monkeypatch):
    _setup(monkeypatch, flagged=[])

    async def _zero_cov(db):
        return {k: 0 for k in (
            "tenders", "contracts", "payments", "awards",
            "awards_with_afm", "market_companies", "awards_companies",
            "financials", "listed", "participants", "graph_edges",
            "pending_backlog")}

    async def _no_fresh(db):
        return {}

    monkeypatch.setattr(dq, "_coverage", _zero_cov)
    monkeypatch.setattr(dq, "_freshness", _no_fresh)
    called = []
    monkeypatch.setattr(dq, "narrate",
                        lambda f: called.append(1))
    r = await dq.get_report()
    assert r["available"] is False
    assert r["narration"] is None
    assert called == []


@pytest.mark.asyncio
async def test_get_report_caches_daily(monkeypatch):
    db = _setup(monkeypatch, flagged=[FLAGGED_DOC])

    async def fake_narrate(findings):
        return "Η πηγή εξέδωσε λανθασμένο ποσό.", 0.002

    monkeypatch.setattr(dq, "narrate", fake_narrate)
    r = await dq.get_report()
    assert r["available"] is True
    assert r["narration"] == "Η πηγή εξέδωσε λανθασμένο ποσό."
    assert r["cached"] is False
    q, upd = db["data_quality_reports"].upserts[0]
    assert "day" in q and upd["$set"]["narration"].startswith("Η πηγή")

    # 2η κλήση → από cache, χωρίς νέα εγγραφή
    db["data_quality_reports"].docs.append(
        {"day": q["day"], "schema_version": dq.REPORT_VERSION,
         "narration": "cached text",
         "summary_line": "cached", "findings": {"amounts": {}}})
    r2 = await dq.get_report()
    assert r2["cached"] is True
    assert r2["narration"] == "cached text"
    # Μόνο η αφήγηση είναι cached — τα findings/freshness είναι πάντα fresh.
    assert r2["findings"]["amounts"]["n_contracts"] == 1
    assert "generated_at" in r2 and "as_of" in r2
    assert len(db["data_quality_reports"].upserts) == 1


@pytest.mark.asyncio
async def test_get_report_uncached_when_llm_fails(monkeypatch):
    db = _setup(monkeypatch, flagged=[FLAGGED_DOC])

    async def fail_narrate(findings):
        return None, 0.0

    monkeypatch.setattr(dq, "narrate", fail_narrate)
    r = await dq.get_report()
    assert r["available"] is True
    assert r["narration"] is None
    assert db["data_quality_reports"].upserts == []  # ποτέ cache χωρίς αφήγηση
    assert r["summary_line"].startswith("⚠️")


def test_day_key():
    assert dq._day_key(datetime(2026, 10, 15, tzinfo=UTC)) == "2026-10-15"


class _AggCursor:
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


class _AggCol:
    def __init__(self, latest, successes):
        self.latest = latest
        self.successes = successes

    def aggregate(self, pipeline):
        # 2nd pipeline = successes (has status match); 1st = latest attempts.
        docs = self.latest
        if any("status" in stage.get("$match", {}) for stage in pipeline):
            docs = self.successes
        return _AggCursor([{"_id": d["_id"], "doc": d} for d in docs])


@pytest.mark.asyncio
async def test_freshness_exposes_latest_failure(monkeypatch):
    now = datetime.now(UTC)
    db = _Db({
        "crawler_runs": _AggCol(
            latest=[{
                "_id": "kimdis", "source": "kimdis", "status": "failed",
                "started_at": now, "error": "ReadTimeout",
            }],
            successes=[{
                "_id": "kimdis", "source": "kimdis", "status": "succeeded",
                "started_at": now,
            }],
        ),
    })
    fresh = await dq._freshness(db)
    assert fresh["kimdis"]["last_status"] == "failed"
    assert fresh["kimdis"]["state"] == "failed"
    assert fresh["kimdis"]["last_error"] == "ReadTimeout"
    assert fresh["kimdis"]["age_hours"] == 0.0
