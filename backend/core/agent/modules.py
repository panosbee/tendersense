"""Module Registry — Φάση Δ, Δ1. Η βάση του «οικοσυστήματος».

Τρίτοι πάροχοι (και εμείς) καταχωρούν modules που μιλάνε το Action
Protocol. Κάθε module: slug, manifest, action_protocol_version — η
εκδοχή του ABI που μιλάει. Αυτό προετοιμάζει το marketplace (Φάση Δ)
και το partner program (Φάση Ε).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from backend.db.mongo import get_db

COLLECTION = "modules"

CURRENT_PROTOCOL_VERSION = "1.0"


class ModuleError(ValueError):
    pass


class ModuleNotFound(ModuleError):
    pass


class ModuleForbidden(ModuleError):
    pass


def validate_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Επικυρώνει manifest — slug/name/version/actions. Pure."""
    slug = (manifest.get("slug") or "").strip()
    if not slug or not all(c.isalnum() or c in "-_" for c in slug):
        raise ModuleError("Το slug πρέπει να είναι αλφαριθμητικό (a-z0-9-_)")
    name = (manifest.get("name") or "").strip()
    if not name:
        raise ModuleError("Το name είναι υποχρεωτικό")
    actions = manifest.get("actions") or []
    if not isinstance(actions, list) or not actions:
        raise ModuleError("Χρειάζεται τουλάχιστον μία action")
    for a in actions[:50]:
        if not isinstance(a, dict) or not (a.get("action") or "").strip():
            raise ModuleError("Κάθε action χρειάζεται όνομα")
    return {
        "slug": slug,
        "name": name[:120],
        "description": (manifest.get("description") or "")[:500],
        "author": (manifest.get("author") or "partner")[:120],
        "version": (manifest.get("version") or "0.1.0")[:30],
        "action_protocol_version": (manifest.get("action_protocol_version")
                                    or CURRENT_PROTOCOL_VERSION)[:10],
        "actions": actions[:50],
        "webhook_url": (manifest.get("webhook_url") or "")[:300],
    }


async def register_module(
    *,
    user_id: Any,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    clean = validate_manifest(manifest)
    db = get_db()
    existing = await db[COLLECTION].find_one({"slug": clean["slug"]})
    if existing and str(existing.get("user_id")) != str(user_id):
        raise ModuleError("Το slug ανήκει ήδη σε άλλον πάροχο")
    now = datetime.now(timezone.utc)
    doc = {
        **clean,
        "user_id": user_id,
        "enabled": True,
        "updated_at": now,
    }
    await db[COLLECTION].update_one(
        {"slug": clean["slug"], "user_id": user_id},
        {"$set": doc, "$setOnInsert": {"created_at": now}},
        upsert=True,
    )
    fresh = await db[COLLECTION].find_one({"slug": clean["slug"], "user_id": user_id})
    return _clean(fresh)


async def list_modules(enabled_only: bool = True, limit: int = 50) -> list[dict[str, Any]]:
    q: dict[str, Any] = {"enabled": True} if enabled_only else {}
    db = get_db()
    cursor = db[COLLECTION].find(q).sort("created_at", -1).limit(limit)
    return [_clean(d) async for d in cursor]


async def get_module(slug: str, *, enabled_only: bool = True) -> dict[str, Any] | None:
    """Raw module document (keeps owner id) — internal use, not public."""
    q: dict[str, Any] = {"slug": (slug or "").strip()}
    if enabled_only:
        q["enabled"] = True
    return await get_db()[COLLECTION].find_one(q)


def find_action(module: dict[str, Any], action: str) -> dict[str, Any] | None:
    """Resolve an action strictly from the registered manifest."""
    name = (action or "").strip()
    for item in module.get("actions") or []:
        if isinstance(item, dict) and str(
                item.get("action") or "").strip() == name:
            return item
    return None


def _object_id(value: Any) -> Any:
    from bson import ObjectId

    if isinstance(value, str) and ObjectId.is_valid(value):
        return ObjectId(value)
    return value


async def propose_module_action(
    *,
    key: dict[str, Any],
    slug: str,
    action: str,
    entity: str,
    reason: str,
    evidence: list[str] | None = None,
    confidence: float | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Turn an external module action into a typed action proposal.

    This endpoint is intentionally not an executor. Every module action is
    proposed to the module owner's org and requires human approval.
    """
    from backend.core.agent.typed_actions import propose_action
    from backend.db.repositories.organization_repo import is_member

    if not key or not key.get("org_key") or not key.get("org_id"):
        raise ModuleForbidden("Module actions require an org-scoped API key")
    module = await get_module(slug)
    if module is None:
        raise ModuleNotFound("Module not found or disabled")
    definition = find_action(module, action)
    if definition is None:
        raise ModuleNotFound("Action not declared in module manifest")
    owner_id = module.get("user_id")
    if owner_id is None:
        raise ModuleForbidden("Module has no owner")
    org_id = key["org_id"]
    if not await is_member(_object_id(org_id), _object_id(owner_id)):
        raise ModuleForbidden("Module owner is not a member of this organization")
    if not (entity or "").strip():
        raise ModuleError("entity is required")
    if not (reason or "").strip():
        raise ModuleError("reason is required")
    context = context or {}
    try:
        encoded = json.dumps(context, ensure_ascii=False, default=str)
    except (TypeError, ValueError) as exc:
        raise ModuleError("context must be JSON-serializable") from exc
    if len(encoded.encode("utf-8")) > 20_000:
        raise ModuleError("context is too large (max 20KB)")
    key_doc = key.get("key") if isinstance(key.get("key"), dict) else {}
    payload = {
        "module_slug": module.get("slug"),
        "module_action": action,
        "module_version": module.get("version"),
        "module_action_definition": definition,
        "context": context,
        "api_key_prefix": key_doc.get("prefix") or key.get("prefix"),
    }
    return await propose_action(
        user_id=owner_id,
        action="MODULE_ACTION",
        entity=entity[:200],
        reason=reason[:1000],
        evidence=[str(x)[:500] for x in (evidence or [])[:50]],
        confidence=confidence,
        proposed_by=f"module:{module.get('slug')}",
        payload=payload,
        org_id=org_id,
    )


def _clean(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if k == "_id":
            out["id"] = str(v)
        elif k == "user_id":
            out["user_id"] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out
