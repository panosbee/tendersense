"""Tests — Microsoft Teams alerts (incoming webhook)."""
import asyncio

from backend.core.notifications import service as ns


class FakeResponse:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


class FakeClient:
    def __init__(self, status_code=200):
        self.status_code = status_code
        self.payloads = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def post(self, url, json=None):
        self.payloads.append({"url": url, "json": json})
        return FakeResponse(self.status_code, "")


def test_teams_delivery_ok(monkeypatch):
    fake = FakeClient(202)
    monkeypatch.setattr(ns.httpx, "AsyncClient", lambda *a, **kw: fake)
    ok = asyncio.run(ns._send_teams("https://outlook.office.com/webhook/x", "Τίτλος", "Κείμενο"))
    assert ok is True
    assert fake.payloads[0]["url"].startswith("https://outlook.office.com")
    card = fake.payloads[0]["json"]["attachments"][0]["content"]
    assert card["type"] == "AdaptiveCard"
    assert card["body"][0]["text"] == "Τίτλος"


def test_teams_delivery_failure(monkeypatch):
    fake = FakeClient(400)
    monkeypatch.setattr(ns.httpx, "AsyncClient", lambda *a, **kw: fake)
    ok = asyncio.run(ns._send_teams("https://x", "T", "B"))
    assert ok is False


def test_teams_exception_fail_open(monkeypatch):
    class Boom:
        def __init__(self, *a, **kw):
            raise RuntimeError("net down")

    monkeypatch.setattr(ns.httpx, "AsyncClient", Boom)
    ok = asyncio.run(ns._send_teams("https://x", "T", "B"))
    assert ok is False


def test_digest_format():
    matches = [
        {
            "tender_title": "ΠΡΟΜΗΘΕΙΑ ΓΑΝΤΙΩΝ",
            "score": 0.95,
            "tender_estimated_value_eur": 234600,
            "tender_deadline": None,
        },
        {"tender_title": "ΚΑΤΕΘΗΡΕΣ", "score": 0.9, "tender_estimated_value_eur": None, "tender_deadline": None},
    ]
    out = ns._format_match_teams_digest(matches, "https://app")
    assert "95%" in out
    assert "ΠΡΟΜΗΘΕΙΑ ΓΑΝΤΙΩΝ" in out
    assert "€234,600" in out
