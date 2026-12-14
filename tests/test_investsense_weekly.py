"""Tests: Weekly Radar — deterministic aggregates + abstention."""
from __future__ import annotations

from backend.core.investsense import weekly


class _Cur:
    def __init__(self, items):
        self._it = iter(items)

    def sort(self, *a):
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
    def __init__(self, docs=(), count=None):
        self.docs = list(docs)
        self._count = count

    def find(self, q=None, proj=None):
        return _Cur(self.docs)

    async def count_documents(self, q=None):
        return self._count if self._count is not None else len(self.docs)


class _Db:
    def __init__(self, signals=(), companies=(), surety=(), counts=None):
        counts = counts or {}
        self._c = {
            "invest_signals": _Coll(signals, counts.get("signals")),
            "invest_companies": _Coll(companies, counts.get("companies")),
            "invest_surety_opportunities": _Coll(surety),
        }

    def __getitem__(self, name):
        return self._c[name]


async def test_weekly_radar_shape() -> None:
    db = _Db(signals=[{"title": "T", "stage": "S1", "_id": "x"}],
             companies=[{"name": "C", "roles": {"buyer": 1},
                         "signals_count": 2}],
             surety=[{"contractor": "X", "guarantee_eur": 100.0,
                      "contracts_count": 2}],
             counts={"signals": 2, "companies": 1})
    data = await weekly.weekly_radar(db, days=7)
    assert data["days"] == 7
    assert data["new_signals"]["count"] == 2
    assert "_id" not in data["new_signals"]["top"][0]
    assert data["new_companies"]["top"][0]["name"] == "C"
    assert data["surety_top"][0]["contractor"] == "X"


def test_is_quiet_helper() -> None:
    assert weekly._is_quiet({"new_signals": {"count": 0}})
    assert not weekly._is_quiet({"new_signals": {"count": 3}})


async def test_weekly_brief_llm_quiet_no_call() -> None:
    out = await weekly.weekly_brief_llm({
        "days": 7, "new_signals": {"count": 0},
        "stage_changes": {"count": 0}, "ma_activity": {"count": 0},
        "new_companies": {"count": 0}})
    assert out["brief_md"] is None
    assert "Ήσυχη" in (out.get("reason") or "")


async def test_weekly_brief_llm_synthesizes(monkeypatch) -> None:
    import types

    import backend.config as cfg
    import backend.core.ai.llm_client as llm_client
    from backend.core.ttl_cache import ttl_cache_clear

    ttl_cache_clear()

    class _Msg:
        content = "Εβδομαδιαία σύνοψη: 3 νέα σήματα αξίζουν προσοχή."

    class _Choice:
        message = _Msg()

    class _Resp:
        choices = [_Choice()]

    class _Client:
        class chat:
            class completions:
                @staticmethod
                async def create(**kwargs):
                    return _Resp()

    monkeypatch.setattr(llm_client, "get_llm_client", lambda: _Client())
    monkeypatch.setattr(
        cfg, "get_settings",
        lambda: types.SimpleNamespace(llm_model_flash="deepseek-flash"))

    out = await weekly.weekly_brief_llm({
        "days": 7,
        "new_signals": {"count": 3, "top": [{"title": "X",
                                             "budget_eur": 1000.0}]},
        "stage_changes": {"count": 0}, "ma_activity": {"count": 0},
        "new_companies": {"count": 0}, "surety_top": []})
    assert out["brief_md"]
    assert out.get("disclaimer")
