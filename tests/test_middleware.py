"""Unit tests for the HTTP security middleware (dummy ASGI app, no DB)."""
from __future__ import annotations

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from backend.middleware import (
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    check_login_rate,
    get_client_ip,
    record_login_failure,
)


def _make_app() -> Starlette:
    async def endpoint(request):
        return JSONResponse({"ok": True})

    app = Starlette()
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_route("/api/test", endpoint, methods=["GET"])
    app.add_route("/api/health", endpoint, methods=["GET"])
    return app


class TestSecurityHeaders:
    def test_headers_present(self):
        with TestClient(_make_app()) as c:
            r = c.get("/api/test")
            assert r.headers["x-content-type-options"] == "nosniff"
            assert r.headers["x-frame-options"] == "DENY"
            assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"
            assert r.headers["cross-origin-opener-policy"] == "same-origin"
            assert "content-security-policy" in r.headers
            assert "default-src" in r.headers["content-security-policy"]

    def test_hsts_present(self):
        with TestClient(_make_app()) as c:
            r = c.get("/api/test")
            assert "max-age=31536000" in r.headers["strict-transport-security"]


class TestRateLimitDefault:
    def test_429_after_limit(self):
        with TestClient(_make_app()) as c:
            codes = {c.get("/api/test").status_code for _ in range(125)}
            assert 429 in codes

    def test_health_exempt(self):
        with TestClient(_make_app()) as c:
            codes = {c.get("/api/health").status_code for _ in range(200)}
            assert codes == {200}

    def test_429_body_is_json_detail(self):
        with TestClient(_make_app()) as c:
            for _ in range(121):
                c.get("/api/test")
            r = c.get("/api/test")
            assert r.status_code == 429
            assert "detail" in r.json()


class TestLoginRate:
    def test_ip_window(self):
        ip = "203.0.113.50"
        results = [check_login_rate(ip, "u@t.gr") for _ in range(6)]
        assert results == [True] * 5 + [False]

    def test_email_failures_block_distributed_attack(self):
        email = "victim@corp.gr"
        for i in range(10):
            check_login_rate(f"10.2.0.{i}", email)
            record_login_failure(email)
        assert check_login_rate("10.2.0.99", email) is False


class TestTokenBuckets:
    """NAT-safety: authenticated χρήστες → per-TOKEN bucket, όχι per-IP."""

    def _reset(self):
        from backend import middleware as mw

        mw._window.clear()

    def test_authenticated_token_bucket_isolated(self, monkeypatch):
        from backend.config import get_settings

        monkeypatch.setattr(get_settings(), "rate_limit_authenticated_per_min", 3)
        self._reset()
        with TestClient(_make_app()) as c:
            h1 = {"Authorization": "Bearer tok-aaaaaaaaaaaaaaaaaaaaaaaa"}
            codes = [c.get("/api/test", headers=h1).status_code for _ in range(4)]
            assert codes == [200, 200, 200, 429]
            # ΑΛΛΟ token, ΙΔΙΟ IP → δικό του bucket → 200 (enterprise NAT-safe!)
            h2 = {"Authorization": "Bearer tok-bbbbbbbbbbbbbbbbbbbbbbbb"}
            assert c.get("/api/test", headers=h2).status_code == 200

    def test_anonymous_ip_bucket_independent_from_token(self, monkeypatch):
        from backend.config import get_settings

        monkeypatch.setattr(get_settings(), "rate_limit_default_per_min", 3)
        self._reset()
        with TestClient(_make_app()) as c:
            codes = [c.get("/api/test").status_code for _ in range(4)]
            assert codes == [200, 200, 200, 429]
            # Το γεμάτο IP bucket ΔΕΝ επηρεάζει authenticated χρήστη.
            h = {"Authorization": "Bearer tok-cccccccccccccccccccccccc"}
            assert c.get("/api/test", headers=h).status_code == 200


class TestClientIp:
    def test_xff_first_ip(self):
        scope = {
            "type": "http",
            "client": ("127.0.0.1", 5000),
            "headers": [(b"x-forwarded-for", b"203.0.113.7, 10.0.0.1")],
        }
        assert get_client_ip(scope) == "203.0.113.7"

    def test_fallback_to_peer(self):
        scope = {"type": "http", "client": ("192.0.2.1", 5000), "headers": []}
        assert get_client_ip(scope) == "192.0.2.1"
