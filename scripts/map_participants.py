"""Enrich tender_participants with authority/CPV/date/event metadata."""
from __future__ import annotations

import asyncio
import json
from datetime import timezone

from backend.core.graph.schema import authority_node
from backend.db.mongo import get_db


def _digits(value):
    return "".join(ch for ch in str(value or "") if ch.isdigit())


async def main():
    db = get_db()
    groups = {}
    async for p in db["tender_participants"].find({}):
        groups.setdefault((p.get("tender_source"), p.get("source_id")), []).append(p)
    ops = []
    covered = 0
    for (source, sid), rows in groups.items():
        authority = cpv2 = event_at = None
        tender_id = None
        if source == "diavgeia_award":
            award = await db["awards"].find_one(
                {"ada": sid},
                {"organization_id": 1, "organization_label": 1, "cpv": 1,
                 "issue_date": 1, "award_date": 1, "tender_id": 1, "subject": 1})
            if award:
                authority = (award.get("organization_label")
                             or award.get("organization_id"))
                cpv = (award.get("cpv") or [])
                if cpv:
                    cpv2 = _digits(cpv[0])[:2]
                event_at = award.get("issue_date") or award.get("award_date")
                tender_id = award.get("tender_id")
        elif source == "contract":
            contract = await db["kimdis_contracts"].find_one(
                {"adam": sid},
                {"organization_name": 1, "organization_vat": 1, "objects": 1,
                 "contract_signed_date": 1, "refs": 1})
            if contract:
                authority = contract.get("organization_name")
                objects = contract.get("objects") or []
                for obj in objects:
                    cpvs = (obj.get("cpvs") if isinstance(obj, dict) else None) or []
                    if cpvs:
                        cpv2 = _digits(cpvs[0])[:2]
                        break
                event_at = contract.get("contract_signed_date")
                refs = contract.get("refs") or {}
                tender_id = (refs.get("notice_adam") or [None])[0] if isinstance(refs.get("notice_adam"), list) else refs.get("notice_adam")
        elif source == "kimdis":
            tender = await db["tenders"].find_one({"source_id": sid}, {"authority_name": 1, "cpv_codes": 1, "published_at": 1})
            if tender:
                authority = tender.get("authority_name")
                cpvs = tender.get("cpv_codes") or []
                if cpvs:
                    cpv2 = _digits(cpvs[0])[:2]
                event_at = tender.get("published_at")
        if not authority:
            continue
        existing = next((str(r.get("authority") or "") for r in rows
                         if r.get("authority")
                         and not str(r.get("authority")).isdigit()), None)
        if existing:
            authority = existing
        covered += 1
        authority_key = authority_node(authority) if authority else None
        for p in rows:
            ops.append((p["_id"], {
                "authority": authority, "authority_key": authority_key,
                "authority_id": (award.get("organization_id") if source == "diavgeia_award" else None),
                "cpv2": cpv2, "event_at": event_at, "tender_id": tender_id,
                "mapped_at": __import__("datetime").datetime.now(timezone.utc),
            }))
    for pid, fields in ops:
        await db["tender_participants"].update_one({"_id": pid}, {"$set": fields})
    print(json.dumps({"groups": len(groups), "covered_groups": covered,
                      "updated_rows": len(ops)}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
