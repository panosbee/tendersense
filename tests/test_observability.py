"""Tests: Sentry observability redaction (pure)."""
from backend.observability import init_sentry, scrub_event


def test_scrub_authorization_header():
    event = {"request": {"headers": {
        "authorization": "Bearer abc123",
        "x-api-key": "secret-key",
        "accept": "application/json"}}}
    out = scrub_event(event)
    h = out["request"]["headers"]
    assert h["authorization"] == "***"
    assert h["x-api-key"] == "***"
    assert h["accept"] == "application/json"


def test_scrub_secret_patterns_in_extra():
    event = {"extra": {"url": "https://x.test/?api_token=abc"
                              "&other=1"}}
    out = scrub_event(event)
    assert "***" in out["extra"]["url"]
    assert "abc" not in out["extra"]["url"]


def test_scrub_nested_contexts():
    event = {"contexts": {"runtime": {"x": {"password": "pass123"}}}}
    out = scrub_event(event)
    assert out["contexts"]["runtime"]["x"]["password"] == "***"


def test_scrub_breadcrumbs_url():
    event = {"breadcrumbs": {"values": [
        {"message": "GET /api?apikey=zzz"}]}}
    out = scrub_event(event)
    assert "zzz" not in out["breadcrumbs"]["values"][0]["message"]


def test_scrub_tags_secret():
    event = {"tags": {"api_token": "tok-123", "run": "42"}}
    out = scrub_event(event)
    assert out["tags"]["api_token"] == "***"
    assert out["tags"]["run"] == "42"


def test_scrub_deep_recursion_capped():
    payload = "x"
    for _ in range(12):
        payload = {"n": payload}
    out = scrub_event({"extra": payload})
    assert out["extra"] is not None


def test_scrub_missing_keys_ok():
    assert scrub_event({}) == {}


def test_init_sentry_no_dsn(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    out = init_sentry()
    assert out == {"enabled": False, "reason": "SENTRY_DSN not set"}
