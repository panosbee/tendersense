"""Shared ownership / related participants finder.

Looks at companies that co-participate in the same tender/contract and checks
for shared people, ownership, address, domain or phone. The LLM can propose a
relation; only deterministic overlap becomes fact.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from bson import ObjectId

from backend.core.investsense.link_hypotheses.finders.new_entity_old_network import (
    _build,
    _company_brief,
    _load_candidates,
    _recent_awards,
    _target,
    deterministic_overlap,
)
from backend.core.investsense.link_hypotheses.models import (
    dedup_key,
    now_utc,
    serialize_hypothesis,
)
from backend.core.market_graph.companies import normalize_vat

FINDER_TYPE = "shared_ownership"
PROMPT_VERSION = "shared-ownership-v1"
CACHE_TTL = timedelta(days=7)
MAX_CANDIDATES = 12
MAX_LLM_CANDIDATES = 3


async def _participation_context(db: Any, row: dict) -> dict[str, Any]:
    source = str(row.get("tender_source") or "")
    source_id = str(row.get("source_id") or "")
    out = {
        "source": source,
        "source_id": source_id,
        "ada": str(row.get("ada") or ""),
        "title": "",
        "authority": "",
        "amount_eur": None,
    }
    try:
        if source in ("tender", "kimdis", "eshdis"):
            doc = await db["tenders"].find_one(
                {"source_id": source_id},
                {"title": 1, "authority_name": 1, "estimated_value_eur": 1,
                 "source": 1},
            )
            if doc:
                out["title"] = str(doc.get("title") or "")[:300]
                out["authority"] = str(doc.get("authority_name") or "")[:200]
                out["amount_eur"] = doc.get("estimated_value_eur")
        elif source == "contract":
            doc = await db["kimdis_contracts"].find_one(
                {"adam": source_id},
                {"title": 1, "organization_name": 1,
                 "total_cost_without_vat": 1},
            )
            if doc:
                out["title"] = str(doc.get("title") or "")[:300]
                out["authority"] = str(doc.get("organization_name") or "")[:200]
                out["amount_eur"] = doc.get("total_cost_without_vat")
        elif source == "diavgeia_award":
            doc = await db["awards"].find_one(
                {"ada": source_id},
                {"subject": 1, "organization_label": 1, "amount_eur": 1},
            )
            if doc:
                out["title"] = str(doc.get("subject") or "")[:300]
                out["authority"] = str(doc.get("organization_label") or "")[:200]
                out["amount_eur"] = doc.get("amount_eur")
    except Exception:
        pass
    return out


async def _shared_participations(
    db: Any, vat: str,
) -> tuple[list[str], dict[str, list[dict[str, Any]]]]:
    rows = await db["tender_participants"].find(
        {"vat": vat},
        {"_id": 0, "tender_source": 1, "source_id": 1, "ada": 1},
    ).limit(80).to_list(80)
    if not rows:
        return [], {}
    others: dict[str, list[dict[str, Any]]] = {}
    seen: set[str] = set()
    for row in rows:
        source = str(row.get("tender_source") or "")
        source_id = str(row.get("source_id") or "")
        if not source or not source_id:
            continue
        try:
            peers = await db["tender_participants"].find(
                {"tender_source": source, "source_id": source_id,
                 "vat": {"$nin": [None, "", vat]}},
                {"_id": 0, "vat": 1, "name": 1, "ada": 1},
            ).limit(20).to_list(20)
        except Exception:
            continue
        context = await _participation_context(db, row)
        for peer in peers:
            other = normalize_vat(peer.get("vat"))
            if not other or other == vat:
                continue
            seen.add(other)
            bucket = others.setdefault(other, [])
            if len(bucket) < 6:
                bucket.append(context)
            if len(seen) >= MAX_CANDIDATES:
                break
        if len(seen) >= MAX_CANDIDATES:
            break
    return list(seen)[:MAX_CANDIDATES], others


_SYSTEM = """You are a senior Greek public-procurement and ownership analyst.
You are given two companies that participated in the same tender/contract, plus
deterministic overlap (shared person, address, domain, phone or ownership edge).
Decide whether they are plausibly related parties / consortium vehicles.

RULES:
- Deterministic overlap is FACT. Do not contradict it.
- Everything else is a HYPOTHESIS, not proof of bid rigging or wrongdoing.
- Never invent people, VATs, addresses, contracts or ownership.
- Shared participation alone is NOT enough for a relation; explain the overlap.
- Return ONLY JSON.

JSON shape:
{
  "is_hypothesis": true|false,
  "relation": "consortium|affiliate|related_party|unrelated|unknown",
  "hypothesis": "1-2 sentences in Greek",
  "why": "2-4 sentences in Greek, citing only given facts",
  "confidence": 0.0-1.0,
  "evidence_gaps": ["what exact record would confirm/refute"],
  "research_queries": ["specific next searches, max 4"]
}"""


async def _llm_judge(
    target: dict, candidate: dict,
    target_profile: dict | None, candidate_profile: dict | None,
    overlap: dict, participations: list[dict[str, Any]],
) -> dict | None:
    import json

    from backend.core.investsense.intel_watch import _llm_json, _strip_json_obj

    user = json.dumps({
        "target": _company_brief(target),
        "target_profile": target_profile or {},
        "candidate": _company_brief(candidate),
        "candidate_profile": candidate_profile or {},
        "shared_participations": participations[:6],
        "deterministic_overlap": overlap,
    }, ensure_ascii=False, default=str)[:12000]
    try:
        resp = await _llm_json(
            system=_SYSTEM, user=user, max_tokens=900, temperature=0.1)
        raw = str(resp.choices[0].message.content or "").strip()
        if not raw:
            return None
        data = json.loads(_strip_json_obj(raw))
        if not isinstance(data, dict):
            return None
        relation = str(data.get("relation") or "unknown").lower()
        allowed = {"consortium", "affiliate", "related_party", "unrelated", "unknown"}
        if relation not in allowed:
            relation = "unknown"
        gaps = data.get("evidence_gaps") if isinstance(data.get("evidence_gaps"), list) else []
        queries = data.get("research_queries") if isinstance(data.get("research_queries"), list) else []
        return {
            "is_hypothesis": bool(data.get("is_hypothesis")),
            "relation": relation,
            "hypothesis": str(data.get("hypothesis") or "")[:1200],
            "why": str(data.get("why") or "")[:2400],
            "confidence": round(max(0.0, min(1.0, float(data.get("confidence") or 0))), 3),
            "evidence_gaps": [str(x)[:500] for x in gaps[:5] if str(x).strip()],
            "research_queries": [str(x)[:300] for x in queries[:4] if str(x).strip()],
        }
    except Exception:
        return None


def _convert_llm(llm: dict | None) -> dict | None:
    return llm


async def run_shared_ownership(
    db: Any, org_id: ObjectId, vat: str, *,
    force: bool = False, max_llm: int = MAX_LLM_CANDIDATES,
) -> dict[str, Any]:
    vat = normalize_vat(vat)
    if not vat:
        return {"status": "not_found", "afm": vat}
    target, profile = await _target(db, vat)
    if not target:
        return {"status": "not_found", "afm": vat}
    awards = await _recent_awards(db, vat)
    other_vats, participation_map = await _shared_participations(db, vat)
    if not other_vats:
        return {"status": "no_finding", "afm": vat,
                "reason": "Δεν βρέθηκαν κοινοπραξίες ή συνεργασίες."}
    candidates = await _load_candidates(db, other_vats)
    edges = await db["market_graph_edges"].find(
        {"$or": [{"src_key": vat}, {"dst_key": vat}],
         "relation": {"$in": ["PARTNERED_WITH", "CO_BID_WITH", "SHAREHOLDER_OF",
                              "SUBSIDIARY_OF", "CONTROLLED_BY"]}},
        {"src_key": 1, "dst_key": 1, "relation": 1, "source": 1,
         "n_contracts": 1, "total_eur": 1},
    ).limit(120).to_list(120)
    scored: list[tuple[int, dict, dict, list[dict]]] = []
    for item in candidates:
        company = item["company"]
        candidate_vat = normalize_vat(company.get("vat"))
        overlap = deterministic_overlap(
            target, company, profile, item.get("profile"), edges)
        if not overlap.get("has_link"):
            continue
        scored.append((
            overlap["score"], item, overlap,
            participation_map.get(candidate_vat) or [],
        ))
    scored.sort(key=lambda x: -x[0])
    out = []
    llm_used = 0
    for _score, item, overlap, participations in scored:
        company = item["company"]
        candidate_vat = normalize_vat(company.get("vat"))
        key = dedup_key(FINDER_TYPE, vat, candidate_vat)
        existing = await db["link_hypotheses"].find_one({
            "org_id": org_id, "dedup_key": key,
        })
        if existing and not force:
            out.append(serialize_hypothesis(existing))
            continue
        llm = None
        if llm_used < max_llm:
            llm = _convert_llm(await _llm_judge(
                target, company, profile, item.get("profile"),
                overlap, participations))
            llm_used += 1
        doc = _build(
            org_id, target, company, overlap, llm, awards,
            hypothesis_type=FINDER_TYPE,
            context={"participations": participations[:6]},
        )
        if not doc:
            continue
        if existing:
            update = {
                k: v for k, v in doc.items()
                if k not in ("created_at", "reviewed_at", "reviewed_by",
                             "review_note", "status")
            }
            update["updated_at"] = now_utc()
            await db["link_hypotheses"].update_one(
                {"_id": existing["_id"], "org_id": org_id}, {"$set": update})
            doc = await db["link_hypotheses"].find_one(
                {"_id": existing["_id"], "org_id": org_id})
        else:
            res = await db["link_hypotheses"].insert_one(doc)
            doc["_id"] = res.inserted_id
        out.append(serialize_hypothesis(doc))
    return {
        "status": "ok",
        "afm": vat,
        "candidates": len(scored),
        "hypotheses": len(out),
        "llm_used": llm_used,
        "items": out[:10],
    }


__all__ = ["run_shared_ownership"]
