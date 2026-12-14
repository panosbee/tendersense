"""Tests: XDART-Φ Dark Web port (InvestSense) — fail-closed + isolation + degradation."""
from __future__ import annotations

import asyncio

from backend.core.investsense.dark_triage import _parse_triage_response
from backend.core.investsense.darkweb import (
    DarkSignal,
    DirtyPool,
    _channel_credibility,
    _strip_html,
    config,
)


def _sig(**kw):
    base = dict(
        text="Ransomware attack on Greek hospital",
        source_url="https://t.me/s/vxunderground",
        source_type="telegram",
        channel_name="vxunderground",
        collected_at="2026-10-12T00:00:00+00:00",
        published_at="2026-10-12T00:00:00+00:00",
    )
    base.update(kw)
    return DarkSignal(**base)


def test_config_fail_closed_defaults():
    assert config.DARKWEB_ENABLED is False  # fail-closed!
    assert len(config.DARKWEB_TELEGRAM_CHANNELS) == 3
    assert len(config.DARKWEB_THREAT_KEYWORDS) >= 5
    assert config.DARKWEB_TRIAGE_BATCH_SIZE >= 1
    assert config.DARKWEB_MIN_CREDIBILITY >= 0


def test_signal_hash_normalized_dedup():
    a = _sig(text="  HELLO   World ")
    b = _sig(text="hello   world")
    assert a.content_hash == b.content_hash
    c = _sig(text="different")
    assert c.content_hash != a.content_hash


def test_signal_to_dict_drops_id():
    d = _sig(_id="abc").to_dict()
    assert "_id" not in d
    assert d["channel_name"] == "vxunderground"


def test_strip_html():
    out = _strip_html("<p>Hello <b>World</b></p> &amp; more")
    assert "Hello" in out and "World" in out
    assert "<p>" not in out and "&amp;" not in out


def test_channel_credibility():
    assert _channel_credibility("killnet_channel") == 0.18
    assert _channel_credibility("Predatory Sparrow") == 0.35
    assert _channel_credibility("unknown_chan") == 0.22


class _FakeCol:
    def __init__(self):
        self.docs = []

    def create_index(self, *a, **k):
        return None

    async def insert_one(self, d):
        if any(x.get("content_hash") == d.get("content_hash")
               for x in self.docs):
            raise RuntimeError("E11000 duplicate key error")
        self.docs.append(d)

    async def count_documents(self, q):
        if q == {}:
            return len(self.docs)
        if q.get("triaged") is False:
            return sum(1 for x in self.docs if not x.get("triaged"))
        return 0


class _FakeDb:
    def __init__(self):
        self.col = _FakeCol()

    def __getitem__(self, _k):
        return self.col


def test_dirty_pool_insert_dedup_and_stats():
    pool = DirtyPool(_FakeDb())
    ok1 = asyncio.run(pool.insert(_sig()))
    ok2 = asyncio.run(pool.insert(_sig()))  # duplicate!
    assert ok1 is True and ok2 is False
    stats = asyncio.run(pool.stats())
    assert stats["available"] is True
    assert stats["total_signals"] == 1
    assert stats["untriaged"] == 1


def test_triage_parse_failure_yields_no_verdicts():
    out = _parse_triage_response("NOT JSON AT ALL", 3)
    assert len(out) == 3
    assert all(x["verdict"] == "NO" for x in out)
    assert out[0]["rejection_reason"] == "triage_parse_failure"


def test_triage_parse_valid_clamped_and_padded():
    raw = ('[{"verdict": "maybe", "credibility_score": 1.7, '
           '"false_flag_risk": -0.2}]')
    out = _parse_triage_response(raw, 2)
    assert len(out) == 2
    assert out[0]["verdict"] == "MAYBE"
    assert out[0]["credibility_score"] == 1.0  # clamped!
    assert out[0]["false_flag_risk"] == 0.0    # clamped!
    assert out[1]["verdict"] == "NO"           # padded default


def test_whisper_degrades_without_proactive_engine():
    from backend.core.investsense.darkwhisper import DarkWhisperEngine

    engine = DarkWhisperEngine(
        llm=None, proactive_engine=None, mongo_store=None, mongo_db=None,
        dirty_pool=None, triage=None, collector=None)
    assert engine._get_clean_patterns() == []
    assert engine.db is None
    assert engine._task is None


def test_runtime_skips_when_disabled(monkeypatch):
    from types import SimpleNamespace

    import backend.config as cfg
    from backend.core.investsense.darkweb_runtime import run_darkweb_cycle

    monkeypatch.setattr(
        cfg, "get_settings",
        lambda: SimpleNamespace(darkweb_enabled=False))
    out = asyncio.run(run_darkweb_cycle())
    assert out.get("skipped") == "darkweb_disabled"


def test_scheduler_darkweb_job_fail_closed(monkeypatch):
    from types import SimpleNamespace

    import backend.core.crawler.scheduler as sched

    monkeypatch.setattr(
        sched, "get_settings",
        lambda: SimpleNamespace(darkweb_enabled=False))
    # Fail-closed no-op — ΚΑΝΕΝΑ db/collector call, κανένα crash!
    asyncio.run(sched._job_darkweb_cycle())


def test_match_entities_word_boundary_and_unicode():
    from backend.core.investsense.darkweb_linking import match_entities

    entities = {
        "Nova ICT": {"kind": "company", "afm": "802134000"},
        "Δήμος Αθηναίων": {"kind": "authority"},
    }
    hits = match_entities(
        "Ransomware hit Nova ICT and the Δήμος Αθηναίων network!", entities)
    names = {h["name"] for h in hits}
    assert names == {"Nova ICT", "Δήμος Αθηναίων"}
    kinds = {h["kind"] for h in hits}
    assert kinds == {"company", "authority"}


def test_match_entities_skips_short_names():
    from backend.core.investsense.darkweb_linking import match_entities

    entities = {"Nova": {"kind": "company"}}  # 4 chars < 6 → skipped!
    assert match_entities("NovaTech was breached", entities) == []


def test_match_entities_no_substring_trap():
    from backend.core.investsense.darkweb_linking import match_entities

    entities = {"Nova ICT": {"kind": "company"}}
    # «Nova ICTX» ΔΕΝ πιάνει (word boundary!), «Nova ICT» πιάνει!
    assert match_entities("Nova ICTX systems down", entities) == []
    assert match_entities("breach at Nova ICT today", entities)


def test_is_gr_relevant():
    from backend.core.investsense.darkweb_linking import is_gr_relevant

    assert is_gr_relevant("Greek government network breached")
    assert is_gr_relevant("επίθεση σε νοσοκομείο της Αθήνας")
    assert not is_gr_relevant("Adobe Photoshop alternative released")


def test_accent_fold_matching():
    from backend.core.investsense.darkweb_linking import match_entities

    entities = {"ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ": {"kind": "authority"}}
    # ΤΟΝΙΣΜΕΝΟ κείμενο ↔ ΑΤΟΝΟ οντολογία (accent-fold!)
    assert match_entities("breach at Δήμος Αθηναίων", entities)
    assert match_entities("Χτύπησαν τον ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ χθες", entities)


def test_resolve_llm_entities_deterministic_verification():
    from backend.core.investsense.darkweb_linking import resolve_entity_names

    known = {"ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ": {"kind": "authority", "afm": ""},
             "NOVA ICT": {"kind": "company", "afm": "802134000"}}
    hits = resolve_entity_names(
        ["Δήμος Αθηναίων", "Άγνωστη Εταιρεία Χ", "The Nova ICT group"],
        known)
    names = {h["name"] for h in hits}
    assert names == {"ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", "NOVA ICT"}  # ΤΟ «Άγνωστη» ΔΕΝ περνάει!
    assert all(h["via"] == "llm_entity" for h in hits)


def test_triage_parse_entities_cleaned_and_capped():
    from backend.core.investsense.dark_triage import _parse_triage_response

    raw = ('[{"verdict": "YES", "credibility_score": 0.7, '
           '"entities": ["Δήμος Αθηναίων", "", 42, "  ", "A", "B", "C", "D"]}]')
    out = _parse_triage_response(raw, 1)
    ents = out[0]["entities"]
    assert isinstance(ents, list)
    assert "Δήμος Αθηναίων" in ents
    assert "" not in ents and len(ents) <= 5  # cleaned + capped!


class _Cur:
    def __init__(self, docs):
        self._d = list(docs)
        self._i = None

    def sort(self, *a):
        return self

    def limit(self, n):
        self._d = self._d[:n]
        return self

    def __aiter__(self):
        self._i = iter(self._d)
        return self

    async def __anext__(self):
        try:
            return next(self._i)
        except StopIteration:
            raise StopAsyncIteration from None

    async def to_list(self, n=None):
        return self._d[:n] if n else self._d


class _Col:
    def __init__(self, docs=None):
        self.docs = docs or []

    async def count_documents(self, q):
        return len(self.docs)

    async def find_one(self, q=None, proj=None):
        return self.docs[0] if self.docs else None

    def find(self, q=None, proj=None):
        return _Cur(self.docs)


class _Db:
    def __init__(self):
        self.c: dict = {}

    def __getitem__(self, k):
        self.c.setdefault(k, _Col())
        return self.c[k]


def test_darkroom_tool_registered():
    from backend.core.agent.tools import TOOL_SPECS, _TOOL_REGISTRY

    names = {s["function"]["name"] for s in TOOL_SPECS}
    assert "darkroom" in names
    assert "darkroom" in _TOOL_REGISTRY


def test_darkroom_handler_with_fake_db(monkeypatch):
    import backend.core.agent.tools as tools
    import backend.db.mongo as mongo

    db = _Db()
    db["users"].docs = [{"_id": "u1", "is_admin": True}]  # ADMIN path!
    db["dark_signals_raw"].docs = [{
        "text": "test signal", "channel_name": "ch1",
        "collected_at": "2026-10-12", "gr_relevant": True,
        "linked_entities": [{"name": "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", "kind": "authority"}],
    }]
    monkeypatch.setattr(mongo, "get_db", lambda: db)
    out = asyncio.run(tools._t_darkroom(user_id="u1"))
    assert out["pool_total"] == 1
    assert out["gr_relevant"] == 1
    assert out["items"][0]["entities"] == ["ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ"]
    assert "ISOLATED" in out["isolation_note"]


def test_darkroom_tenant_sees_reports_only(monkeypatch):
    import backend.core.agent.tools as tools
    import backend.db.mongo as mongo

    db = _Db()
    db["users"].docs = [{"_id": "u1", "is_admin": False}]  # TENANT!
    db["dark_signals_raw"].docs = [{"text": "RAW — ΔΕΝ πρέπει να φανεί!"}]
    db["dark_whisper_syntheses"].docs = [{
        "hypothesis": "Ανάλυση για φορείς", "verdict": "YES",
        "confidence": 0.6, "created_at": "2026-10-12",
    }]
    monkeypatch.setattr(mongo, "get_db", lambda: db)
    out = asyncio.run(tools._t_darkroom(user_id="u1"))
    assert "reports" in out
    assert "items" not in out  # 🔒 raw signals = operator-only!
    assert out["reports"][0]["headline"] == "Ανάλυση για φορείς"
    assert "προς διερεύνηση" in out["note"]


# ── Research Oracle (cross-domain — XDART CrossSystemLearner port!) ──

def test_reconstruct_openalex_abstract():
    from backend.core.investsense.cross_domain import (
        _reconstruct_openalex_abstract,
    )

    inv = {"Hello": [0], "world": [1], "again": [2]}
    assert _reconstruct_openalex_abstract(inv) == "Hello world again"
    assert _reconstruct_openalex_abstract({"b": [1], "a": [0]}) == "a b"
    assert _reconstruct_openalex_abstract(None) == ""


def test_paper_id_and_dict():
    from backend.core.investsense.cross_domain import Paper

    p1 = Paper("T", ["A"], "abs", "arxiv", "url")
    p3 = Paper("T", [], "", "arxiv", "x")
    assert p1.id == p3.id           # ίδιο source+title → ίδιο id!
    p2 = Paper("T", ["A"], "abs", "openalex", "url2")
    assert p1.id != p2.id           # άλλο source → άλλο id!
    d = p1.to_dict()
    assert d["source"] == "arxiv" and "title" in d
    assert d["id"] == p1.id


def test_research_topic_empty_query():
    from backend.core.investsense.cross_domain import research_topic

    out = asyncio.run(research_topic(""))
    assert out.get("error")
    assert out["papers"] == []


def test_research_tool_registered():
    from backend.core.agent.tools import TOOL_SPECS, _TOOL_REGISTRY

    names = {s["function"]["name"] for s in TOOL_SPECS}
    assert "research" in names
    assert "research" in _TOOL_REGISTRY


def test_search_springer_parse():
    from types import SimpleNamespace

    import backend.config as cfg
    import backend.core.investsense.cross_domain as cd

    monkeypatch_target = cfg
    orig = monkeypatch_target.get_settings
    monkeypatch_target.get_settings = lambda: SimpleNamespace(
        springer_api_key="test-key")  # type: ignore[assignment]

    class FR:
        status_code = 200

        def json(self):
            return {"records": [{
                "title": "Collusion in public procurement",
                "creators": [{"creator": "Smith, J."}],
                "abstract": {"p": "Abstract text here"},
                "doi": "10.1007/x99",
                "publicationDate": "2024-05-01",
            }]}

    class FC:
        async def get(self, url, params=None):
            return FR()

    try:
        out = asyncio.run(cd.search_springer("q", client=FC()))
    finally:
        monkeypatch_target.get_settings = orig  # type: ignore[assignment]
    assert out[0].source == "springer"
    assert out[0].url == "https://doi.org/10.1007/x99"
    assert "Abstract text" in out[0].abstract
    assert out[0].published == "2024-05-01"


def test_search_zenodo_parse():
    import backend.core.investsense.cross_domain as cd

    class FR:
        status_code = 200

        def json(self):
            return {"hits": {"hits": [{
                "metadata": {
                    "title": "Combating corruption",
                    "description": "<p>HTML <b>desc</b></p>",
                    "creators": [{"name": "A. Author"}],
                    "doi": "10.5281/zenodo.1",
                },
                "links": {"self_html": "https://zenodo.org/records/1"},
            }]}}

    class FC:
        async def get(self, url, params=None):
            return FR()

    out = asyncio.run(cd.search_zenodo("q", client=FC()))
    assert out[0].source == "zenodo"
    assert out[0].url == "https://doi.org/10.5281/zenodo.1"
    assert "<p>" not in out[0].abstract  # HTML stripped!
    assert "desc" in out[0].abstract


# ── Ο ΣΥΝΔΕΤΗΡΑΣ (tender_intel!) ──

def test_tender_intel_matches_verified_only():
    from backend.core.investsense.tender_intel import tender_intelligence

    db = _Db()
    db["dark_signals_raw"].docs = [
        {"sanitized_summary": "Ransomware στον δήμο!", "channel_name": "ch",
         "collected_at": "2026-10-12", "source_url": "u1",
         "linked_entities": [{"name": "Δήμος Αθηναίων"}],
         "triage_result": {"verdict": "YES", "themes": ["Risk"]}},
        {"sanitized_summary": "Άσχετο", "source_url": "u2",
         "linked_entities": [{"name": "ΔΗΜΟΣ ΠΑΤΡΕΩΝ"}]},
    ]
    db["dark_whisper_syntheses"].docs = [
        {"hypothesis": "Ο Δήμος Αθηναίων αντιμετωπίζει πίεση...",
         "verdict": "YES", "confidence": 0.6, "created_at": "x",
         "research_papers": [{"title": "P", "url": "pu"}]},
        {"hypothesis": "Άσχετο report για άλλο θέμα"},
    ]
    out = asyncio.run(tender_intelligence(
        db, names=["ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ"], limit=5))
    assert out["available"] is True
    assert out["signals_total"] == 1     # ΜΟΝΟ το verified match!
    assert out["reports_total"] == 1     # accent-fold match (Αθηναίων!)
    assert out["signals"][0]["entities"] == ["Δήμος Αθηναίων"]
    assert "προς διερεύνηση" in out["note"]


def test_tender_intel_no_names_fail_safe():
    from backend.core.investsense.tender_intel import tender_intelligence

    out = asyncio.run(tender_intelligence(_Db(), names=[]))
    assert out["available"] is False
    assert "reason" in out


def test_tender_intel_tool_registered():
    from backend.core.agent.tools import TOOL_SPECS, _TOOL_REGISTRY

    names = {s["function"]["name"] for s in TOOL_SPECS}
    assert "tender_intel" in names
    assert "tender_intel" in _TOOL_REGISTRY


def test_darkweb_alerts_fail_safe():
    from backend.core.investsense import darkweb_alerts as da

    class _Cur:
        def find(self, *a, **k):
            return self

        def sort(self, *a, **k):
            return self

        def limit(self, *a, **k):
            return self

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    class _D:
        def __getitem__(self, k):
            return _Cur()

    out = asyncio.run(da.alert_new_linked_tenders(_D()))
    assert out["checked"] == 0
    assert out["alerts"] == 0
    assert out["tenants_notified"] == 0
    assert out["telegram"] is False  # χωρίς token → quiet fail-safe!


def test_rematch_window_logic():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from backend.core.matching.rematch_window import rematch_window_open

    athens = ZoneInfo("Europe/Athens")
    # Σάββατο → ΚΛΕΙΣΤΟ (η λογική του window — αλλά τώρα disabled!)
    sat = datetime(2026, 10, 17, 12, 0, tzinfo=athens)
    assert rematch_window_open(sat) is False
    # Τετάρτη → ΑΝΟΙΧΤΟ
    wed = datetime(2026, 10, 14, 12, 0, tzinfo=athens)
    assert rematch_window_open(wed) is True


def test_rematch_window_disabled_by_default():
    from backend.config import get_settings

    # Από 2026-10-12: ΑΝΟΙΧΤΟ ΠΑΝΤΑ (ο πελάτης αλλάζει κατάλογο και ΣΚ —
    # artifact παλιών καιρών που τα AI κόστη ήταν ακριβά!)
    assert get_settings().rematch_window_enabled is False


def test_kalchas_proactive_scan_fail_safe():
    from backend.core.agent import proactive as kp

    class _Cur:
        def find(self, *a, **k):
            return self

        def sort(self, *a, **k):
            return self

        def limit(self, *a, **k):
            return self

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    class _Col:
        def find(self, *a, **k):
            return _Cur()

        async def find_one(self, *a, **k):
            return None

    class _D:
        def __getitem__(self, k):
            return _Col()

    items = asyncio.run(kp.scan_user(_D(), {"_id": "u1"}))
    assert items == []  # τίποτα νέο → τίποτα (μηδέν θόρυβος!)


def test_parse_vault_notes_extracts_user_content():
    from backend.core.obsidian_vault import parse_vault_notes

    content = """---
tender_id: 6a9b18805528aa252862dc3b
score: 0.96
---
# Test έργο

## 📋 Ανάλυση & Σχέδιο

> ✍️ *Γράψε εδώ: blockers, εταίρους...*

- [ ] Έλεγχος προϋποθέσεων
- [x] Απόφαση bid/no-bid
- [ ] Προσομοίωση τιμής (tendersense.gr)

Ο εταίρος λείπει — θα πάμε με κοινοπραξία!
"""
    out = parse_vault_notes(content)
    assert out["tender_id"] == "6a9b18805528aa252862dc3b"
    assert "κοινοπραξία" in out["notes"]
    assert "✍️" not in out["notes"]          # placeholder έξω!
    assert "[x] Απόφαση" not in out["notes"]  # checkbox → decision!
    assert out["decision"] == "bid"           # ✓ [x] Απόφαση bid!


def test_ransomwatch_fetch_parses_filters_recent_victims():
    from datetime import datetime, timedelta, timezone

    import backend.core.investsense.darkweb as dw

    recent = (datetime.now(timezone.utc)
              - timedelta(days=2)).strftime("%Y-%m-%d")

    class FakeResp:
        status_code = 200

        def json(self):
            return [
                {"post_title": "ΕΛΛΗΝΙΚΗ ΕΤΑΙΡΕΙΑ ΑΕ",
                 "group_name": "lockbit3", "discovered": recent},
                {"post_title": "Old Victim", "group_name": "x",
                 "discovered": "2020-01-12"},
                {"post_title": "", "group_name": "y",
                 "discovered": recent},
            ]

    class FakeClient:
        async def get(self, url):
            return FakeResp()

    out = asyncio.run(dw._fetch_ransomwatch(FakeClient()))
    assert len(out) == 1  # μόνο ΠΡΟΣΦΑΤΟ + έγκυρο (τα παλιά/κενά έξω!)
    assert "ΕΛΛΗΝΙΚΗ ΕΤΑΙΡΕΙΑ ΑΕ" in out[0].text
    assert out[0].source_type == "ransomwatch"
    assert out[0].raw_credibility == 0.45


def test_gr_media_characterizes_source_type(monkeypatch):
    import backend.core.investsense.darkweb as dw

    async def fake_rss(client, feeds, keywords):
        return [dw.DarkSignal(
            text="[RSS:reportersunited.gr] Έρευνα για δημόσιες συμβάσεις",
            source_url="https://www.reportersunited.gr/arthro/",
            source_type="rss", channel_name="reportersunited.gr",
            collected_at="2026-10-12T00:00:00+00:00",
            published_at="2026-10-12T00:00:00+00:00",
        )]

    monkeypatch.setattr(dw, "_fetch_rss_threat_feeds", fake_rss)
    out = asyncio.run(dw._fetch_gr_media(
        None, ["https://www.reportersunited.gr/feed/"], ["συμβασ"]))
    assert out[0].source_type == "gr_media"  # ΧΑΡΑΚΤΗΡΙΣΜΟΣ!
    assert out[0].source_url.endswith("/arthro/")  # το link διατηρείται!


def test_classify_themes_user_taxonomy():
    from backend.core.investsense.darkweb_linking import classify_themes

    assert "Δημόσιο χρήμα" in classify_themes(
        "Νέα δημόσια σύμβαση ύψους 2 εκ. ευρώ για το έργο")
    assert "Επιχειρήσεις" in classify_themes(
        "Εταιρική μεταβολή στο ΓΕΜΗ — συγκέντρωση συμβάσεων")
    assert "Απάτες" in classify_themes(
        "Υπόθεση ξεπλύματος χρήματος με μίζες και δωροδοκίες")
    assert "Risk" in classify_themes(
        "Κήρυξη πτώχευσης και κυρώσεις — μεγάλες καθυστερήσεις")
    assert "Early warnings" in classify_themes(
        "Ύποπτη αλληλουχία εμπιστευτικών αποφάσεων")
    assert classify_themes("Adobe Photoshop news") == []


def test_triage_parse_themes_validated():
    from backend.core.investsense.dark_triage import _parse_triage_response

    raw = ('[{"verdict": "YES", "credibility_score": 0.5, '
           '"themes": ["Απάτες", "INVALID THEME", 42, "Risk"]}]')
    out = _parse_triage_response(raw, 1)
    assert out[0]["themes"] == ["Απάτες", "Risk"]  # μόνο valid!


def test_vouliwatch_to_signals_filters_and_maps():
    from backend.core.investsense.darkweb import _vouliwatch_to_signals

    results = [
        {"subject": "Ερωτήσεις για τη σύμβαση του έργου στο υπουργείο",
         "submitters": ["Βουλευτής Α"], "ministries": ["Υποδομών"],
         "url": "https://www.hellenicparliament.gr/doc/1"},
        {"subject": "Αναγνώριση χωριού ως μαρτυρικού",  # ΔΕΝ έχει keywords!
         "submitters": ["Βουλευτής Β"], "ministries": ["Εσωτερικών"],
         "url": "https://www.hellenicparliament.gr/doc/2"},
        {"subject": "", "url": "x"},  # κενό — έξω!
    ]
    out = _vouliwatch_to_signals(results)
    assert len(out) == 1  # μόνο η ερώτηση για ΣΥΜΒΑΣΗ πέρασε!
    s = out[0]
    assert s.source_type == "vouliwatch"
    assert "σύμβαση" in s.text
    assert s.source_url.endswith("/doc/1")
    assert s.language_hint == "el"
    assert s.raw_credibility == 0.5


def test_resolve_entity_names_token_containment():
    """LLM «Παιδείας, Θρησκευμάτων...» ↔ γράφος «Υπουργείο Παιδείας»!"""
    from backend.core.investsense.darkweb_linking import resolve_entity_names

    ents = {
        "Υπουργείο Παιδείας": {"kind": "authority"},
        "ΔΗΜΟΣ ΧΑΙΔΑΡΙΟΥ": {"kind": "authority"},
    }
    r = resolve_entity_names(
        ["Παιδείας, Θρησκευμάτων και Αθλητισμού", "Δήμου Χαϊδαρίου"], ents)
    names = [h["name"] for h in r]
    assert "Υπουργείο Παιδείας" in names   # distinctive token «παιδειας»!
    assert "ΔΗΜΟΣ ΧΑΙΔΑΡΙΟΥ" in names      # τελικό σίγμα + διαλυτικά!


def test_match_entities_many_prefilter_safe():
    """Ο token pre-filter ΔΕΝ χάνει hits (και κρατάει ταχύτητα με 20k!)."""
    from backend.core.investsense.darkweb_linking import match_entities

    ents = {f"ΕΤΑΙΡΕΙΑ ΔΟΚΙΜΗΣ {i} ΑΕ": {"kind": "company"}
            for i in range(2000)}
    ents["ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΛΑΡΙΣΑΣ"] = {
        "kind": "organization"}
    hits = match_entities(
        "Ransomware στο Πανεπιστημιακό Γενικό Νοσοκομείο Λάρισας.", ents)
    assert [h["name"] for h in hits] == [
        "ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΛΑΡΙΣΑΣ"]


def test_market_org_filters_kae_keeps_military():
    """«112 ΠΜ» (Πτέρυγα Μάχης!) = ΝΟΜΙΜΟ · «0887 ΚΑΕ» (κωδικός!) = ΕΞΩ.

    Ο χρήστης το δίδαξε: τα «NNN ΠΜ» = στρατόπεδα (πραγματικοί φορείς!)
    και τα «NNNN ΚΑΕ» = Κωδικοί Αριθμοί Εξόδων (λογιστικά — όχι οντότητες!).
    """
    from backend.core.investsense.darkweb_linking import _KAE_RX

    assert _KAE_RX.match("0887 ΚΑΕ")
    assert _KAE_RX.match("ΚΑΕ 0829")
    assert _KAE_RX.match("1511 ΚΑΕ")
    assert not _KAE_RX.match("112 ΠΜ")
    assert not _KAE_RX.match("106 Α/Κ ΜΜΠ")
    assert not _KAE_RX.match("120 ΠΕΑ")


def test_tender_intel_chain_multi_hop():
    """V3: «τι αγοράζει» + «ποιοι άλλοι το ίδιο» από market_edges (evidence!)."""
    from backend.core.investsense.tender_intel import tender_intelligence

    db = _Db()
    db["dark_signals_raw"].docs = []
    db["dark_whisper_syntheses"].docs = []
    db["market_edges"].docs = [
        {"src_canonical": "πγνθ αχεπα", "src_text": "ΠΓΝΘ ΑΧΕΠΑ",
         "relation": "PROCURES", "dst_canonical": "συντηρηση αιμοκαθαρσης",
         "dst_text": "Παροχή υπηρεσιών συντήρησης μηχανημάτων αιμοκάθαρσης",
         "confidence": 0.9,
         "evidence_quote": "Διακήρυξη συντήρησης μηχανημάτων αιμοκάθαρσης"},
        {"src_canonical": "νικκισο", "src_text": "NIKKISO",
         "relation": "PROCURES", "dst_canonical": "συντηρηση αιμοκαθαρσης",
         "dst_text": "Παροχή υπηρεσιών συντήρησης μηχανημάτων αιμοκάθαρσης",
         "confidence": 0.8, "evidence_quote": "..."},
    ]
    out = asyncio.run(tender_intelligence(
        db, names=["ΠΓΝΘ ΑΧΕΠΑ"], limit=5))
    assert out["available"] is True  # ΜΟΝΟ από τη chain (χωρίς signals!)
    chain = out["chain"]
    assert chain and chain[0]["relation"] == "PROCURES"
    assert "αιμοκάθαρσης" in chain[0]["object"]
    assert chain[0]["evidence"]
    assert any("NIKKISO" in o["name"] for o in chain[0]["others"])


def test_s_variants_word_final_sigma():
    """ς/σ: το canonical του build κρατάει «λαμιας», το _norm κάνει «λαμιασ»!

    Χωρίς τα variants τα μισά edges χάνονταν (το «Γενικό Νοσοκομείο Λαμίας»
    έδειχνε 0 αντί 306!).
    """
    from backend.core.investsense.tender_intel import _s_variants

    v = _s_variants("γενικο νοσοκομειο λαμιασ")
    assert "γενικο νοσοκομειο λαμιασ" in v
    assert "γενικο νοσοκομειο λαμιας" in v
    assert len(v) == 2
    assert _s_variants("γενικο νοσοκομειο χανιων") == [
        "γενικο νοσοκομειο χανιων"]
