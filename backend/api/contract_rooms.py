"""Contract Room API — Φάση Γ2. Supplier-only (Ε5)."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from backend.core.agent.contract_room import (
    ContractRoomError,
    add_guarantee,
    add_obligation,
    add_payment,
    create_contract_room,
    get_contract_room,
    list_contract_rooms,
    set_obligation_done,
    transition_contract,
)
from backend.deps import require_supplier
from backend.models.user import User

router = APIRouter(prefix="/api/contract-rooms", tags=["contract-rooms"])


class ContractCreate(BaseModel):
    bid_room_id: str
    signed_at: datetime | None = None
    value_eur: float | None = None
    margin_pct: float | None = None


class ObligationAdd(BaseModel):
    title: str
    due_at: datetime


class ObligationDone(BaseModel):
    obligation_id: str
    done: bool


class PaymentAdd(BaseModel):
    amount_eur: float
    invoice_no: str | None = None
    paid_at: datetime | None = None


class GuaranteeAdd(BaseModel):
    guarantee_type: str
    amount_eur: float
    expires_at: datetime


class ContractTransition(BaseModel):
    to_stage: str


@router.post("", status_code=201)
async def contract_rooms_create(
    payload: ContractCreate,
    user: User = Depends(require_supplier),
):
    """«Convert Winning Bid → Contract Room» — από Bid Room submitted/won."""
    try:
        return await create_contract_room(
            user_id=user.id,
            bid_room_id=payload.bid_room_id,
            signed_at=payload.signed_at,
            value_eur=payload.value_eur,
            margin_pct=payload.margin_pct,
        )
    except ContractRoomError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("")
async def contract_rooms_list(
    limit: int = Query(default=50, ge=1, le=100),
    user: User = Depends(require_supplier),
):
    return {"items": await list_contract_rooms(user.id, limit=limit)}


@router.get("/{contract_id}")
async def contract_rooms_get(
    contract_id: str,
    user: User = Depends(require_supplier),
):
    try:
        return await get_contract_room(contract_id, user.id)
    except ContractRoomError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/{contract_id}/obligations", status_code=201)
async def contract_obligation_add(
    contract_id: str,
    payload: ObligationAdd,
    user: User = Depends(require_supplier),
):
    try:
        return await add_obligation(contract_id, user.id, payload.title, payload.due_at)
    except ContractRoomError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.patch("/{contract_id}/obligations")
async def contract_obligation_done(
    contract_id: str,
    payload: ObligationDone,
    user: User = Depends(require_supplier),
):
    try:
        return await set_obligation_done(
            contract_id, user.id, payload.obligation_id, payload.done)
    except ContractRoomError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{contract_id}/payments", status_code=201)
async def contract_payment_add(
    contract_id: str,
    payload: PaymentAdd,
    user: User = Depends(require_supplier),
):
    try:
        return await add_payment(
            contract_id, user.id, payload.amount_eur,
            invoice_no=payload.invoice_no, paid_at=payload.paid_at)
    except ContractRoomError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{contract_id}/guarantees", status_code=201)
async def contract_guarantee_add(
    contract_id: str,
    payload: GuaranteeAdd,
    user: User = Depends(require_supplier),
):
    try:
        return await add_guarantee(
            contract_id, user.id, payload.guarantee_type,
            payload.amount_eur, payload.expires_at)
    except ContractRoomError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{contract_id}/transition")
async def contract_transition(
    contract_id: str,
    payload: ContractTransition,
    user: User = Depends(require_supplier),
):
    """Μετάβαση: active↔modified, expiring→renewed/ended — με εγκρίσεις."""
    try:
        return await transition_contract(
            contract_id, user.id, payload.to_stage, approved_by=str(user.id))
    except ContractRoomError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
