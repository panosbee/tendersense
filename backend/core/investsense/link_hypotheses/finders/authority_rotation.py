"""Authority rotation / co-award network finder.

Finds companies that receive awards from the same authorities and are also
linked by a shared person, address, domain, ownership edge or co-bid edge.
The authority pattern is context; the exact overlap is the deterministic link.
"""

from __future__ import annotations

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
    person_names,
    serialize_hypothesis,
)
from backend.core.market_graph.companies import normalize_vat

FINDER_TYPE = "authority_rotation"
PROMPT_VERSION = "authority-rotation-v1"
MAX_AUTHORITIES = 30
MAX_PEERS_PER_AUTHORITY = 15
MAX_CANDIDATES = 20
MAX_LLM_CANDIDATES = 3

_EDGE_RELATIONS = (
    "PARTNERED_WITH", "CO_BID_WITH", "SHAREHOLDER_OF",
    "SUBSIDIARY_OF", "CONTROLLED_BY",
)


def _authority_row(edge: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": str(edge.get("dst_key") or ""),
        "label": str(edge.get("dst_label") or edge.get("dst_key") or ""),
        "contracts": int(edge.get("n_contracts") or 0),
        "total_eur": float(edge.get("total_eur") or 0),
        "first_at": str(edge.get("first_at") or ""),
        "last_at": str(edge.get("last_at") or ""),
        "sample_adam": str(edge.get("sample_adam") or ""),
    }


async def _authority_edges(db: Any, vat: str) -> list[dict[str, Any]]:
    rows = await db["market_graph_edges"].find(
        {"src_key": vat, "src_kind": "company", "dst_kind": "authority",
         "relation": "AWARDED_TO"},
        {"_id": 0, "dst_key": 1, "dst_label": 1, "n_contracts": 1,
         "total_eur": 1, "first_at": 1, "last_at": 1, "sample_adam": 1},
    ).sort("total_eur", -1).limit(30).to_list(30)
    return [_authority_row(row) for row in rows if row.get("dst_key")]


def _add_peer(
    peers: dict[str, dict[str, Any]], target_vat: str,
    authority: dict[str, Any], edge: dict[str, Any],
) -> None:
    peer_vat = normalize_vat(edge.get("src_key"))
    if not peer_vat or peer_vat == target_vat:
        return
    bucket = peers.setdefault(peer_vat, {
        "vat": peer_vat,
        "name": str(edge.get("src_label") or ""),
        "contracts": 0,
        "total_eur": 0.0,
        "authorities": [],
    })
    if not bucket["name"] and edge.get("src_label"):
        bucket["name"] = str(edge.get("src_label"))
    bucket["contracts"] += int(edge.get("n_contracts") or 0)
    bucket["total_eur"] += float(edge.get("total_eur") or 0)
    bucket["authorities"].append({
        **authority,
        "peer_contracts": int(edge.get("n_contracts") or 0),
        "peer_total_eur": float(edge.get("total_eur") or 0),
        "peer_first_at": str(edge.get("first_at") or ""),
        "peer_last_at": str(edge.get("last_at") or ""),
    })


async def _co_award_peers(
    db: Any, target_vat: str, authorities: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    peers: dict[str, dict[str, Any]] = {}
    for authority in authorities[:MAX_AUTHORITIES]:
        rows = await db["market_graph_edges"].find(
            {"dst_key": authority["key"], "dst_kind": "authority",
             "relation": "AWARDED_TO", "src_kind": "company",
             "src_key": {"$ne": target_vat}},
            {"_id": 0, "src_key": 1, "src_label": 1, "n_contracts": 1,
             "total_eur": 1, "first_at": 1, "last_at": 1},
        ).sort("total_eur", -1).limit(MAX_PEERS_PER_AUTHORITY).to_list(
            MAX_PEERS_PER_AUTHORITY)
        for edge in rows:
            _add_peer(peers, target_vat, authority, edge)
    return peers


def rank_peers(peers: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows = list(peers.values())
    rows.sort(key=lambda p: (
        len(p.get("authorities") or []),
        float(p.get("total_eur") or 0),
        int(p.get("contracts") or 0),
    ), reverse=True)
    return rows[:MAX_CANDIDATES]


def _edge_peer_vats(
    vat: str, edges: list[dict[str, Any]], peer_vats: set[str],
) -> set[str]:
    out = set()
    for edge in edges:
        a = str(edge.get("src_key") or "")
        b = str(edge.get("dst_key") or "")
        other = b if a == vat else a if b == vat else ""
        if other in peer_vats:
            out.add(other)
    return out


async def _shared_person_peer_vats(
    db: Any, target: dict[str, Any], peer_vats: set[str],
) -> set[str]:
    names = person_names(target)
    if not names or not peer_vats:
        return set()
    rows = await db["market_companies"].find(
        {"vat": {"$in": list(peer_vats)},
         "gemi.persons.name": {"$in": names}},
        {"_id": 0, "vat": 1},
    ).limit(100).to_list(100)
    return {
        normalize_vat(row.get("vat")) for row in rows if row.get("vat")
    }


async def _target_edges(db: Any, vat: str) -> list[dict[str, Any]]:
    return await db["market_graph_edges"].find(
        {"$or": [{"src_key": vat}, {"dst_key": vat}],
         "relation": {"$in": list(_EDGE_RELATIONS)}},
        {"_id": 0, "src_key": 1, "dst_key": 1, "relation": 1, "source": 1,
         "n_contracts": 1, "total_eur": 1},
    ).limit(200).to_list(200)


def _authority_facts(shared: list[dict[str, Any]]) -> list[str]:
    facts = []
    for row in shared[:4]:
        facts.append(
            "authority_co_award: {label} (target {tc} / peer {pc} contracts, "
            "€{te:,.0f} / €{pe:,.0f})".format(
                label=str(row.get("label") or row.get("key") or "")[:100],
                tc=int(row.get("contracts") or 0),
                pc=int(row.get("peer_contracts") or 0),
                te=float(row.get("total_eur") or 0),
                pe=float(row.get("peer_total_eur") or 0),
            ))
    return facts


_SYSTEM = """You are a senior Greek public-procurement and ownership analyst.
You are given a target company and a peer that both received awards from the
same public authorities, plus deterministic overlap (shared person, address,
domain, phone or ownership edge).

Decide whether they are plausibly part of a rotating contractor network or are
otherwise related parties. Co-awarding by the same authority is CONTEXT, not
proof of wrongdoing. Deterministic overlap is FACT.

RULES:
- Never invent people, VATs, authorities, contracts, amounts or ownership.
- Do not call anything collusion, bid rigging or corruption; only a hypothesis.
- If there is no exact overlap, say unrelated or unknown.
- Return ONLY JSON.

JSON shape:
{
  "is_hypothesis": true|false,
  "relation": "revolving_network|related_party|consortium|affiliate|unrelated|unknown",
  "hypothesis": "1-2 sentences in Greek",
  "why": "2-4 sentences in Greek, citing only given facts",
  "confidence": 0.0-1.0,
  "evidence_gaps": ["what exact record would confirm/refute"],
  "research_queries": ["specific next searches, max 4"]
}"""


async def _llm_judge(
    target: dict, candidate: dict,
    target_profile: dict | None, candidate_profile: dict | None,
    overlap: dict, shared: list[dict[str, Any]], awards: list[dict],
) -> dict | None:
    import json

    from backend.core.investsense.intel_watch import _llm_json, _strip_json_obj

    user = json.dumps({
        "target": _company_brief(target),
        "target_profile": target_profile or {},
        "candidate": _company_brief(candidate),
        "candidate_profile": candidate_profile or {},
        "shared_authorities": shared[:6],
        "deterministic_overlap": overlap,
        "target_recent_awards": awards[:5],
    }, ensure_ascii=False, default=str)[:14000]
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
        allowed = {"revolving_network", "related_party", "consortium",
                   "affiliate", "unrelated", "unknown"}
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


async def run_authority_rotation(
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
    authorities = await _authority_edges(db, vat)
    if not authorities:
        return {"status": "no_finding", "afm": vat,
                "reason": "Δεν βρέθηκαν αναθέσεις σε δημόσιες αρχές."}
    peers = await _co_award_peers(db, vat, authorities)
    if not peers:
        return {"status": "no_finding", "afm": vat,
                "reason": "Δεν βρέθηκαν άλλοι ανάδοχοι στις ίδιες αρχές."}
    edges = await _target_edges(db, vat)
    peer_vats = set(peers)
    linked_vats = _edge_peer_vats(vat, edges, peer_vats)
    person_vats = await _shared_person_peer_vats(db, target, peer_vats)
    ranked_vats = [row["vat"] for row in rank_peers(peers)]
    candidate_vats = list(dict.fromkeys([
        *sorted(person_vats), *sorted(linked_vats), *ranked_vats,
    ]))[:MAX_CANDIDATES]
    candidates = await _load_candidates(db, candidate_vats)
    scored: list[tuple[int, int, dict, dict, list[dict]]] = []
    for item in candidates:
        company = item["company"]
        candidate_vat = normalize_vat(company.get("vat"))
        peer = peers.get(candidate_vat)
        if not peer or not peer.get("authorities"):
            continue
        overlap = deterministic_overlap(
            target, company, profile, item.get("profile"), edges)
        if not overlap.get("has_link"):
            continue
        shared = peer["authorities"]
        overlap = {
            **overlap,
            "facts": [*overlap["facts"], *_authority_facts(shared)],
        }
        scored.append((
            len(shared), overlap["score"], item, overlap, shared))
    scored.sort(key=lambda row: (-row[1], -row[0]))
    out = []
    llm_used = 0
    for _shared_n, _score, item, overlap, shared in scored:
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
            llm = await _llm_judge(
                target, company, profile, item.get("profile"),
                overlap, shared, awards)
            llm_used += 1
        doc = _build(
            org_id, target, company, overlap, llm, awards,
            hypothesis_type=FINDER_TYPE,
            context={"authority_rotation": shared[:6]},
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
        "authorities": len(authorities),
        "candidates": len(scored),
        "hypotheses": len(out),
        "llm_used": llm_used,
        "items": out[:10],
    }


__all__ = ["rank_peers", "run_authority_rotation"]
