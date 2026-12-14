"""Tests: Client Intel — distinctive λέξεις-κλειδιά (pure)."""
from __future__ import annotations

from backend.core.investsense.intel import _name_words


def test_name_words_finds_distinctive() -> None:
    w = _name_words("ΚΕΝΤΡΟ ΠΟΛΙΤΙΣΜΟΥ ΙΔΡΥΜΑ ΣΤΑΥΡΟΣ ΝΙΑΡΧΟΣ "
                    "ΜΟΝΟΠΡΟΣΩΠΗ Α.Ε.")
    assert "ΝΙΑΡΧΟΣ" in w
    assert "ΜΟΝΟΠΡΟΣΩΠΗ" not in w  # stopword
    assert "ΑΕ" not in w


def test_name_words_short_and_simple() -> None:
    w = _name_words("ΣΚΟΥΡΑΣ ΠΑΝΑΓΙΩΤΗΣ")
    assert "ΣΚΟΥΡΑΣ" in w and "ΠΑΝΑΓΙΩΤΗΣ" in w
    assert _name_words(None) == []
    assert _name_words("ΑΕ") == []
    assert _name_words("") == []


def test_name_words_max_two() -> None:
    w = _name_words("ΑΛΦΑ ΒΗΤΑ ΓΑΜΜΑ ΔΕΛΤΑ ΕΨΙΛΟΝ ΖΗΤΑ ΗΤΑ")
    assert len(w) == 2


def test_gemi_match_score_distinctive() -> None:
    from backend.core.investsense.intel import gemi_match_score

    # ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ vs ΑΛΦΑ ΛΗΣΙΝΓΚ → 0 (το «ληζινγκ» = stopword!)
    assert gemi_match_score(
        "ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ ΜΟΝΟΠΡΟΣΩΠΗ ΑΝΩΝΥΜΟΣ ΕΤΑΙΡΙΑ ΧΡΗΜΑΤΟΔΟΤΙΚΩΝ ΜΙΣΘΩΣΕΩΝ",
        "ΑΛΦΑ ΛΗΣΙΝΓΚ ΜΟΝΟΠΡΟΣΩΠΗ ΑΝΩΝΥΜΟΣ ΕΤΑΙΡΙΑ ΧΡΗΜΑΤΟΔΟΤΙΚΗΣ ΜΙΣΘΩΣΕΩΣ Α.Ε."
    ) == 0.0
    # Το σωστό ταιριάζει!
    assert gemi_match_score(
        "ΜΥΤΙΛΗΝΑΙΟΣ",
        "Ε. & Ι. ΜΥΤΙΛΗΝΑΙΟΣ Α.Ε.") == 1.0
    # Άσχετα → 0
    assert gemi_match_score(
        "ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ",
        "MAURICE FRANCES ΑΝΩΝΥΜΗ ΕΤΑΙΡΕΙΑ") == 0.0


async def test_gemi_pick_llm_picks(monkeypatch) -> None:
    import types

    import backend.config as cfg
    import backend.core.ai.llm_client as llm_client
    from backend.core.investsense import intel

    class _Msg:
        content = '{"pick": 2, "reason": "idia epwnymia"}'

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

    out = await intel.gemi_pick_llm("ETHNIKH LHZINGK (test-pick)", [
        {"name": "ALFA LEASING", "afm": "111111111"},
        {"name": "ETHNIKH LHZINGK AE", "afm": "094316565"},
    ])
    assert out and out["pick_index"] == 1
    assert out["pick"]["afm"] == "094316565"
    assert out["reason"]


async def test_gemi_pick_llm_fail_safe(monkeypatch) -> None:
    import backend.core.ai.llm_client as llm_client
    from backend.core.investsense import intel

    def _boom():
        raise RuntimeError("LLM down")

    monkeypatch.setattr(llm_client, "get_llm_client", _boom)
    out = await intel.gemi_pick_llm("X (test-fail)",
                                    [{"name": "X", "afm": "1"}])
    assert out is None


async def test_gemi_pick_llm_empty() -> None:
    from backend.core.investsense import intel

    assert await intel.gemi_pick_llm("X", []) is None


async def test_llm_pick_many(monkeypatch) -> None:
    import types

    import backend.config as cfg
    import backend.core.ai.llm_client as llm_client
    from backend.core.investsense import intel

    class _Msg:
        content = '{"picks": [1, 3], "reason": "idia ontotita"}'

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

    out = await intel.llm_pick("PELATHS (test-many)", [
        {"name": "A"}, {"name": "B"}, {"name": "C"}, {"name": "D"},
    ], task="client", many=True)
    assert out["pick_indexes"] == [0, 2]
    assert len(out["picks"]) == 2


async def test_client_intel_verified_contractors(monkeypatch) -> None:
    from backend.core.investsense import intel

    class _Cur:
        def __init__(self, items):
            self._it = iter(items)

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

        async def find_one(self, q=None, proj=None):
            return None

        async def count_documents(self, q=None):
            return 0

    class _Db:
        def __init__(self):
            self._awards = _Coll([
                {"contractor_name": "ΣΚΟΥΡΑΣ ΠΑΝΑΓΙΩΤΗΣ",
                 "amount_eur": 100.0},
                {"contractor_name": "ΣΚΟΥΡΑΣ ΚΑΙ ΥΙΟΙ ΟΕ",
                 "amount_eur": 50.0},
            ])

        def __getitem__(self, name):
            return self._awards if name == "awards" else _Coll()

    async def fake_pick(target, candidates, *, task="gemi", many=False):
        assert task == "client" and many is True
        names = [c["name"] for c in candidates]
        assert "ΣΚΟΥΡΑΣ ΠΑΝΑΓΙΩΤΗΣ" in names
        idx = names.index("ΣΚΟΥΡΑΣ ΠΑΝΑΓΙΩΤΗΣ")
        return {"pick_indexes": [idx], "picks": [candidates[idx]],
                "reason": "idios foreas"}

    monkeypatch.setattr(intel, "llm_pick", fake_pick)
    out = await intel.client_intel(_Db(), name="ΣΚΟΥΡΑΣ ΠΑΝΑΓΙΩΤΗΣ",
                                   use_llm=True)
    vc = out["verified_contractors"]
    assert vc["awards"] == 1
    assert vc["total_eur"] == 100.0
    assert vc["names"] == ["ΣΚΟΥΡΑΣ ΠΑΝΑΓΙΩΤΗΣ"]


async def test_client_brief_llm_abstains_without_facts() -> None:
    from backend.core.investsense import intel

    out = await intel.client_brief_llm({"name": "X (brief-abstain)", "vat": None})
    assert out["brief_md"] is None
    assert "Ανεπαρκή" in (out.get("reason") or "")


async def test_client_brief_llm_synthesizes(monkeypatch) -> None:
    import types

    import backend.config as cfg
    import backend.core.ai.llm_client as llm_client
    from backend.core.investsense import intel

    class _Msg:
        content = "Ο πελάτης εμφανίζεται με 3 συμβάσεις αξίας 1,2 εκ. ευρώ."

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

    out = await intel.client_brief_llm(
        {"name": "T (brief-test)", "vat": "999999901",
         "awards_as_contractor": 3, "awards_total_eur": 1200000.0},
        {"has_financials": True, "year": 2025, "auditor": "Deloitte",
         "statements": {"income": {"revenue": 1000000.0},
                        "balance": {"equity": 500000.0}},
         "ratios": {}})
    assert out["brief_md"].startswith("Ο πελάτης")
    assert out["disclaimer"]


async def test_client_brief_llm_trailing_abstention_not_fatal(monkeypatch) -> None:
    """Brief ΜΕ νούμερα + φράση στο τέλος ΔΕΝ είναι αποχή (πραγματικό case!)."""
    import types

    import backend.config as cfg
    import backend.core.ai.llm_client as llm_client
    from backend.core.investsense import intel

    class _Msg:
        content = ("1) Ο πελάτης εμφανίζεται με συμβάσεις.\n"
                   "2) Κύκλος εργασιών 1.720.864€.\n\nINSUFFICIENT DATA")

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

    out = await intel.client_brief_llm(
        {"name": "T2 (trailing-test)", "vat": "999999902",
         "awards_as_contractor": 3, "awards_total_eur": 1000.0})
    assert out["brief_md"] is not None
    assert "1.720.864" in out["brief_md"]
