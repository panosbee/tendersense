"""📥 Inbox προκηρύξεων — upload PDF/κείμενο → ανάλυση → matches."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import Response

from backend.api.investsense import _not_found
from backend.deps import current_org, require_active_license
from backend.models.user import User

router = APIRouter(prefix="/api/inbox", tags=["inbox"])


@router.post("/upload", status_code=202)
async def inbox_upload(
    file: UploadFile = File(...),
    user: User = Depends(require_active_license),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """Ανέβασε διακήρυξη (PDF/TXT, ≤20MB) → background ανάλυση + matches."""
    from backend.core.inbox import create_document, schedule_processing
    from backend.db.mongo import get_db

    data = await file.read()
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Κενό αρχείο.")
    db = get_db()
    org_id = None
    if org is not None:
        try:
            from backend.db.repositories import organization_repo

            if await organization_repo.is_member(org["_id"], user.id):
                org_id = org["_id"]
        except Exception:  # noqa: BLE001
            org_id = None
    res = await create_document(
        db, user_id=user.id, org_id=org_id,
        filename=file.filename or "upload.pdf", data=data)
    if not res.get("ok"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            res.get("reason") or "Αποτυχία αποστολής.")
    schedule_processing(db, res["id"])
    return {"ok": True, "id": res["id"], "status": "processing"}


@router.get("")
async def inbox_list(
    limit: int = 30,
    user: User = Depends(require_active_license),
) -> dict[str, Any]:
    from backend.core.inbox import list_documents
    from backend.db.mongo import get_db

    return await list_documents(get_db(), user_id=user.id, limit=limit)


@router.get("/{doc_id}")
async def inbox_get(
    doc_id: str,
    user: User = Depends(require_active_license),
) -> dict[str, Any]:
    from bson import ObjectId

    from backend.db.mongo import get_db

    try:
        oid = ObjectId(doc_id)
    except Exception:  # noqa: BLE001
        raise _not_found("Έγγραφο")
    doc = await get_db()["inbox_documents"].find_one(
        {"_id": oid, "user_id": user.id},
        {"_id": 0, "text": 0})
    if not doc:
        raise _not_found("Έγγραφο")
    for k in ("created_at", "processed_at"):
        if hasattr(doc.get(k), "isoformat"):
            doc[k] = doc[k].isoformat()
    return doc


@router.delete("/{doc_id}", status_code=204, response_class=Response)
async def inbox_delete(
    doc_id: str,
    user: User = Depends(require_active_license),
) -> Response:
    from bson import ObjectId

    from backend.db.mongo import get_db

    try:
        oid = ObjectId(doc_id)
    except Exception:  # noqa: BLE001
        raise _not_found("Έγγραφο")
    res = await get_db()["inbox_documents"].delete_one(
        {"_id": oid, "user_id": user.id})
    if not res.deleted_count:
        raise _not_found("Έγγραφο")
    return Response(status_code=204)
