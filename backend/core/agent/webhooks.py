"""Webhook Registry — Φάση Β, Β1.

Ο πελάτης δηλώνει endpoint που λαμβάνει συμβάντα του πυρήνα
(π.χ. contract.expiring, approval.requested). Κάθε registration έχει
secret — τα deliveries υπογράφονται με HMAC-SHA256 (X-TenderSense-Signature).
Η ΠΑΡΑΔΟΣΗ (dispatcher) είναι το Β2 — εδώ το μητρώο + η υπογραφή.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from backend.core.web.local_fetch import _host_is_public
from backend.db.mongo import get_db

COLLECTION = "webhook_registrations"

SUPPORTED_EVENTS = {
    "event.created",
    "tender.published",
    "contract.expiring",
    "approval.requested",
    "payment.recorded",
    "authority.feedback",
    "stage_transition",
    # Private tenant events: only org-scoped registrations may subscribe.
    "payment",
    "typed_action_proposal",
    "contract_payment",
    "bid_transition",
    "contract_transition",
}

MAX_REGISTRATIONS_PER_USER = 10


class WebhookError(ValueError):
    pass


def _validate_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.netloc:
        raise WebhookError("Το webhook πρέπει να χρησιμοποιεί https")
    host = (parsed.hostname or "").strip().lower()
    if not host or host == "localhost" or host.endswith(".local"):
        raise WebhookError("Το webhook δεν επιτρέπεται σε τοπικό δίκτυο")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None and (addr.is_private or addr.is_loopback
                             or addr.is_link_local or addr.is_reserved
                             or addr.is_multicast or addr.is_unspecified):
        raise WebhookError("Το webhook δεν επιτρέπεται σε ιδιωτική IP")
    return parsed.geturl()


def _signing_material(timestamp: str, delivery_id: str, body: bytes) -> bytes:
    return f"{timestamp}.{delivery_id}.".encode() + body


def sign_payload(secret: str, timestamp: str, delivery_id: str, body: bytes) -> str:
    """HMAC-SHA256 υπογραφή — η κεφαλίδα X-TenderSense-Signature.

    Καλύπτει timestamp + delivery-id + body: ο παραλήπτης απορρίπτει
    καθυστερημένα (replay window) και διπλά (delivery-id) deliveries.
    """
    return hmac.new(secret.encode(), _signing_material(timestamp, delivery_id, body),
                    hashlib.sha256).hexdigest()


def verify_signature(secret: str, timestamp: str, delivery_id: str,
                     body: bytes, signature: str) -> bool:
    return hmac.compare_digest(
        sign_payload(secret, timestamp, delivery_id, body), signature)


async def _org_ref(org_id: Any):
    if org_id is None:
        return None
    from bson import ObjectId

    return ObjectId(str(org_id)) if ObjectId.is_valid(str(org_id)) else str(org_id)


async def register_webhook(
    *,
    user_id: Any,
    url: str,
    events: list[str],
    secret: str | None = None,
    org_id: Any = None,
) -> dict[str, Any]:
    clean_url = _validate_url(url)
    events = [e for e in events if e in SUPPORTED_EVENTS]
    if not events:
        raise WebhookError("Δεν δόθηκαν έγκυρα συμβάντα")
    from backend.core.agent.event_ledger import PRIVATE_EVENT_TYPES

    private = set(events) & PRIVATE_EVENT_TYPES
    if private and org_id is None:
        raise WebhookError(
            "Τα private events απαιτούν org-scoped webhook (Host/οργανισμός).")
    db = get_db()
    org_ref = await _org_ref(org_id)
    scope = ({"org_id": org_ref, "active": True} if org_ref is not None
             else {"user_id": user_id, "org_id": None, "active": True})
    count = await db[COLLECTION].count_documents(scope)
    if count >= MAX_REGISTRATIONS_PER_USER:
        raise WebhookError(
            f"Μέγιστο {MAX_REGISTRATIONS_PER_USER} webhooks ανά "
            f"{'οργανισμό' if org_ref is not None else 'χρήστη'}")
    duplicate = {**scope, "url": clean_url}
    existing = await db[COLLECTION].find_one(duplicate)
    if existing:
        raise WebhookError("Υπάρχει ήδη ενεργό webhook για αυτό το URL")
    doc = {
        "user_id": user_id,
        "org_id": org_ref,
        "url": clean_url,
        "events": sorted(set(events)),
        "secret": secret or secrets.token_hex(32),
        "active": True,
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }
    res = await db[COLLECTION].insert_one(doc)
    doc["id"] = str(res.inserted_id)
    return doc


async def list_registrations(user_id: Any, org_id: Any = None) -> list[dict[str, Any]]:
    db = get_db()
    org_ref = await _org_ref(org_id)
    q = ({"org_id": org_ref, "active": True} if org_ref is not None
         else {"user_id": user_id, "org_id": None, "active": True})
    cursor = db[COLLECTION].find(q)
    out = []
    async for d in cursor:
        d.pop("_id", None)
        d.pop("secret", None)
        d["user_id"] = str(d.get("user_id"))
        if d.get("org_id") is not None:
            d["org_id"] = str(d.get("org_id"))
        out.append(d)
    return out


async def deactivate_webhook(webhook_id: str, user_id: Any = None,
                             org_id: Any = None) -> bool:
    from bson import ObjectId

    if not ObjectId.is_valid(webhook_id):
        raise WebhookError("Άκυρο webhook id")
    db = get_db()
    org_ref = await _org_ref(org_id)
    q = {"_id": ObjectId(webhook_id), "active": True}
    if org_ref is not None:
        q["org_id"] = org_ref
    else:
        q["user_id"] = user_id
        q["org_id"] = None
    r = await db[COLLECTION].update_one(
        q, {"$set": {"active": False, "updated_at": datetime.now(timezone.utc)}})
    return bool(r.modified_count)


# ── Dispatcher (Β2) ─────────────────────────────────────────────────────────

DELIVERIES = "webhook_deliveries"
MAX_ATTEMPTS = 3
TIMEOUT_SECONDS = 10.0


async def _registrations_for(event_type: str,
                               org_id: Any = None) -> list[dict[str, Any]]:
    db = get_db()
    org_ref = await _org_ref(org_id)
    q: dict[str, Any] = {"active": True, "events": event_type}
    q["org_id"] = org_ref if org_ref is not None else None
    cursor = db[COLLECTION].find(q)
    return [d async for d in cursor]


async def _deliver_once(
    registration: dict[str, Any],
    payload: dict[str, Any],
) -> tuple[int, str]:
    import json
    import time
    import uuid

    import httpx

    if not _host_is_public(registration["url"]):
        raise WebhookError("Webhook target resolved to a private address")
    body = json.dumps(payload, default=str).encode()
    timestamp = str(int(time.time()))
    delivery_id = uuid.uuid4().hex
    sig = sign_payload(registration.get("secret") or "", timestamp, delivery_id, body)
    headers = {
        "Content-Type": "application/json",
        "X-TenderSense-Signature": sig,
        "X-TenderSense-Timestamp": timestamp,
        "X-TenderSense-Delivery-Id": delivery_id,
        "X-TenderSense-Event": payload.get("event_type", ""),
    }
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        resp = await client.post(registration["url"], content=body, headers=headers)
        return resp.status_code, (resp.text or "")[:200]


async def dispatch_event(event: dict[str, Any]) -> int:
    """Στέλνει ΕΝΑ event στα ενεργά webhooks που το «ακούν».

    Fail-safe: κάθε αποτυχία καταγράφεται στο deliveries audit — ΠΟΤΕ
    δεν σηκώνει exception προς τον καλούντα (ο πυρήνας δεν μπλοκάρει).
    Retries: MAX_ATTEMPTS με γραμμικό backoff.
    """
    import asyncio
    import json as _json

    from loguru import logger

    from backend.core.agent.event_ledger import (
        PRIVATE_EVENT_TYPES,
        is_public_event_type,
    )

    db = get_db()
    event_type = event.get("event_type") or ""
    org_id = event.get("org_id")
    if not is_public_event_type(event_type) and org_id is None:
        # A private event without tenant scope must never fan out.
        return 0
    regs = await _registrations_for(event_type, org_id)
    if not regs:
        return 0
    payload = {
        "event_type": event_type,
        "entity": event.get("entity"),
        "refs": event.get("refs") or [],
        "payload": event.get("payload") or {},
        "source": event.get("source"),
        "occurred_at": event.get("occurred_at").isoformat()
        if isinstance(event.get("occurred_at"), datetime) else None,
    }
    delivered = 0
    for reg in regs:
        last_status: int | None = None
        last_error = ""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                last_status, last_error = await _deliver_once(reg, payload)
                if 200 <= last_status < 300:
                    delivered += 1
                    break
            except Exception as exc:  # noqa: BLE001
                last_error = f"{type(exc).__name__}: {exc}"
            if attempt < MAX_ATTEMPTS:
                await asyncio.sleep(attempt * 2)
        ok = bool(last_status and 200 <= last_status < 300)
        await db[DELIVERIES].insert_one({
            "webhook_id": reg.get("_id"),
            "user_id": reg.get("user_id"),
            "org_id": reg.get("org_id"),
            "event_type": event_type,
            "event_fingerprint": event.get("fingerprint"),
            "status": "delivered" if ok else "failed",
            "attempts": attempt,
            "last_response_code": last_status,
            "last_error": last_error[:300],
            "created_at": datetime.now(timezone.utc),
        })
        if delivered:
            logger.info("webhook delivered {} -> {}", event_type, reg.get("url"))
    return delivered


async def dispatch_async(event: dict[str, Any]) -> None:
    """Fire-and-forget wrapper — ο record_event τον καλεί και συνεχίζει."""
    import asyncio

    try:
        from backend.core.agent.event_ledger import (
            PRIVATE_EVENT_TYPES,
            is_public_event_type,
        )

        event_type = event.get("event_type") or ""
        org_id = event.get("org_id")
        if not is_public_event_type(event_type) and org_id is None:
            return
        q: dict[str, Any] = {"active": True, "events": event_type}
        q["org_id"] = await _org_ref(org_id) if org_id is not None else None
        has_regs = await get_db()[COLLECTION].count_documents(q)
        if not has_regs:
            return
        asyncio.create_task(dispatch_event(event))
    except Exception:  # noqa: BLE001 — ποτέ δεν σπάμε τον πυρήνα
        pass
