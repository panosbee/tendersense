"""HTTP security middleware — rate limiting + security headers.

Both middlewares are pure-ASGI (no BaseHTTPMiddleware) so SSE streaming
(chat) and background jobs are unaffected.

Rate limiting is IN-MEMORY (sliding window) με δύο buckets:
- **Authenticated → per TOKEN** (bearer): 20 enterprise χρήστες πίσω από ένα
  corporate NAT ΔΕΝ μοιράζονται πια ένα όριο — κάθε token έχει το δικό του.
- **Anonymous → per client IP** (XFF, overwrite από nginx — όχι append!).

ΓΝΩΣΤΟΣ ΠΕΡΙΟΡΙΣΜΟΣ: in-memory counters είναι PER-PROCESS — με πολλαπλά
gunicorn workers το effective όριο πολλαπλασιάζεται (12 workers → ×12).
Αποδεκτό ως defense-in-depth: το edge (nginx) κρατά το σκληρό όριο στο
login, και το app-level bucket είναι «ευγενικό» throttle, όχι firewall.
Για αυστηρά global limits: shared store (Redis) — μελλοντικό.
"""
from __future__ import annotations

import hashlib
import time
from collections import deque

from loguru import logger

from backend.config import get_settings

# ── In-memory stores ──────────────────────────────────────────────────────
# key -> deque of request timestamps (sliding window)
_window: dict[str, deque] = {}
# email -> deque of failed-login timestamps (15-min window)
_login_failures: dict[str, deque] = {}

_LOGIN_EMAIL_LIMIT = 10
_LOGIN_EMAIL_WINDOW_SEC = 15 * 60
_SWEEP_THRESHOLD = 20_000


def get_client_ip(scope: dict) -> str:
    """Resolve the real client IP.

    When the app sits behind our frontend proxy or nginx, the direct peer is
    127.0.0.1 and the real client is in X-Forwarded-For. The trusted proxy
    must OVERWRITE that header (nginx: ``proxy_set_header X-Forwarded-For
    $remote_addr``), otherwise clients could spoof it. Behind nginx always
    keep ``trust_proxy_headers=true``.
    """
    settings = get_settings()
    if settings.trust_proxy_headers:
        xff = ""
        for name, value in scope.get("headers", []):
            if name == b"x-forwarded-for":
                xff = value.decode("latin-1")
                break
        if xff:
            return xff.split(",")[0].strip()
    client = scope.get("client")
    return client[0] if client else "unknown"


def _prune(window: deque, now: float, window_sec: float) -> deque:
    cutoff = now - window_sec
    while window and window[0] < cutoff:
        window.popleft()
    return window


def _rate_key(scope: dict) -> tuple[str, bool]:
    """(bucket key, is_authenticated).

    Authenticated → κλειδί το TOKEN (hash) — ΟΧΙ το IP: 20 enterprise χρήστες
    πίσω από ένα corporate NAT μοιράζονται IP αλλά όχι token. Anonymous →
    per-IP όπως πριν.
    """
    for name, value in scope.get("headers", []):
        if name == b"authorization":
            tok = value.decode("latin-1")
            if tok.lower().startswith("bearer ") and len(tok) > 24:
                digest = hashlib.sha1(tok.encode("utf-8")).hexdigest()[:24]
                return f"tok:{digest}", True
            break
    return f"ip:{get_client_ip(scope)}", False


def _sweep_if_needed() -> None:
    if len(_window) <= _SWEEP_THRESHOLD:
        return
    now = time.monotonic()
    for key in [k for k, w in _window.items() if not w or now - w[-1] > 600]:
        del _window[key]
    for key in [k for k, w in _login_failures.items() if not w or now - w[-1] > _LOGIN_EMAIL_WINDOW_SEC * 2]:
        del _login_failures[key]


def check_default_rate(key: str, limit: int | None = None) -> bool:
    """Returns True when the request is allowed under the default limit.

    ``limit`` = None → per-IP limit (anonymous). Ο caller δίνει το
    authenticated limit για token buckets.
    """
    settings = get_settings()
    if not settings.rate_limiting_enabled:
        return True
    if limit is None:
        limit = settings.rate_limit_default_per_min
    limit = max(1, limit)
    now = time.monotonic()
    w = _prune(_window.setdefault(key, deque()), now, 60.0)
    if len(w) >= limit:
        return False
    w.append(now)
    _sweep_if_needed()
    return True


def check_login_rate(client_ip: str, email: str) -> bool:
    """Strict brute-force guard applied inside the login handler.

    Per-IP: settings.rate_limit_login_per_min attempts/min.
    Per-email: _LOGIN_EMAIL_LIMIT failed attempts / 15 min (blocks
    distributed attacks against one account).
    """
    settings = get_settings()
    if not settings.rate_limiting_enabled:
        return True
    now = time.monotonic()
    ip_w = _prune(_window.setdefault(f"login:{client_ip}", deque()), now, 60.0)
    em_w = _prune(_login_failures.setdefault(email.lower(), deque()), now, _LOGIN_EMAIL_WINDOW_SEC)
    if len(ip_w) >= max(1, settings.rate_limit_login_per_min) or len(em_w) >= _LOGIN_EMAIL_LIMIT:
        return False
    ip_w.append(now)
    return True


def record_login_failure(email: str) -> None:
    now = time.monotonic()
    _login_failures.setdefault(email.lower(), deque()).append(now)


_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}

# The SPA uses inline Alpine scripts + Tailwind/Alpine CDNs, so the CSP must
# allow 'unsafe-inline' scripts and those two CDN hosts. Η στάνταρ έκδοση του
# Alpine (unpkg cdn.min.js) χρειάζεται και 'unsafe-eval' (compiled expressions) —
# χωρίς αυτό το login/όλες οι σελίδες σπάνε με EvalError. Tighten per-deployment
# via env CONTENT_SECURITY_POLICY if you self-host the JS (τότε μπορείς να
# περάσεις στο CSP build του Alpine και να βγάλεις το 'unsafe-eval').
_DEFAULT_CSP = (
    "default-src 'self'; "
    # unsafe-inline/unsafe-eval παραμένουν προσωρινά: το app έχει 100+ inline
    # scripts και Alpine standard build (eval). Τα άχρηστα CDN hosts
    # (tailwind/unpkg/jsdelivr) αφαιρέθηκαν — μόνο self-hosted assets.
    "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://www.googletagmanager.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' data: https://fonts.gstatic.com; "
    "img-src 'self' data: https:; "
    "connect-src 'self' https:; "
    "worker-src 'self' blob:; "
    "frame-ancestors 'none'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

# Report-only policy: same site rules but WITHOUT 'unsafe-eval'. This does not
# block anything; it lets us measure which pages would break before removing
# eval/inline in the enforcing policy.
_CSP_REPORT_ONLY = _DEFAULT_CSP.replace("'unsafe-eval' ", "") + (
    "; report-uri /api/public/csp-report")

_EXEMPT_PATHS = ("/api/health",)
_STATIC_PREFIXES = ("/static/", "/favicon", "/robots.txt", "/sitemap.xml",
                    "/llms.txt", "/manifest", "/apple-touch-icon")


class SecurityHeadersMiddleware:
    """Adds baseline security headers to every response (pure ASGI)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        settings = get_settings()
        headers = dict(_SECURITY_HEADERS) if settings.security_headers_enabled else {}
        if settings.hsts_enabled:
            headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if settings.security_headers_enabled and settings.content_security_policy:
            headers["Content-Security-Policy"] = settings.content_security_policy
            headers["Content-Security-Policy-Report-Only"] = (
                settings.content_security_policy.replace(
                    "'unsafe-eval' ", "").rstrip("; ")
                + "; report-uri /api/public/csp-report")
        elif settings.security_headers_enabled:
            headers["Content-Security-Policy"] = _DEFAULT_CSP
            headers["Content-Security-Policy-Report-Only"] = _CSP_REPORT_ONLY

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                existing = {k.decode("latin-1").lower() for k, _ in message.get("headers", [])}
                extra = [
                    (k.encode("latin-1"), v.encode("latin-1"))
                    for k, v in headers.items()
                    if k.lower() not in existing
                ]
                message["headers"] = message.get("headers", []) + extra
            await send(message)

        await self.app(scope, receive, send_wrapper)


class RateLimitMiddleware:
    """Sliding-window rate limit — per token (authenticated) / per IP."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        settings = get_settings()
        # Static assets & preflight ΔΕΝ μετράνε στο rate limit — αλλιώς ένα
        # βαρύ page load (20+ assets) τρώει 429 με anonymous bucket.
        method = scope.get("method", "GET")
        exempt = (
            not settings.rate_limiting_enabled
            or path.startswith(_EXEMPT_PATHS)
            or path.startswith(_STATIC_PREFIXES)
            or method in ("OPTIONS", "HEAD")
        )
        if not exempt:
            key, is_auth = _rate_key(scope)
            limit = (settings.rate_limit_authenticated_per_min if is_auth
                     else settings.rate_limit_default_per_min)
            try:
                # Shared (Mongo) counter — σωστό όριο σε ΟΛΟΥΣ τους workers.
                from backend.core.rate_limit import check_default_rate_shared

                allowed = await check_default_rate_shared(key, limit)
            except Exception:  # noqa: BLE001 — fail-open στο τοπικό counter
                allowed = check_default_rate(key, limit)
            if not allowed:
                await _send_429(send)
                return
        await self.app(scope, receive, send)


async def _send_429(send) -> None:
    body = '{"detail":"Πολλές αιτήσεις. Δοκίμασε ξανά σε λίγο."}'.encode()
    await send(
        {
            "type": "http.response.start",
            "status": 429,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("latin-1")),
                (b"retry-after", b"60"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def log_security_bootstrap() -> None:
    settings = get_settings()
    if settings.is_production and settings.cors_origins.strip() in ("", "*"):
        logger.warning(
            "PRODUCTION + CORS_ORIGINS='*' — browsers will still work but any website "
            "could call the API. Set explicit origins in .env (CORS_ORIGINS=https://...)."
        )
    if settings.is_production and settings.trusted_hosts.strip() in ("", "*"):
        logger.warning(
            "PRODUCTION + TRUSTED_HOSTS='*' — host-header attacks possible. "
            "Set TRUSTED_HOSTS=app.tendersense.gr in .env."
        )
