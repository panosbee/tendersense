"""On-prem Licensing & Heartbeat (V2 §Phase J / Production Plan §0).

Το «umbilical» για on-prem εγκαταστάσεις (2k€+++ tier):
- **License**: υπογεγραμμένο token (HMAC-SHA256) με org/edition/features/
  λήξη/grace/seats. Ο on-prem server το επαληθεύει τοπικά — ΚΑΙ χωρίς internet
  δουλεύει μέχρι τη λήξη (+grace).
- **Heartbeat**: ο on-prem στέλνει ΑΝΩΝΥΜΑ counters (version/seats/usage —
  **ΠΟΤΕ mandates/documents/περιεχόμενο!**) στο κεντρικό → installs registry.

Μορφή token: base64url(payload_json) + "." + hex(hmac_sha256(secret, body))
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from typing import Any

INSTALLS_COLLECTION = "onprem_installs"


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _sign(body: str, secret: str) -> str:
    return hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()


def issue_license(*, org: str, edition: str = "tender",
                  features: list[str] | None = None, days: int = 365,
                  grace_days: int = 30, seats: int = 10,
                  secret: str = "") -> str:
    """Έκδοση υπογεγραμμένου license token."""
    now = datetime.now(timezone.utc)
    payload = {
        "org": str(org)[:120],
        "edition": str(edition)[:30],
        "features": sorted(set(features or [])),
        "seats": int(seats),
        "issued_at": now.isoformat(),
        "expires_at": (now + timedelta(days=int(days))).isoformat(),
        "grace_days": int(grace_days),
    }
    body = _b64e(json.dumps(payload, ensure_ascii=False,
                            separators=(",", ":")).encode())
    return f"{body}.{_sign(body, secret)}"


def verify_license(token: str, *, secret: str = "",
                   now: datetime | None = None) -> dict[str, Any] | None:
    """Επαλήθευση: υπογραφή + λήξη + grace. None σε κάθε αποτυχία."""
    try:
        body, sig = str(token or "").strip().split(".", 1)
    except ValueError:
        return None
    if not hmac.compare_digest(_sign(body, secret), sig):
        return None
    try:
        payload = json.loads(_b64d(body))
    except Exception:  # noqa: BLE001
        return None
    try:
        exp = datetime.fromisoformat(payload["expires_at"])
        grace = timedelta(days=int(payload.get("grace_days") or 0))
    except Exception:  # noqa: BLE001
        return None
    now = now or datetime.now(timezone.utc)
    if now > exp + grace:
        return None
    payload["in_grace"] = bool(now > exp)
    payload["days_left"] = max(0, (exp - now).days)
    return payload


def heartbeat_doc(payload: dict[str, Any] | None, *,
                  version: str = "", counters: dict[str, Any] | None = None,
                  install_id: str = "") -> dict[str, Any]:
    """Καθαρή: heartbeat doc — counters ΜΟΝΟ (ποτέ περιεχόμενο!)."""
    allowed = {"tenders", "signals", "matches", "mandates", "clients",
               "documents", "users", "ai_actions_month", "llm_cost_eur",
               "companies", "surety_opportunities"}
    safe_counters = {k: v for k, v in (counters or {}).items()
                     if k in allowed and isinstance(v, (int, float))}
    return {
        "install_id": str(install_id or (payload or {}).get("org") or
                          "unknown")[:120],
        "org": (payload or {}).get("org"),
        "edition": (payload or {}).get("edition"),
        "version": str(version)[:40],
        "seats": (payload or {}).get("seats"),
        "counters": safe_counters,
        "received_at": datetime.now(timezone.utc),
        "in_grace": bool((payload or {}).get("in_grace")),
    }


async def record_heartbeat(db: Any, doc: dict[str, Any]) -> None:
    await db[INSTALLS_COLLECTION].update_one(
        {"install_id": doc["install_id"]}, {"$set": doc}, upsert=True)


async def list_installs(db: Any) -> list[dict[str, Any]]:
    out = []
    async for d in db[INSTALLS_COLLECTION].find({}).sort("received_at", -1):
        d.pop("_id", None)
        if isinstance(d.get("received_at"), datetime):
            d["received_at"] = d["received_at"].isoformat()
        out.append(d)
    return out
