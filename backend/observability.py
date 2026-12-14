"""Observability — Sentry init με GDPR-safe redaction (no-op χωρίς DSN).

Ενεργοποιείται μόνο αν υπάρχει `SENTRY_DSN` στο περιβάλλον. Πριν από
κάθε αποστολή:
- κανένα request body (`max_request_body_size="never"`),
- `send_default_pii=False`,
- redaction σε headers/extra/contexts/breadcrumbs (Authorization,
  API keys, cookies + pattern-based secrets μέσω logging_setup).
"""
from __future__ import annotations

import os
import re
from typing import Any

SENSITIVE_HEADERS = {
    "authorization", "x-api-key", "x-tendersense-key", "cookie",
    "set-cookie", "proxy-authorization",
}
_SENSITIVE_KEY_RX = re.compile(
    r"(password|secret|token|api[_-]?key|apikey|cookie|authorization)",
    re.IGNORECASE)
_MAX_DEPTH = 6


def _scrub_value(value: Any, depth: int = 0) -> Any:
    from backend.logging_setup import redact_secrets

    if depth > _MAX_DEPTH:
        return "***"
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, val in value.items():
            lower = str(key).lower()
            if (lower in SENSITIVE_HEADERS
                    or _SENSITIVE_KEY_RX.search(lower)):
                out[key] = "***"
            else:
                out[key] = _scrub_value(val, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_scrub_value(v, depth + 1) for v in value[:50]]
    return value


def scrub_event(event: dict[str, Any],
                hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Pure: redaction πριν την αποστολή στο Sentry."""
    for key in ("request", "extra", "contexts", "breadcrumbs", "tags",
                "user"):
        if key in event:
            event[key] = _scrub_value(event[key])
    return event


def init_sentry() -> dict[str, Any]:
    """Init μόνο με DSN· αλλιώς no-op με λόγο (testable)."""
    dsn = (os.environ.get("SENTRY_DSN") or "").strip()
    if not dsn:
        return {"enabled": False, "reason": "SENTRY_DSN not set"}
    try:
        import sentry_sdk

        sentry_sdk.init(
            dsn=dsn,
            environment=os.environ.get("SENTRY_ENVIRONMENT", "production"),
            release=os.environ.get("SENTRY_RELEASE") or None,
            traces_sample_rate=0.0,
            send_default_pii=False,
            max_request_body_size="never",
            before_send=scrub_event,
        )
        return {"enabled": True}
    except Exception as exc:  # noqa: BLE001
        return {"enabled": False, "reason": type(exc).__name__}
