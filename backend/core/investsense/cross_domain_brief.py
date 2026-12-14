"""Cross-domain exposure brief driven by live signal spikes.

Scenario definitions are taxonomy, not default news cards. A card is emitted
only when the existing deterministic spike engine finds a matching term in the
current signal corpus. Contract exposure is then measured for the client's
group and, where available, linked to the group's financial basis.
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

from backend.core.investsense.spikes import detect_spikes
import hashlib

CARD_COLLECTION = "cross_domain_cards"
FEEDBACK_COLLECTION = "cross_domain_feedback"
OUTCOMES = ("won", "lost", "renewed", "not_renewed", "no_bid", "no_action")

SCENARIOS: list[dict[str, Any]] = [
    {
        "key": "ai_capex_correction",
        "title": "AI / tech capex correction",
        "domains": ["economic", "technology", "market"],
        "keywords": ["ai bubble", "ai capex", "ai spending",
                     "artificial intelligence", "τεχνητη νοημοσ",
                     "data center", "data centre", "ημιαγωγ", "cloud",
                     "cds", "tech sell"],
        "gkg_theme": "ECON_STOCKMARKET",
        "cpv_prefixes": ["30", "32", "48", "72"],
        "summary": ("AI/tech valuations and capex are being repriced. "
                    "Watch IT, hardware, data-centre and public-sector "
                    "technology exposure, not the headline index."),
        "sources": [
            {"label": "Guardian — tech sell-off", "url": "https://www.theguardian.com/technology/2026/oct/30/tech-stocks-drop-earnings-report"},
            {"label": "BBC — AI spending", "url": "https://www.bbc.com/news/articles/cvwy72e0n72yo"},
            {"label": "CNBC — AI stock selloff", "url": "https://www.cnbc.com/2026/10/30/ai-stocks-selloff-ai-spending-returns.html"},
        ],
    },
    {
        "key": "institutional_poland",
        "title": "Poland institutional risk",
        "domains": ["political", "geopolitical", "social", "economic"],
        "keywords": ["πολων", "poland", "συνταγματικ", "δικαστηρ",
                     "πραξικοπ", "coup", "warsaw"],
        "country": "PL",
        "gkg_theme": "POLITICAL",
        "cpv_prefixes": ["35", "75", "85"],
        "summary": ("Constitutional-court standoff in Poland, with coup claims "
                    "and police deployment. Treat the event as real and the "
                    "coup label as contested; map country and EU exposure."),
        "sources": [
            {"label": "BBC — Poland court standoff", "url": "https://www.bbc.com/news/articles/crz9824d5e88o"},
            {"label": "Guardian — Poland court", "url": "https://www.theguardian.com/world/2026/oct/31/riot-police-deployed-to-polands-constitutional-court-after-judge-suspended"},
            {"label": "Reuters — president returns", "url": "https://www.reuters.com/world/africa/polish-president-turns-back-senegal-trip-top-court-chief-suspended-2026-10-30/"},
        ],
    },
    {
        "key": "civil_preparedness",
        "title": "Civil preparedness / food-water",
        "domains": ["social", "political", "economic", "climate"],
        "keywords": ["τροφιμ", "νερο", "νερου", "water", "αποθεμ",
                     "stockpil", "ετοιμοτητ", "εφοδιασμ", "ελλειψ",
                     "emergency kit"],
        "gkg_theme": "ENV_WATER",
        "cpv_prefixes": ["15", "41", "09", "31"],
        "summary": ("Several governments have updated 72-hour/emergency "
                    "preparedness advice for food, water and essentials. "
                    "The opportunity is resilience procurement, not panic."),
        "sources": [
            {"label": "GOV.UK — Be Ready", "url": "https://www.gov.uk/government/news/households-encouraged-to-take-small-simple-steps-to-stay-prepared-in-an-emergency"},
            {"label": "European Commission — preparedness", "url": "https://commission.europa.eu/topics/preparedness_en"},
            {"label": "Newsweek — country map", "url": "https://www.newsweek.com/map-shows-countries-urging-residents-to-stockpile-food-12629524"},
        ],
    },
    {
        "key": "hybrid_cyber",
        "title": "Hybrid / cyber infrastructure risk",
        "domains": ["cyber", "geopolitical", "social"],
        "keywords": ["κυβερνο", "cyber", "ransomware", "υβριδικ",
                     "υποδομ", "sabotage", "hybrid warfare"],
        "gkg_theme": "CYBER",
        "cpv_prefixes": ["35"],
        "summary": ("Hybrid warfare, sabotage and cyber risk are increasingly "
                    "linked to critical infrastructure and supply chains. "
                    "Check cyber, communications and resilience exposure."),
        "sources": [
            {"label": "Fortune — FORTRESS / Be Ready", "url": "https://fortune.com/2026/10/26/pentagon-fortress-bases-90-days-off-grid-uk-be-ready-stockpile/"},
            {"label": "GOV.UK — emergency advice", "url": "https://www.gov.uk/government/news/households-encouraged-to-take-small-simple-steps-to-stay-prepared-in-an-emergency"},
        ],
    },
]



def _card_id(org_id: Any, key: str, trigger: dict[str, Any],
             entities: list[dict[str, Any]]) -> str:
    raw = "|".join([
        str(org_id or "none"), key,
        str(trigger.get("term") or ""),
        str(trigger.get("_matched_sample") or ""),
        ",".join(str(e.get("vat") or "") for e in entities),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^0-9a-zα-ω]+", " ", text).split())


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _money(value: Any) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _cpv_query(prefixes: list[str]) -> list[dict[str, Any]]:
    return [{"cpvs": {"$regex": "^" + re.escape(p)}} for p in prefixes]


def _matching_spike(spikes: list[dict[str, Any]],
                    keywords: list[str]) -> dict[str, Any] | None:
    wanted = [_norm(k) for k in keywords if _norm(k)]
    for spike in spikes:
        term = _norm(spike.get("term"))
        samples = [str(x) for x in (spike.get("sample_titles") or [])]
        for keyword in wanted:
            if keyword and keyword in term:
                return {**spike, "_matched_keyword": keyword,
                        "_matched_sample": samples[0] if samples else None}
            for sample in samples:
                if keyword and keyword in _norm(sample):
                    return {**spike, "_matched_keyword": keyword,
                            "_matched_sample": sample}
    return None


def _exposure_match(vats: set[str], prefixes: list[str],
                    now: datetime | None = None) -> dict[str, Any]:
    current = now or datetime.now(timezone.utc)
    return {
        "$and": [
            {"$or": [
                {"contractors.vat_number": {"$in": sorted(vats)}},
                {"organization_vat": {"$in": sorted(vats)}},
            ]},
            {"$or": _cpv_query(prefixes)},
            {"cancelled": {"$ne": True}},
            {"status": {"$nin": ["cancelled", "canceled"]}},
            {"$or": [
                {"computed_expiry": {"$gte": current}},
                {"$and": [
                    {"computed_expiry": {"$in": [None]}},
                    {"days_until_expiry": {"$gte": 0}},
                ]},
            ]},
        ],
    }


def _evidence_strength(
    trigger: dict[str, Any],
    entities: list[dict[str, Any]],
    exposure: dict[str, Any],
    source_at: datetime | None,
) -> tuple[float, dict[str, Any]]:
    """Deterministic evidence score, explicitly not a probability."""
    count = min(1.0, float(trigger.get("count_7d") or 0) / 20.0)
    surge = min(1.0, max(0.0, float(trigger.get("surge") or 0) - 1.0) / 4.0)
    sources = min(1.0, float(trigger.get("sources") or 0) / 8.0)
    signal = round(0.45 * count + 0.30 * surge + 0.25 * sources, 4)
    entity = round(max(
        (float(e.get("link_confidence") or 0) for e in entities), default=0.0
    ), 4)
    contracts = int((exposure or {}).get("contracts") or 0)
    exposure_part = round(min(1.0, math.log1p(contracts) / math.log1p(10)), 4)
    if source_at is None:
        recency = 0.3
    else:
        current = datetime.now(timezone.utc)
        when = source_at if source_at.tzinfo else source_at.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (current - when).total_seconds() / 86400.0)
        recency = 1.0 if age_days <= 7 else (0.5 if age_days <= 30 else 0.2)
    score = round(min(0.95, 0.45 * signal + 0.25 * entity
                       + 0.20 * exposure_part + 0.10 * recency), 4)
    return score, {
        "method": "deterministic-evidence-v1",
        "signal": signal,
        "entity_link": entity,
        "contract_exposure": exposure_part,
        "source_recency": recency,
        "not_probability": True,
    }


async def _exposure(db: Any, vats: set[str],
                    prefixes: list[str]) -> dict[str, Any]:
    if not vats or not prefixes:
        return {"contracts": 0, "value_eur": 0.0, "authorities": [],
                "samples": []}
    match = _exposure_match(vats, prefixes)

    agg = await db["bi_contract_expiries"].aggregate([
        {"$match": match},
        {"$group": {
            "_id": None,
            "contracts": {"$sum": 1},
            "value": {"$sum": "$total_cost_with_vat"},
        }},
    ]).to_list(1)
    row = agg[0] if agg else {}
    authorities = await db["bi_contract_expiries"].aggregate([
        {"$match": match},
        {"$group": {"_id": "$organization_name", "n": {"$sum": 1}}},
        {"$sort": {"n": -1}},
        {"$limit": 3},
    ]).to_list(3)
    samples = await db["bi_contract_expiries"].find(
        match,
        {"adam": 1, "title": 1, "organization_name": 1,
         "total_cost_with_vat": 1, "computed_expiry": 1,
         "days_until_expiry": 1, "cpvs": 1},
    ).sort("computed_expiry", 1).limit(3).to_list(3)
    return {
        "contracts": int(row.get("contracts") or 0),
        "value_eur": _money(row.get("value")),
        "authorities": [
            {"name": r.get("_id"), "contracts": int(r.get("n") or 0)}
            for r in authorities if r.get("_id")
        ],
        "samples": [{
            "adam": s.get("adam"),
            "title": (s.get("title") or "")[:160],
            "authority": s.get("organization_name"),
            "value_eur": _money(s.get("total_cost_with_vat")),
            "expires_at": _iso(s.get("computed_expiry")),
            "days_until_expiry": s.get("days_until_expiry"),
        } for s in samples],
    }



def _phrases(text: str) -> list[str]:
    pattern = re.compile(
        r"\b(?:[A-Z\u0391-\u03A9\u0386\u0388-\u038F][\w.-]{2,})"
        r"(?:\s+(?:[A-Z\u0391-\u03A9\u0386\u0388-\u038F][\w.-]{2,})){0,4}"
    )
    out: list[str] = []
    for match in pattern.findall(text or ""):
        phrase = match.strip(" .,:;()[]")
        parts = phrase.split()
        variants = [phrase]
        for i in range(1, len(parts)):
            suffix = " ".join(parts[i:])
            if len(suffix.split()) >= 2:
                variants.append(suffix)
        for variant in variants:
            if (len(variant) >= 4 and len(variant.split()) >= 2
                    and variant.casefold() not in {
                        "data center", "data centre", "ai", "cyber",
                    }
                    and variant not in out):
                out.append(variant)
    return out[:20]



def _tokens(value: Any) -> set[str]:
    return {t for t in _norm(value).split() if len(t) >= 3}


async def _source_time(db: Any, sample: str) -> datetime | None:
    if not sample:
        return None
    row = await db["intel_watch_hits"].find_one(
        {"text": {"$regex": re.escape(sample[:80]), "$options": "i"}},
        {"collected_at": 1, "created_at": 1},
    )
    if not row:
        return None
    value = row.get("collected_at") or row.get("created_at")
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if value:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None

async def _signal_entities(db: Any, sample: str,
                           vats: set[str],
                           source_at: datetime | None = None) -> list[dict[str, Any]]:
    if not sample:
        return []
    found: dict[str, dict[str, Any]] = {}
    for phrase in _phrases(sample):
        first = phrase.split()[0] if phrase.split() else phrase
        rx = re.escape(first[:40])
        rows = await db["market_companies"].find(
            {"$or": [
                {"name": {"$regex": "^" + rx, "$options": "i"}},
                {"aliases": {"$regex": "^" + rx, "$options": "i"}},
            ]},
            {"vat": 1, "name": 1, "aliases": 1, "total_eur": 1},
        ).sort("total_eur", -1).limit(8).to_list(8)
        normalized = _norm(phrase)
        phrase_tokens = _tokens(phrase)
        for row in rows:
            vat = str(row.get("vat") or "").strip()
            if not vat or vat in found:
                continue
            names = [row.get("name")] + list(row.get("aliases") or [])
            candidate_norm = [_norm(n) for n in names if n]
            candidate_tokens = set().union(*[_tokens(n) for n in names]) if names else set()
            overlap = phrase_tokens & candidate_tokens
            ratio = len(overlap) / max(1, len(phrase_tokens))
            exact_alias = any(normalized and (normalized in n or n in normalized)
                              for n in candidate_norm)
            if not exact_alias and not (len(overlap) >= 2 and ratio >= 0.6):
                continue
            fin = await db["invest_financials"].find_one(
                {"afm": vat, "found": True},
                {"company_name": 1, "year": 1, "period": 1,
                 "statements.income.revenue": 1,
                 "statements.income.ebitda": 1,
                 "statements.balance.equity": 1},
                sort=[("extracted_at", -1)],
            ) or {}
            income = ((fin.get("statements") or {}).get("income") or {})
            balance = ((fin.get("statements") or {}).get("balance") or {})
            next_award = None
            lead_days = None
            if source_at is not None:
                try:
                    from backend.core.graph.schema import company_node
                    edge = await db["graph_edges"].find_one(
                        {"src": company_node(vat),
                         "relation": "AWARDED_CONTRACT_TO",
                         "valid_from": {"$gte": source_at}},
                        {"valid_from": 1},
                        sort=[("valid_from", 1)],
                    )
                    next_award = (edge or {}).get("valid_from")
                    if isinstance(next_award, datetime):
                        lead_days = max(0, (next_award - source_at).days)
                except Exception:
                    pass
            found[vat] = {
                "vat": vat,
                "name": row.get("name"),
                "market_value_eur": _money(row.get("total_eur")),
                "in_client_group": vat in vats,
                "link_confidence": round(ratio, 2),
                "link_method": "exact_alias" if exact_alias else "token_overlap",
                "source_observed_at": source_at.isoformat() if source_at else None,
                "next_award_at": _iso(next_award),
                "market_lead_days": lead_days,
                "financials": {
                    "year": fin.get("year") or fin.get("period"),
                    "revenue_eur": income.get("revenue"),
                    "ebitda_eur": income.get("ebitda"),
                    "equity_eur": balance.get("equity"),
                } if fin else None,
            }
            if len(found) >= 3:
                return list(found.values())
    return list(found.values())


async def _global_context(db: Any, country: str | None,
                           theme: str | None = None) -> dict[str, Any] | None:
    if not country and not theme:
        return None
    from backend.core.investsense.gdelt_events import list_events
    from backend.core.investsense.gdelt_gkg import list_documents
    rows = await list_events(db, country=country, days=7, limit=30) if country else []
    gkg = await list_documents(
        db, country=country, theme=theme, days=7, limit=20,
        relevant_only=True)
    return {
        "source": "GDELT Events + GKG 2.0",
        "country": country,
        "theme": theme,
        "count": len(rows),
        "samples": [{
            "event_id": r.get("global_event_id"),
            "actor1": r.get("actor1_name"),
            "actor2": r.get("actor2_name"),
            "date": _iso(r.get("event_date")),
            "url": r.get("source_url"),
        } for r in rows[:3]],
        "gkg_count": len(gkg),
        "gkg_relevance_gate": "linked_company_or_country",
        "gkg_samples": [{
            "document_url": r.get("document_url"),
            "source": r.get("source"),
            "themes": (r.get("themes") or [])[:5],
            "countries": r.get("countries"),
        } for r in gkg[:3]],
    }

async def _financial_basis(db: Any, vats: set[str]) -> list[dict[str, Any]]:
    if not vats:
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor = db["invest_financials"].find(
        {"afm": {"$in": sorted(vats)}, "found": True},
        {"afm": 1, "company_name": 1, "year": 1, "period": 1,
         "statements.income.revenue": 1,
         "statements.income.ebitda": 1,
         "statements.balance.equity": 1,
         "source": 1, "extracted_at": 1},
    ).sort("extracted_at", -1)
    async for row in cursor:
        afm = str(row.get("afm") or "")
        if not afm or afm in seen:
            continue
        seen.add(afm)
        income = ((row.get("statements") or {}).get("income") or {})
        balance = ((row.get("statements") or {}).get("balance") or {})
        out.append({
            "afm": afm,
            "company": row.get("company_name"),
            "year": row.get("year") or row.get("period"),
            "revenue_eur": income.get("revenue"),
            "ebitda_eur": income.get("ebitda"),
            "equity_eur": balance.get("equity"),
            "source": row.get("source"),
        })
        if len(out) >= 3:
            break
    return out


async def build_cross_domain(
    db: Any,
    *,
    org_id: Any = None,
    vat: str | None = None,
    limit: int = 4,
) -> dict[str, Any]:
    entities: list[dict[str, Any]] = []
    if org_id:
        entities = await db["group_entities"].find(
            {"org_id": org_id, "active": {"$ne": False}},
            {"name": 1, "vat": 1},
        ).to_list(100)
    vats = {str(e.get("vat") or "").strip() for e in entities if e.get("vat")}
    if vat:
        vats.add(str(vat).strip())
    vats.discard("")

    spikes_doc = await detect_spikes(db, use_cache=True)
    spikes = (spikes_doc.get("candidates") or spikes_doc.get("spikes")
              or spikes_doc.get("trending") or [])
    fin_basis = await _financial_basis(db, vats)

    cards: list[dict[str, Any]] = []
    for scenario in SCENARIOS:
        trigger = _matching_spike(spikes, scenario["keywords"])
        if not trigger:
            continue
        sample = str(trigger.get("_matched_sample") or "")
        source_at = await _source_time(db, sample)
        signal_entities = await _signal_entities(
            db, sample, vats, source_at=source_at)
        global_context = await _global_context(
            db, scenario.get("country"), scenario.get("gkg_theme"))
        exposure = await _exposure(db, vats, scenario["cpv_prefixes"])
        has_exposure = bool(exposure["contracts"])
        evidence_score, evidence_basis = _evidence_strength(
            trigger, signal_entities, exposure, source_at)
        card = {
            "key": scenario["key"],
            "title": scenario["title"],
            "domains": scenario["domains"],
            "summary": scenario["summary"],
            "sources": scenario["sources"],
            "trigger": {
                "term": trigger.get("term"),
                "count_7d": trigger.get("count_7d"),
                "surge": trigger.get("surge"),
                "sources": trigger.get("sources"),
                "matched_keyword": trigger.get("_matched_keyword"),
                "sample": trigger.get("_matched_sample"),
            },
            "signal_entities": signal_entities,
            "global_context": global_context,
            "exposure": exposure if has_exposure else None,
            "financial_basis": fin_basis or None,
            "status": "exposed" if has_exposure else "monitor",
            "action": {
                "label": ("Άνοιξε τα contracts" if has_exposure
                          else "Παρακολούθηση — χωρίς άμεση έκθεση"),
                "href": "/contract-rooms" if has_exposure else "/today",
            },
            "evidence_score": evidence_score,
            "evidence_basis": evidence_basis,
        }
        card["card_id"] = _card_id(org_id, scenario["key"], trigger, signal_entities)
        cards.append(card)
        if org_id:
            now = _now()
            await db[CARD_COLLECTION].update_one(
                {"org_id": org_id, "card_id": card["card_id"]},
                {"$set": {
                    "org_id": org_id,
                    "card_id": card["card_id"],
                    "scenario": scenario["key"],
                    "trigger": trigger,
                    "signal_entities": signal_entities,
                    "last_seen_at": now,
                    "signal_at": spikes_doc.get("generated_at"),
                },
                 "$setOnInsert": {"first_seen_at": now}},
                upsert=True,
            )
        if len(cards) >= max(1, min(int(limit), 4)):
            break

    return {
        "generated_at": _now().isoformat(),
        "org_id": str(org_id) if org_id else None,
        "scope": {"entities": len(vats)},
        "signal_window": {
            "window_days": spikes_doc.get("window_days"),
            "baseline_days": spikes_doc.get("baseline_days"),
            "spikes_scanned": len(spikes),
        },
        "cards": cards,
        "contract": 1,
        "label": "Research / Evidence",
        "disclaimer": (
            "Research preview. Cross-domain exposure is deterministic "
            "contract mapping, not proof of causation and not an automated "
            "decision. No direct exposure is reported as monitor, not fabricated."
        ),
        "note": ("Cards are emitted only for a live spike match. Exposure is "
                 "deterministic contract mapping, not proof of causation. "
                 "No direct exposure is reported as monitor, not fabricated."),
    }


def _feedback_key(org_id: Any, user_id: Any, card_id: str) -> str:
    raw = f"{org_id}|{user_id}|{card_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def _card(db: Any, org_id: Any, card_id: str) -> dict[str, Any] | None:
    return await db[CARD_COLLECTION].find_one(
        {"org_id": org_id, "card_id": card_id})


async def record_feedback(
    db: Any,
    *,
    org_id: Any,
    user_id: Any,
    card_id: str,
    useful: bool | None = None,
    actioned: bool | None = None,
    reason: str = "",
) -> dict[str, Any]:
    card = await _card(db, org_id, card_id)
    if not card:
        return {"ok": False, "error": "card_not_found"}
    now = _now()
    key = _feedback_key(org_id, user_id, card_id)
    await db[FEEDBACK_COLLECTION].update_one(
        {"_id": key},
        {"$set": {
            "org_id": org_id,
            "user_id": user_id,
            "card_id": card_id,
            "scenario": card.get("scenario"),
            "useful": useful,
            "actioned": actioned,
            "reason": (reason or "")[:1000],
            "updated_at": now,
        },
         "$setOnInsert": {"created_at": now, "outcome": "pending"}},
        upsert=True,
    )
    return {"ok": True, "card_id": card_id, "useful": useful,
            "actioned": actioned}


async def record_outcome(
    db: Any,
    *,
    org_id: Any,
    user_id: Any,
    card_id: str,
    outcome: str,
    note: str = "",
    value_eur: float | None = None,
) -> dict[str, Any]:
    if outcome not in OUTCOMES:
        raise ValueError("invalid outcome")
    card = await _card(db, org_id, card_id)
    if not card:
        return {"ok": False, "error": "card_not_found"}
    now = _now()
    first = card.get("first_seen_at")
    lead_days = None
    if isinstance(first, datetime):
        if first.tzinfo is None:
            first = first.replace(tzinfo=timezone.utc)
        lead_days = max(0, (now - first).days)
    key = _feedback_key(org_id, user_id, card_id)
    await db[FEEDBACK_COLLECTION].update_one(
        {"_id": key},
        {"$set": {
            "org_id": org_id,
            "user_id": user_id,
            "card_id": card_id,
            "scenario": card.get("scenario"),
            "outcome": outcome,
            "outcome_note": (note or "")[:1000],
            "value_eur": value_eur,
            "outcome_at": now,
            "lead_time_days": lead_days,
            "updated_at": now,
        },
         "$setOnInsert": {"created_at": now, "useful": None,
                          "actioned": None, "reason": ""}},
        upsert=True,
    )
    return {"ok": True, "card_id": card_id, "outcome": outcome,
            "lead_time_days": lead_days}


async def feedback_metrics(db: Any, org_id: Any) -> dict[str, Any]:
    rows = await db[FEEDBACK_COLLECTION].aggregate([
        {"$match": {"org_id": org_id}},
        {"$group": {
            "_id": None,
            "feedback": {"$sum": 1},
            "useful": {"$sum": {"$cond": [{"$eq": ["$useful", True]}, 1, 0]}},
            "actioned": {"$sum": {"$cond": [{"$eq": ["$actioned", True]}, 1, 0]}},
            "outcomes": {"$sum": {"$cond": [
                {"$and": [{"$ne": ["$outcome", None]},
                          {"$ne": ["$outcome", "pending"]}]}, 1, 0]}},
            "avg_lead_days": {"$avg": "$lead_time_days"},
        }},
    ]).to_list(1)
    row = rows[0] if rows else {}
    feedback = int(row.get("feedback") or 0)
    outcomes = int(row.get("outcomes") or 0)
    return {
        "feedback": feedback,
        "useful": int(row.get("useful") or 0),
        "actioned": int(row.get("actioned") or 0),
        "outcomes": outcomes,
        "useful_rate": round(int(row.get("useful") or 0) / feedback, 3) if feedback else None,
        "action_rate": round(int(row.get("actioned") or 0) / feedback, 3) if feedback else None,
        "outcome_rate": round(outcomes / feedback, 3) if feedback else None,
        "avg_lead_time_days": (round(float(row.get("avg_lead_days")), 1)
                              if row.get("avg_lead_days") is not None else None),
    }
