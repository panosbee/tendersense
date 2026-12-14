"""Authority onboarding backfill — Φάση Γ, Authority OS.

Όταν εγγράφεται φορέας, ο γράφος του είναι κενός (τα sweeps είναι
1-ήμερα). Αυτό το module φέρνει το ιστορικό του: Διαύγεια αποφάσεις
(2 έτη, φιλτραρισμένες με το όνομά του) → funding_calls/signals →
identifiers → ο γράφος του φορέα γεμίζει.
ΚΗΜΔΗΣ (συμβάσεις/πληρωμές ανά ΑΦΜ) — επόμενο βήμα.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.db.mongo import get_db

COLLECTION_STATE = "authority_backfill_jobs"


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _matches_authority(decision: dict[str, Any], authority_name: str) -> bool:
    label = decision.get("organization_label") or decision.get("organization_name") or ""
    folded_label = _fold(label)
    folded_name = _fold(authority_name)
    if not folded_name or len(folded_name) < 4 or not folded_label:
        return False
    # ο φορέας είναι το label, ή πρόθεμα/υπερσύνολο αυτού — ΟΧΙ άσχετοι
    # οργανισμοί που απλώς αναφέρονται στο κείμενο
    return (folded_label.startswith(folded_name)
            or folded_name.startswith(folded_label))


async def run_diavgeia_backfill(
    *,
    authority_name: str,
    years: int = 2,
    max_pages: int = 4,
    page_size: int = 50,
) -> dict[str, Any]:
    """Φέρνει Διαύγεια αποφάσεις του φορέα και τις κάνει funding_calls.

    Μετά: sweep_identifiers + build_projects — ο γράφος του φορέα γεμίζει.
    Επιστρέφει στατιστικά — ΠΟΤΕ δεν αλλάζει υπάρχοντα δεδομένα (append
    μόνο, dedup με ΑΔΑ).
    """
    from backend.core.diavgeia.client import search_awards

    db = get_db()
    name = (authority_name or "").strip()
    if len(name) < 4:
        raise ValueError("Το όνομα φορέα είναι πολύ σύντομο")

    decisions: list[dict[str, Any]] = []
    seen_adas: set[str] = set()

    # organization_id → label cache — το search δίνει μόνο ids, τα labels
    # έρχονται από organizations/{uid} (1 κλήση ανά uid, cached).
    org_labels: dict[str, str] = {}

    import httpx as _httpx

    async def _org_label(org_id: str) -> str | None:
        if org_id in org_labels:
            return org_labels[org_id]
        try:
            async with _httpx.AsyncClient(timeout=15.0, follow_redirects=True) as c:
                r = await c.get(
                    f"https://diavgeia.gov.gr/luminapi/opendata/organizations/{org_id}",
                    headers={"Accept": "application/json"})
                if r.status_code == 200:
                    label = r.json().get("label")
                    org_labels[org_id] = label or ""
                    return label
        except Exception:  # noqa: BLE001
            pass
        org_labels[org_id] = ""
        return None

    for page in range(max_pages):
        try:
            res = await search_awards(
                query=name, size=page_size, page=page, award_only=False,
            )
        except Exception as exc:  # noqa: BLE001 — δίκτυο/API, σταματάμε το κύμα
            break
        items = res.get("decisions") or []
        if not items:
            break
        for d in items:
            ada = d.get("ada") or d.get("decision_id")
            if not ada or ada in seen_adas:
                continue
            seen_adas.add(ada)
            org_id = str(d.get("organization_id") or "")
            org_label = d.get("organization_label") or d.get("organization_name")
            if not org_label and org_id:
                org_label = await _org_label(org_id)
            if not org_label:
                continue
            if _matches_authority({"organization_label": org_label}, name):
                d["organization_label"] = org_label
                decisions.append(d)

    inserted = 0
    skipped_existing = 0
    now = datetime.now(timezone.utc)
    for d in decisions:
        ada = d.get("ada") or d.get("decision_id")
        existing = await db["funding_calls"].find_one({"ada": ada}, {"_id": 1})
        if existing:
            skipped_existing += 1
            continue
        amount = d.get("amount_eur")
        issue_date = d.get("issue_date")
        if isinstance(issue_date, str):
            try:
                issue_date = datetime.fromisoformat(issue_date.replace("Z", "+00:00"))
            except ValueError:
                issue_date = None
        if not isinstance(issue_date, datetime):
            issue_date = now
        subject = d.get("subject") or d.get("title") or ""
        doc = {
            "ada": ada,
            "subject": subject[:500],
            "organization": d.get("organization_label") or d.get("organization_name") or name,
            "amount_eur": float(amount) if isinstance(amount, (int, float)) else None,
            "call_type": "authority_backfill",
            "issue_date": issue_date,
            "url": d.get("url") or "",
            "source": "diavgeia",
            "source_authority_backfill": True,
            "created_at": now,
            "fetched_at": now,
        }
        await db["funding_calls"].insert_one(doc)

        from backend.core.crawler.identifiers import store_document_identifiers

        try:
            await store_document_identifiers(
                "funding_calls", str(ada), subject or "")
        except Exception:  # noqa: BLE001
            pass
        inserted += 1

    # ο γράφος ξαναχτίζεται από τα νέα τεκμήρια
    graph_stats = None
    try:
        from backend.core.crawler.identifiers import sweep_identifiers

        await sweep_identifiers()
        from backend.core.agent.project_graph import build_projects_from_identifiers

        graph_stats = await build_projects_from_identifiers()
    except Exception:  # noqa: BLE001 — ο γράφος θα τα δει στον επόμενο κύκλο
        pass

    return {
        "authority": name,
        "decisions_found": len(decisions),
        "inserted": inserted,
        "skipped_existing": skipped_existing,
        "graph": graph_stats,
    }


async def run_kimdis_backfill(
    *,
    authority_name: str,
    afm: str | None = None,
    max_events: int = 500,
) -> dict[str, Any]:
    """ΚΗΜΔΗΣ ιστορικό του φορέα — συμβάσεις (με ΑΦΜ όταν υπάρχει).

    Τα contracts του φορέα γίνονται events στον πυρήνα (contract_signed)
    — append-only, idempotent. Το overview του φορέα τα διαβάζει ήδη —
    με ΑΦΜ το matching γίνεται ΑΚΡΙΒΕΣ (οργανισμοί με ίδιο όνομα/θυγατρικές).
    """
    import re
    import unicodedata

    from backend.core.agent.event_ledger import record_event

    db = get_db()
    q: dict[str, Any] = {}
    if afm and afm.strip():
        q["organization_vat"] = afm.strip()
    else:
        folded = unicodedata.normalize("NFD", authority_name or "")
        folded = "".join(c for c in folded if not unicodedata.combining(c)).lower()
        q["organization_name"] = {"$regex": re.escape(folded), "$options": "i"}

    cursor = db["kimdis_contracts"].find(
        q, {"adam": 1, "title": 1, "contractors": 1,
            "contract_budget": 1, "total_cost_without_vat": 1,
            "contract_signed_date": 1}).limit(max_events)
    recorded = 0
    total_value = 0.0
    seen = 0
    async for c in cursor:
        seen += 1
        adam = str(c.get("adam") or "")
        value = c.get("contract_budget") or c.get("total_cost_without_vat")
        if isinstance(value, (int, float)):
            total_value += float(value)
        if not adam:
            continue
        fp = await record_event(
            event_type="contract_signed",
            entity=f"authority:{authority_name}",
            refs=[adam],
            payload={
                "title": str(c.get("title") or "")[:200],
                "contractors": [str(x) for x in (c.get("contractors") or [])][:10],
                "value_eur": value,
                "signed_at": c.get("contract_signed_date").isoformat()
                if isinstance(c.get("contract_signed_date"), datetime) else None,
                "source": "kimdis_backfill",
            },
            source="kimdis_backfill",
        )
        if fp:
            recorded += 1
    return {
        "authority": authority_name,
        "afm": afm,
        "contracts_seen": seen,
        "events_recorded": recorded,
        "total_value_eur": round(total_value, 2),
    }


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def start_backfill(
    user_id: Any,
    authority_name: str,
    years: int = 2,
    afm: str | None = None,
) -> str:
    """Ξεκινά background backfill (Διαύγεια + ΚΗΜΔΗΣ) — επιστρέφει job id."""
    import asyncio

    db = get_db()
    job = {
        "user_id": user_id,
        "authority_name": authority_name,
        "status": "running",
        "started_at": _now(),
        "finished_at": None,
        "result": None,
        "error": None,
    }
    res = await db[COLLECTION_STATE].insert_one(job)
    job_id = str(res.inserted_id)

    async def _runner() -> None:
        try:
            diavgeia = await run_diavgeia_backfill(
                authority_name=authority_name, years=years)
            kimdis = await run_kimdis_backfill(
                authority_name=authority_name, afm=afm)
            await db[COLLECTION_STATE].update_one(
                {"_id": res.inserted_id},
                {"$set": {"status": "completed",
                          "result": {"diavgeia": diavgeia, "kimdis": kimdis},
                          "finished_at": _now()}})
        except Exception as exc:  # noqa: BLE001
            await db[COLLECTION_STATE].update_one(
                {"_id": res.inserted_id},
                {"$set": {"status": "failed", "error": str(exc),
                          "finished_at": _now()}})

    asyncio.create_task(_runner())
    return job_id


async def backfill_status(user_id: Any) -> dict[str, Any]:
    db = get_db()
    doc = await db[COLLECTION_STATE].find_one(
        {"user_id": user_id}, sort=[("started_at", -1)])
    if not doc:
        return {"status": "idle"}
    out = {}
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
