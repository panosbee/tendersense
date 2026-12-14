"""New entity / old network link finder.

The LLM proposes a relation; deterministic checks decide what is fact.
No LLM-only claim can become a verified graph edge.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from bson import ObjectId

from backend.core.investsense.link_hypotheses.models import (
    RELATIONS,
    address_key,
    context_hash,
    dedup_key,
    domain_of,
    now_utc,
    person_map,
    person_names,
    phone_digits,
    profile_facts,
    serialize_hypothesis,
)
from backend.core.market_graph.companies import normalize_vat

FINDER_TYPE = "new_entity_old_network"
PROMPT_VERSION = "new-entity-old-network-v1"
MAX_CANDIDATES = 12
MAX_LLM_CANDIDATES = 5
CACHE_TTL = timedelta(days=7)

RELATED = ("PARTNERED_WITH", "CO_BID_WITH", "SHAREHOLDER_OF",
           "SUBSIDIARY_OF", "CONTROLLED_BY")
OWNERSHIP = {"SHAREHOLDER_OF", "SUBSIDIARY_OF", "CONTROLLED_BY"}


def _f(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _date(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _company_brief(doc: dict[str, Any] | None) -> dict[str, Any]:
    doc = doc or {}
    gemi = doc.get("gemi") or {}
    persons = ((gemi.get("persons") or []) if isinstance(gemi, dict) else [])
    return {
        "vat": str(doc.get("vat") or ""),
        "name": str(doc.get("name") or ""),
        "total_eur": _f(doc.get("total_eur")),
        "n_contracts": int(doc.get("n_contracts") or 0),
        "cpv2": str(doc.get("cpv2") or ""),
        "first_at": str(doc.get("first_at") or ""),
        "incorporation_date": str(gemi.get("incorporation_date") or ""),
        "legal_type": str(gemi.get("legal_type") or ""),
        "city": str(gemi.get("city") or ""),
        "persons": [
            {
                "name": str(p.get("name") or ""),
                "role": str(p.get("role") or "")[:80],
                "pct": p.get("pct"),
            }
            for p in persons[:8] if isinstance(p, dict)
        ],
    }


def _age_years(company: dict[str, Any]) -> float | None:
    date = _date((company.get("gemi") or {}).get("incorporation_date"))
    if date is None:
        date = _date(company.get("first_at"))
    if date is None:
        return None
    return max(0.0, (now_utc() - date).days / 365.25)


def _temporal(target: dict[str, Any], candidate: dict[str, Any]) -> bool:
    target_age = _age_years(target)
    candidate_age = _age_years(candidate)
    target_n = int(target.get("n_contracts") or 0)
    candidate_n = int(candidate.get("n_contracts") or 0)
    if target_age is not None and target_age > 4:
        return False
    if candidate_age is not None and candidate_age < 5:
        return False
    return target_n <= 15 and candidate_n >= 50


def _edge_rows(
    edges: list[dict[str, Any]], target_vat: str, candidate_vat: str,
) -> list[dict[str, Any]]:
    out = []
    for edge in edges:
        a = str(edge.get("src_key") or "")
        b = str(edge.get("dst_key") or "")
        if {a, b} == {target_vat, candidate_vat}:
            out.append(edge)
    return out


def deterministic_overlap(
    target: dict[str, Any],
    candidate: dict[str, Any],
    target_profile: dict[str, Any] | None,
    candidate_profile: dict[str, Any] | None,
    edges: list[dict[str, Any]],
) -> dict[str, Any]:
    target_vat = str(target.get("vat") or "")
    candidate_vat = str(candidate.get("vat") or "")
    target_people = person_map(target)
    candidate_people = person_map(candidate)
    shared_people = sorted(set(target_people) & set(candidate_people))

    t_addr = address_key(target_profile)
    c_addr = address_key(candidate_profile)
    shared_address = bool(t_addr and c_addr and t_addr == c_addr)
    t_dom = domain_of(str((target_profile or {}).get("url") or ""))
    c_dom = domain_of(str((candidate_profile or {}).get("url") or ""))
    shared_domain = bool(t_dom and c_dom and t_dom == c_dom)
    t_phone = phone_digits(str((target_profile or {}).get("phone") or ""))
    c_phone = phone_digits(str((candidate_profile or {}).get("phone") or ""))
    shared_phone = bool(t_phone and c_phone and t_phone == c_phone)

    edge_hits = _edge_rows(edges, target_vat, candidate_vat)
    ownership = [e for e in edge_hits if e.get("relation") in OWNERSHIP]
    co_bid = [e for e in edge_hits
              if e.get("relation") in ("PARTNERED_WITH", "CO_BID_WITH")]
    temporal = _temporal(target, candidate)

    facts: list[str] = []
    score = 0
    if shared_people:
        score += 4
        facts.append("shared_person: " + ", ".join(
            str(target_people[k].get("name") or k) for k in shared_people[:3]))
    if shared_address:
        score += 4
        facts.append("shared_address: " + t_addr[:120])
    if shared_domain:
        score += 3
        facts.append("shared_domain: " + t_dom)
    if shared_phone:
        score += 2
        facts.append("shared_phone: " + c_phone)
    if ownership:
        score += 4
        facts.append("ownership_edge: " + ", ".join(
            str(e.get("relation") or "") for e in ownership[:3]))
    if co_bid:
        score += 2
        facts.append("co_bid_edge: " + ", ".join(
            str(e.get("relation") or "") for e in co_bid[:3]))
    if temporal:
        score += 2
        facts.append("temporal_new_entity")

    has_link = bool(
        shared_people or shared_address or shared_domain
        or shared_phone or ownership or co_bid
    )
    return {
        "score": score,
        "has_link": has_link,
        "shared_persons": [
            str(target_people[k].get("name") or k) for k in shared_people[:5]
        ],
        "shared_address": shared_address,
        "shared_domain": shared_domain,
        "shared_phone": shared_phone,
        "ownership_edges": [
            {
                "relation": e.get("relation"),
                "source": e.get("source"),
                "n_contracts": e.get("n_contracts"),
                "total_eur": e.get("total_eur"),
            }
            for e in ownership[:4]
        ],
        "co_bid_edges": [
            {
                "relation": e.get("relation"),
                "n_contracts": e.get("n_contracts"),
                "total_eur": e.get("total_eur"),
            }
            for e in co_bid[:4]
        ],
        "temporal": temporal,
        "facts": facts,
    }


async def _profile(db: Any, afm: str):
    return await db["company_profiles"].find_one({"afm": afm})


async def _target(db: Any, vat: str) -> tuple[dict | None, dict | None]:
    company = await db["market_companies"].find_one({"vat": vat})
    if not company:
        return None, None
    profile = await _profile(db, vat)
    return company, profile


async def _candidate_vats(db: Any, target: dict, profile: dict | None) -> list[str]:
    vat = str(target.get("vat") or "")
    out: list[str] = []

    def add(value: Any) -> None:
        v = normalize_vat(value)
        if v and v != vat and v not in out:
            out.append(v)

    names = person_names(target)
    if names:
        rows = await db["market_companies"].find(
            {"vat": {"$ne": vat}, "gemi.persons.name": {"$in": names}},
            {"vat": 1},
        ).limit(30).to_list(30)
        for row in rows:
            add(row.get("vat"))

    edges = await db["market_graph_edges"].find(
        {"$or": [{"src_key": vat}, {"dst_key": vat}],
         "relation": {"$in": list(RELATED)}},
        {"src_key": 1, "dst_key": 1, "relation": 1, "source": 1,
         "n_contracts": 1, "total_eur": 1},
    ).limit(120).to_list(120)
    for edge in edges:
        other = (str(edge.get("dst_key") or "")
                 if str(edge.get("src_key") or "") == vat
                 else str(edge.get("src_key") or ""))
        add(other)

    domain = domain_of(str((profile or {}).get("url") or ""))
    if domain:
        rows = await db["company_profiles"].find(
            {"url": {"$regex": domain, "$options": "i"}},
            {"afm": 1},
        ).limit(20).to_list(20)
        for row in rows:
            add(row.get("afm"))

    address = address_key(profile)
    if address:
        street = str((profile or {}).get("street") or "").strip()
        city = str((profile or {}).get("city") or "").strip()
        if street and city:
            rows = await db["company_profiles"].find(
                {"street": street, "city": city},
                {"afm": 1},
            ).limit(20).to_list(20)
            for row in rows:
                add(row.get("afm"))

    return out[:MAX_CANDIDATES]


async def _load_candidates(db: Any, vats: list[str]) -> list[dict]:
    if not vats:
        return []
    companies = await db["market_companies"].find(
        {"vat": {"$in": vats}}
    ).to_list(len(vats))
    profiles = await db["company_profiles"].find(
        {"afm": {"$in": vats}}
    ).to_list(len(vats))
    pmap = {str(p.get("afm")): p for p in profiles}
    return [
        {"company": c, "profile": pmap.get(str(c.get("vat")))}
        for c in companies
    ]


async def _recent_awards(db: Any, vat: str) -> list[dict]:
    rows = await db["tender_awards"].find(
        {"award_afm": vat},
        {"award_contractor": 1, "award_amount_eur": 1, "award_date": 1,
         "tender_authority": 1, "award_ada": 1, "link": 1},
    ).sort("award_date", -1).limit(5).to_list(5)
    return [
        {
            "contractor": r.get("award_contractor"),
            "amount_eur": r.get("award_amount_eur"),
            "date": str(r.get("award_date") or ""),
            "authority": r.get("tender_authority"),
            "ada": r.get("award_ada"),
            "url": r.get("link"),
        }
        for r in rows
    ]


def _llm_context(
    target: dict, candidate: dict,
    target_profile: dict | None, candidate_profile: dict | None,
    overlap: dict, awards: list[dict],
) -> str:
    return json.dumps({
        "target": _company_brief(target),
        "target_profile": profile_facts(target_profile),
        "target_recent_awards": awards,
        "candidate": _company_brief(candidate),
        "candidate_profile": profile_facts(candidate_profile),
        "deterministic_overlap": overlap,
    }, ensure_ascii=False, default=str)[:12000]


_SYSTEM = """You are a senior Greek public-procurement intelligence analyst.
You are given two company profiles and a deterministic overlap. Your job is to
propose whether the newer company may be a vehicle/affiliate/related party of
the older, established company.

RULES:
- The deterministic overlap is FACT. Do not contradict it.
- Everything else you say is a HYPOTHESIS, not fact.
- Never invent VAT numbers, people, addresses, contracts or ownership.
- If the overlap is weak, say so; do not force a relation.
- A shared person, address, domain, phone or ownership edge is a lead, not proof
  of wrongdoing.
- Return ONLY JSON.

JSON shape:
{
  "is_hypothesis": true|false,
  "relation": "vehicle|parent|subsidiary|affiliate|revolving_network|unrelated|unknown",
  "hypothesis": "1-2 sentences in Greek",
  "why": "2-4 sentences in Greek, citing only given facts",
  "confidence": 0.0-1.0,
  "evidence_gaps": ["what exact record would confirm/refute"],
  "research_queries": ["specific next searches, max 4"]
}"""


async def _llm_judge(
    target: dict, candidate: dict,
    target_profile: dict | None, candidate_profile: dict | None,
    overlap: dict, awards: list[dict],
) -> dict | None:
    from backend.core.investsense.intel_watch import _llm_json, _strip_json_obj

    user = _llm_context(
        target, candidate, target_profile, candidate_profile, overlap, awards)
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
        if relation not in RELATIONS:
            relation = "unknown"
        confidence = max(0.0, min(1.0, float(data.get("confidence") or 0)))
        gaps = data.get("evidence_gaps") if isinstance(data.get("evidence_gaps"), list) else []
        queries = data.get("research_queries") if isinstance(data.get("research_queries"), list) else []
        return {
            "is_hypothesis": bool(data.get("is_hypothesis")),
            "relation": relation,
            "hypothesis": str(data.get("hypothesis") or "")[:1200],
            "why": str(data.get("why") or "")[:2400],
            "confidence": round(confidence, 3),
            "evidence_gaps": [str(x)[:500] for x in gaps[:5] if str(x).strip()],
            "research_queries": [str(x)[:300] for x in queries[:4] if str(x).strip()],
        }
    except Exception:
        return None


def _build(
    org_id: ObjectId, target: dict, candidate: dict,
    overlap: dict, llm: dict | None, awards: list[dict],
    *, hypothesis_type: str = FINDER_TYPE, context: dict | None = None,
) -> dict | None:
    if not overlap.get("has_link"):
        return None
    strong = (
        bool(overlap["shared_persons"])
        or overlap["shared_address"]
        or bool(overlap["ownership_edges"])
    )
    exact_identifier = (
        strong or overlap["shared_domain"] or overlap["shared_phone"])
    co_bid = overlap.get("co_bid_edges") or []
    if (not exact_identifier and co_bid
            and all(e.get("relation") == "PARTNERED_WITH" for e in co_bid)):
        return None
    llm_relation = str((llm or {}).get("relation") or "unknown")
    llm_rejected = bool(
        llm and (not llm.get("is_hypothesis") or llm_relation == "unrelated"))
    if llm_rejected and not strong:
        return None
    if not strong and not llm:
        return None
    if not strong and (
        llm_relation in ("unknown", "unrelated")
        or float((llm or {}).get("confidence") or 0.0) < 0.55
    ):
        return None
    relation = llm_relation
    if relation not in RELATIONS or relation == "unrelated":
        relation = "unknown"
    confidence = float((llm or {}).get("confidence") or 0.0)
    if llm_rejected and strong:
        relation = "unknown"
        confidence = min(0.45, confidence or 0.45)
    elif not llm:
        confidence = 0.45 if overlap["score"] >= 4 else 0.30
    status = "needs_review" if strong or overlap["score"] >= 6 else "proposed"
    if not llm and not strong:
        status = "proposed"
    target_brief = _company_brief(target)
    candidate_brief = _company_brief(candidate)
    target_vat = str(target.get("vat") or "")
    candidate_vat = str(candidate.get("vat") or "")
    created = now_utc()
    hypothesis_text = (llm or {}).get("hypothesis") or (
        f"Η {candidate_brief['name']} μπορεί να είναι συνδεδεμένη με την "
        f"{target_brief['name']}."
    )
    why = (llm or {}).get("why") or (
        " Deterministic overlap: " + "; ".join(overlap["facts"]) + "."
    )
    return {
        "dedup_key": dedup_key(hypothesis_type, target_vat, candidate_vat),
        "org_id": org_id,
        "type": hypothesis_type,
        "status": status,
        "relation": relation,
        "confidence": round(confidence, 3),
        "target": target_brief,
        "candidate": candidate_brief,
        "hypothesis": hypothesis_text[:1200],
        "why": why[:2400],
        "fact_basis": overlap["facts"],
        "context": context or {},
        "evidence_gaps": (llm or {}).get("evidence_gaps") or [],
        "research_queries": (llm or {}).get("research_queries") or [],
        "verification": {
            "score": overlap["score"],
            "shared_persons": overlap["shared_persons"],
            "shared_address": overlap["shared_address"],
            "shared_domain": overlap["shared_domain"],
            "shared_phone": overlap["shared_phone"],
            "ownership_edges": overlap["ownership_edges"],
            "co_bid_edges": overlap["co_bid_edges"],
            "temporal": overlap["temporal"],
            "method": "deterministic_exact",
        },
        "materiality": {
            "target_total_eur": target_brief["total_eur"],
            "target_n_contracts": target_brief["n_contracts"],
            "candidate_total_eur": candidate_brief["total_eur"],
            "candidate_n_contracts": candidate_brief["n_contracts"],
        },
        "llm": {
            "model": "deepseek-chat",
            "prompt_version": PROMPT_VERSION,
            "used": bool(llm),
        },
        "context_hash": context_hash(
            target_vat, candidate_vat, overlap["facts"],
            (llm or {}).get("hypothesis"), (llm or {}).get("why"),
        ),
        "reviewed_at": None,
        "reviewed_by": None,
        "review_note": "",
        "note": (
            "Link hypothesis: η σχέση είναι υπό διερεύνηση, όχι γεγονός. "
            "Μόνο τα deterministic facts είναι επαληθευμένα."
        ),
        "created_at": created,
        "updated_at": created,
    }


async def collect_target(db: Any, vat: str) -> dict | None:
    vat = normalize_vat(vat)
    if not vat:
        return None
    company, profile = await _target(db, vat)
    if not company:
        return None
    awards = await _recent_awards(db, vat)
    return {
        "vat": vat,
        "company": company,
        "profile": profile,
        "awards": awards,
    }


async def run_new_entity_old_network(
    db: Any, org_id: ObjectId, vat: str, *,
    force: bool = False, max_llm: int = MAX_LLM_CANDIDATES,
) -> dict[str, Any]:
    target_data = await collect_target(db, vat)
    if not target_data:
        return {"status": "not_found", "afm": vat}
    vat = target_data["vat"]
    target = target_data["company"]
    profile = target_data["profile"]
    vats = await _candidate_vats(db, target, profile)
    candidates = await _load_candidates(db, vats)
    scored: list[tuple[int, dict, dict]] = []
    edges = await db["market_graph_edges"].find(
        {"$or": [{"src_key": vat}, {"dst_key": vat}],
         "relation": {"$in": list(RELATED)}},
        {"src_key": 1, "dst_key": 1, "relation": 1, "source": 1,
         "n_contracts": 1, "total_eur": 1},
    ).limit(120).to_list(120)
    for item in candidates:
        company = item["company"]
        overlap = deterministic_overlap(
            target, company, profile, item.get("profile"), edges)
        if not overlap.get("has_link"):
            continue
        scored.append((overlap["score"], item, overlap))
    scored.sort(key=lambda x: -x[0])

    out = []
    llm_used = 0
    for _score, item, overlap in scored:
        company = item["company"]
        candidate_vat = str(company.get("vat") or "")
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
                overlap, target_data["awards"])
            llm_used += 1
        doc = _build(org_id, target, company, overlap, llm,
                     target_data["awards"])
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
