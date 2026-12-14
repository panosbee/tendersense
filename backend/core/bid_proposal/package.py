from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from backend.config import get_settings
from backend.core.agent.bid_audit import record_bid_event
from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.utils.hashing import save_bytes_sharded

COLLECTION = "bid_submission_packages"


def build_manifest(*, room: dict[str, Any], sections: list[dict[str, Any]],
                   gate: dict[str, Any], filename: str, size_bytes: int,
                   sha256: str, created_by: Any) -> dict[str, Any]:
    return {
        "bid_id": str(room.get("_id")),
        "tender_id": str(room.get("tender_id") or ""),
        "title": room.get("title") or "",
        "authority": room.get("authority_name") or "",
        "filename": filename,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "created_by": str(created_by),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "gate": {
            "ready": bool(gate.get("ready")),
            "mandatory": gate.get("mandatory") or 0,
            "counts": gate.get("counts") or {},
        },
        "sections": [{
            "id": str(row.get("id") or row.get("_id") or ""),
            "key": row.get("section_key") or "",
            "title": row.get("title") or "",
            "version": row.get("version") or 1,
            "status": row.get("status") or "",
            "citations": len(row.get("citations") or []),
        } for row in sections],
        "source": "bid_proposal_composer",
    }


async def store_package(*, user: Any, room: dict[str, Any],
                        sections: list[dict[str, Any]], gate: dict[str, Any],
                        content: bytes, filename: str,
                        db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    digest = hashlib.sha256(content).hexdigest()
    _, path = save_bytes_sharded(
        get_settings().upload_dir / "bid_packages", content, ext=".docx")
    manifest = build_manifest(
        room=room, sections=sections, gate=gate, filename=filename,
        size_bytes=len(content), sha256=digest, created_by=user.id)
    package_id = ObjectId()
    await db[COLLECTION].insert_one({
        "_id": package_id,
        "tenant_id": room.get("tenant_id") or user.id,
        "bid_id": room.get("_id"),
        "created_by": user.id,
        "status": "exported",
        "filename": filename,
        "sha256": digest,
        "size_bytes": len(content),
        "storage_path": str(path),
        "manifest": manifest,
        "created_at": utcnow(),
    })
    await record_bid_event(
        user_id=user.id, bid_id=room.get("_id"),
        action="proposal.exported", entity_type="submission_package",
        entity_id=str(package_id), current="exported",
        metadata={"sha256": digest, "gate": manifest["gate"],
                  "filename": filename},
    )
    return {"package_id": str(package_id), "sha256": digest,
            "size_bytes": len(content), "storage_path": str(path)}


async def list_packages(user: Any, bid_id: str,
                        db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    try:
        bid_oid = ObjectId(bid_id)
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Invalid bid id") from exc
    room = await db["bid_rooms"].find_one({"_id": bid_oid, "user_id": user.id})
    if not room:
        raise LookupError("Bid room not found")
    rows = await db[COLLECTION].find({"bid_id": bid_oid}).sort("created_at", -1).to_list(100)
    return {"bid_id": str(bid_oid), "total": len(rows), "items": [{
        "package_id": str(row.get("_id")),
        "filename": row.get("filename"),
        "sha256": row.get("sha256"),
        "size_bytes": row.get("size_bytes"),
        "created_at": row.get("created_at").isoformat() if row.get("created_at") else None,
        "manifest": row.get("manifest") or {},
    } for row in rows]}
