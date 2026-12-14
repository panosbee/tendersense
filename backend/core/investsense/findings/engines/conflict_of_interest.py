"""Conflict-of-interest / related-party finding engine.

Deterministic graph checks only. A shared person or an explicit ownership edge
is required before a finding is produced; co-bidding alone is corroboration.
"""

from __future__ import annotations

from typing import Any

from bson import ObjectId

from backend.core.investsense.darkweb_linking import _norm, is_generic_entity
from backend.core.investsense.findings.models import (
    DEFAULT_FEEDBACK,
    DEFAULT_OUTCOME,
    dedup_key,
    now_utc,
    severity_rank,
    stable_hash,
)
from backend.core.market_graph.companies import normalize_vat

RELATED = ("PARTNERED_WITH", "CO_BID_WITH", "SHAREHOLDER_OF",
           "SUBSIDIARY_OF", "CONTROLLED_BY")
OWNERSHIP = {"SHAREHOLDER_OF", "SUBSIDIARY_OF", "CONTROLLED_BY"}


def _f(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _persons(company: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for person in ((company.get("gemi") or {}).get("persons") or []):
        if not isinstance(person, dict):
            continue
        name = str(person.get("name") or "").strip()
        key = _norm(name)
        if len(key) < 4 or is_generic_entity(name):
            continue
        out.setdefault(key, person)
    return out


def _other_key(edge: dict[str, Any], vat: str) -> tuple[str, str]:
    if str(edge.get("src_key") or "") == vat:
        return str(edge.get("dst_key") or ""), str(edge.get("dst_label") or "")
    return str(edge.get("src_key") or ""), str(edge.get("src_label") or "")


def build_conflict_finding(
    *,
    org_id: ObjectId,
    vat: str,
    company: dict[str, Any],
    related: list[dict[str, Any]],
    related_by_vat: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
    authorities: dict[str, set[str]],
) -> dict[str, Any] | None:
    vat = normalize_vat(vat)
    if not vat or not company:
        return None
    target_name = str(company.get("name") or vat)
    target_persons = _persons(company)
    best: dict[str, Any] | None = None

    for edge in edges:
        other, other_label = _other_key(edge, vat)
        other = normalize_vat(other)
        if not other or other == vat:
            continue
        other_doc = related_by_vat.get(other)
        if not other_doc:
            continue
        other_name = str(other_doc.get("name") or other_label or other)
        shared = sorted(
            set(target_persons) & set(_persons(other_doc)),
            key=len, reverse=True,
        )
        relation = str(edge.get("relation") or "")
        shared_auth = sorted((authorities.get(vat) or set())
                             & (authorities.get(other) or set()))
        score = 0
        signals: list[dict[str, Any]] = []
        if shared:
            score += 40
            person_name = str(target_persons[shared[0]].get("name") or shared[0])
            signals.append({
                "code": "shared_person",
                "label": "Κοινό πρόσωπο σε δύο εταιρείες",
                "quote": (
                    f"Το πρόσωπο {person_name} εμφανίζεται στη "
                    f"{target_name} και στη {other_name}."
                ),
                "source": "company_profiles",
                "reliability": 0.8,
            })
        if relation in OWNERSHIP:
            score += 35
            pct = _f(edge.get("pct"))
            signals.append({
                "code": "ownership_link",
                "label": "Σχέση ιδιοκτησίας/ελέγχου",
                "quote": (
                    f"{target_name} και {other_name}: {relation}"
                    + (f" ({pct:g}%)." if pct is not None else ".")
                ),
                "source": "market_graph_edges",
                "reliability": 0.9,
            })
        if relation in ("PARTNERED_WITH", "CO_BID_WITH"):
            score += 15
            n = int(edge.get("n_contracts") or 0)
            eur = _f(edge.get("total_eur")) or 0.0
            signals.append({
                "code": "co_bid",
                "label": "Κοινοπραξία / κοινή συμμετοχή",
                "quote": (
                    f"{target_name} και {other_name}: {relation}, "
                    f"{n} συμβάσεις, {eur:,.0f}€."
                ),
                "source": "market_graph_edges",
                "reliability": 0.9,
            })
        if shared_auth:
            score += 15
            signals.append({
                "code": "shared_authority",
                "label": "Κοινός φορέας συμβάσεων",
                "quote": (
                    "Κοινός φορέας: " + ", ".join(shared_auth[:3])
                    + f" ({target_name} / {other_name})."
                ),
                "source": "market_graph_edges",
                "reliability": 0.9,
            })
        if score < 50 or not (shared or relation in OWNERSHIP):
            continue
        candidate = {
            "other": other,
            "other_name": other_name,
            "score": min(100, score),
            "signals": signals,
            "shared_person": (
                str(target_persons[shared[0]].get("name") or shared[0])
                if shared else ""
            ),
            "shared_authority": shared_auth[0] if shared_auth else "",
            "relation": relation,
        }
        if best is None or candidate["score"] > best["score"]:
            best = candidate

    if not best:
        return None

    severity = "high" if best["score"] >= 75 else (
        "medium" if best["score"] >= 60 else "low")
    target_total = _f(company.get("total_eur")) or 0.0
    other_total = _f((related_by_vat.get(best["other"]) or {}).get("total_eur")) or 0.0
    now = now_utc()
    evidence = [{
        "source": s["source"],
        "source_type": "structured",
        "url": "",
        "quote": s["quote"],
        "observed_at": None,
        "source_hash": stable_hash(s["source"], s["quote"])[:24],
        "reliability": s["reliability"],
    } for s in best["signals"]]

    actions = [
        {
            "action": "Ανάθεσε compliance review πριν από οποιαδήποτε ανάθεση ή σύμβαση.",
            "owner_role": "compliance",
            "urgency": "now",
            "rationale": "Υπάρχει κοινό πρόσωπο ή σχέση ιδιοκτησίας.",
        },
        {
            "action": "Ζήτησε δηλώσεις συμφερόντων/σχέσεων από τους εμπλεκόμενους.",
            "owner_role": "compliance",
            "urgency": "7d",
            "rationale": "Η σχέση χρειάζεται ανθρώπινη επαλήθευση.",
        },
        {
            "action": "Έλεγξε λόγους αποκλεισμού/ασυμβίβαστου στη διακήρυξη.",
            "owner_role": "legal",
            "urgency": "7d",
            "rationale": "Οι κανόνες αποκλεισμού εξαρτώνται από τη διαδικασία.",
        },
    ]

    graph_path = []
    if best["shared_person"]:
        person = best["shared_person"]
        graph_path.append({
            "from": person, "relation": "HAS_ROLE", "to": target_name,
            "source": "company_profiles", "confidence": 0.8,
        })
        graph_path.append({
            "from": person, "relation": "HAS_ROLE", "to": best["other_name"],
            "source": "company_profiles", "confidence": 0.8,
        })
    graph_path.append({
        "from": target_name,
        "relation": best["relation"],
        "to": best["other_name"],
        "source": "market_graph_edges",
        "confidence": 0.9,
    })
    if best["shared_authority"]:
        graph_path.append({
            "from": best["other_name"], "relation": "AWARDED_TO",
            "to": best["shared_authority"], "source": "market_graph_edges",
            "confidence": 0.9,
        })

    related_names = [target_name, best["other_name"]]
    summary = (
        f"{target_name} και {best['other_name']}: "
        + ", ".join(s["label"] for s in best["signals"][:3]) + "."
    )
    return {
        "dedup_key": dedup_key(
            "conflict_of_interest", f"{vat}:{best['other']}"),
        "org_id": org_id,
        "scope": "org",
        "type": "conflict_of_interest",
        "severity": severity,
        "severity_rank": severity_rank(severity),
        "status": "new",
        "title": "Ένδειξη σύγκρουσης συμφερόντων: " + " ↔ ".join(related_names),
        "summary": summary[:1200],
        "why_now": (
            "Η σχέση προκύπτει από δημόσια μητρώα/συμβάσεις. "
            "Είναι ένδειξη προς έλεγχο και δεν αποδεικνύει παρανομία."
        ),
        "entities": [
            {"kind": "company", "name": target_name, "afm": vat,
             "lei": "", "role": "counterparty"},
            {"kind": "company", "name": best["other_name"],
             "afm": best["other"], "lei": "", "role": "related_party"},
            *([{"kind": "person", "name": best["shared_person"],
                "afm": "", "lei": "", "role": "shared_person"}]
              if best["shared_person"] else []),
        ],
        "authority": (
            {"name": best["shared_authority"], "afm": ""}
            if best["shared_authority"] else None
        ),
        "tender_ids": [],
        "award_ids": [],
        "contract_ids": [],
        "project_ids": [],
        "graph_path": graph_path,
        "evidence": evidence,
        "materiality": {
            "contract_eur": round(target_total or other_total, 2) or None,
            "pipeline_eur": None,
            "dependency_pct": None,
            "deadline_days": None,
            "exposure_eur": round(target_total or other_total, 2) or None,
        },
        "confidence": {
            "score": round(min(0.9, 0.4 + 0.1 * len(best["signals"])), 2),
            "coverage": 0.75,
            "corroboration_n": len(best["signals"]),
            "contradiction_n": 0,
            "reason": "Κοινό πρόσωπο/ιδιοκτησία + γράφος σχέσεων.",
        },
        "actions": actions,
        "algorithm": {
            "name": "conflict_of_interest",
            "version": "1.0",
            "input_hash": stable_hash(vat, best["other"], best["relation"])[:32],
            "run_id": "",
        },
        "valid_from": now,
        "valid_to": None,
        "supersedes": None,
        "feedback": dict(DEFAULT_FEEDBACK),
        "outcome": dict(DEFAULT_OUTCOME),
        "note": (
            "Ένδειξη σύγκρουσης συμφερόντων από δημόσια δεδομένα. "
            "Απαιτείται ανθρώπινη επαλήθευση· δεν αποτελεί κατηγορία."
        ),
        "created_at": now,
        "updated_at": now,
    }


async def collect_conflict_inputs(db: Any, vat: str) -> dict[str, Any] | None:
    vat = normalize_vat(vat)
    if not vat:
        return None
    company = await db["market_companies"].find_one(
        {"vat": vat},
        {"vat": 1, "name": 1, "total_eur": 1, "gemi.persons": 1,
         "n_contracts": 1},
    )
    if not company:
        return None
    edges = await db["market_graph_edges"].find(
        {"$or": [{"src_key": vat}, {"dst_key": vat}],
         "relation": {"$in": list(RELATED)}},
        {"src_key": 1, "dst_key": 1, "src_kind": 1, "dst_kind": 1,
         "src_label": 1, "dst_label": 1, "relation": 1, "pct": 1,
         "n_contracts": 1, "total_eur": 1, "source": 1},
    ).limit(120).to_list(120)
    related_vats = []
    for edge in edges:
        other, _label = _other_key(edge, vat)
        other = normalize_vat(other)
        if other and other != vat and other not in related_vats:
            related_vats.append(other)
    related_by_vat: dict[str, dict[str, Any]] = {}
    if related_vats:
        rows = await db["market_companies"].find(
            {"vat": {"$in": related_vats}},
            {"vat": 1, "name": 1, "total_eur": 1, "gemi.persons": 1},
        ).limit(120).to_list(120)
        related_by_vat = {str(r.get("vat")): r for r in rows}
    related = [related_by_vat[v] for v in related_vats if v in related_by_vat]
    authority_rows = await db["market_graph_edges"].find(
        {"src_key": {"$in": [vat, *related_vats]},
         "relation": "AWARDED_TO"},
        {"src_key": 1, "dst_label": 1, "total_eur": 1},
    ).limit(500).to_list(500)
    authorities: dict[str, set[str]] = {}
    for row in authority_rows:
        key = str(row.get("src_key") or "")
        label = str(row.get("dst_label") or "").strip()
        if key and label:
            authorities.setdefault(key, set()).add(label)
    return {
        "vat": vat,
        "company": company,
        "related": related,
        "related_by_vat": related_by_vat,
        "edges": edges,
        "authorities": authorities,
    }
