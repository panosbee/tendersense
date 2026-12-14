"""Tests: 🌑 Company OSINT scan (dark/telegram mentions — deterministic!)."""
from __future__ import annotations

import pytest

from backend.core.investsense.company_osint import scan_company
from backend.core.investsense.darkweb_linking import mentions


def test_mentions_accent_and_case_folding():
    assert mentions(
        "Η εταιρεία BYTE COMPUTER ανέλαβε έργο", "BYTE COMPUTER") is True
    assert mentions("Εργο της νιαρχος αε", "ΝΙΑΡΧΟΣ") is True
    assert mentions("ΚΑΜΙΑ ΣΧΕΣΗ ΕΔΩ", "BYTE COMPUTER") is False


def test_mentions_word_boundary_no_substring():
    assert mentions("ΤΟ ΠΛΑΙΣΙΟ ΑΕ ανακοίνωσε", "ΠΛΑΙΣΙΟ") is True
    assert mentions("ΣΥΝΕΔΡΙΟ ΠΛΑΙΣΙΟΥ ΤΩΝ ΜΜΕ", "ΠΛΑΙΣΙΟ") is False


def test_mentions_short_name_never_matches():
    assert mentions("Το ΕΛΤΑ παρέδωσε", "ΕΛΤΑ") is False


class _Cur:
    def __init__(self, docs: list[dict]):
        self._docs = list(docs)
        self._i = 0

    def sort(self, *a, **k):  # noqa: ANN002, ANN003
        return self

    def limit(self, n: int):
        self._docs = self._docs[:n]
        return self

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._i >= len(self._docs):
            raise StopAsyncIteration
        v = self._docs[self._i]
        self._i += 1
        return v


class _Col:
    def __init__(self, docs: list[dict] | None = None, raise_: bool = False):
        self._docs = docs or []
        self._raise = raise_

    def find(self, *a, **k):  # noqa: ANN002, ANN003
        if self._raise:
            raise RuntimeError("boom")
        return _Cur(self._docs)


class _Db(dict):
    pass


DARK = [
    {"text": "leak: BYTE COMPUTER client data for sale",
     "channel_name": "vxunderground", "source_url": "https://t.me/x/1",
     "published_at": "2026-10-01", "raw_credibility": "0.22"},
    {"text": "καμία σχέση εδώ", "channel_name": "paste",
     "source_url": "https://paste/2", "published_at": "2026-10-02"},
]
TG = [
    {"title": "BYTE COMPUTER wins EU framework deal",
     "summary": None, "authority": "Telegram @tenders",
     "source_url": "https://t.me/s/tenders/9", "observed_at": "2026-10-03"},
    {"title": "Άσχετο", "summary": "νέα για άλλους",
     "authority": "Telegram @other", "observed_at": "2026-10-04"},
]


@pytest.mark.asyncio
async def test_scan_company_hits_and_counts():
    db = _Db({"dark_signals_raw": _Col(DARK), "invest_signals": _Col(TG)})
    out = await scan_company(db, "BYTE COMPUTER", afm="")
    assert out["checked"] == {"dark": 2, "telegram": 2}
    assert out["n_hits"] == 2
    kinds = sorted(it["kind"] for it in out["items"])
    assert kinds == ["dark", "telegram"]
    assert out["items"][0]["date"] >= out["items"][1]["date"]


@pytest.mark.asyncio
async def test_scan_company_afm_match():
    dark = [{"text": "πληρωμή ΑΦΜ 099731160 στο σκοτάδι",
             "channel_name": "gr", "published_at": "2026-10-01"}]
    db = _Db({"dark_signals_raw": _Col(dark), "invest_signals": _Col([])})
    out = await scan_company(db, "ΑΣΧΕΤΟ ΟΝΟΜΑ", afm="099731160")
    assert out["n_hits"] == 1
    assert out["items"][0]["kind"] == "dark"


@pytest.mark.asyncio
async def test_scan_company_clean_zero():
    db = _Db({"dark_signals_raw": _Col(DARK), "invest_signals": _Col(TG)})
    out = await scan_company(db, "ΚΑΘΑΡΗ ΕΤΑΙΡΕΙΑ ΑΕ", afm="")
    assert out["n_hits"] == 0
    assert out["checked"]["dark"] == 2


@pytest.mark.asyncio
async def test_scan_company_persons_due_diligence():
    tg = [{"title": "Ο ΒΑΣΙΛΕΙΑΔΗΣ ΠΑΝΑΓΙΩΤΗΣ στο τιμόνι της εταιρείας",
           "summary": None, "authority": "Telegram @biz",
           "observed_at": "2026-10-05"}]
    db = _Db({"dark_signals_raw": _Col([]), "invest_signals": _Col(tg)})
    out = await scan_company(db, "BYTE COMPUTER",
                             persons=["ΒΑΣΙΛΕΙΑΔΗΣ ΠΑΝΑΓΙΩΤΗΣ"])
    assert out["n_persons"] == 1
    assert out["n_hits"] == 1
    assert out["items"][0]["matched"] == [
        {"name": "ΒΑΣΙΛΕΙΑΔΗΣ ΠΑΝΑΓΙΩΤΗΣ", "kind": "person"}]


@pytest.mark.asyncio
async def test_scan_company_fail_safe():
    db = _Db({"dark_signals_raw": _Col(raise_=True),
              "invest_signals": _Col(raise_=True)})
    out = await scan_company(db, "ΟΤΙΔΗΠΟΤΕ")
    assert out["n_hits"] == 0
    assert out["checked"] == {"dark": 0, "telegram": 0}
