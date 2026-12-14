"""Cash-stress / counterparty fragility finding engine.

Deterministic scoring only. No LLM produces facts, amounts or relationships.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from bson import ObjectId

from backend.core.investsense.findings.models import (
    DEFAULT_FEEDBACK,
    DEFAULT_OUTCOME,
    dedup_key,
    now_utc,
    severity_rank,
    stable_hash,
)
from backend.core.market_graph.companies import normalize_vat


def _f(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _ratio(fin: dict[str, Any] | None, name: str) -> float | None:
    ratios = (fin or {}).get("ratios") or {}
    item = ratios.get(name) or {}
    return _f(item.get("value")) if isinstance(item, dict) else None


def _financials(fin: dict[str, Any] | None) -> dict[str, Any]:
    statements = (fin or {}).get("statements") or {}
    income = statements.get("income") or {}
    balance = statements.get("balance") or {}
    return {
        "revenue": _f(income.get("revenue")),
        "net_income": _f(income.get("net_income")),
        "ebitda": _f(income.get("ebitda")),
        "equity": _f(balance.get("equity")),
        "total_debt": _f(balance.get("total_debt")),
        "net_debt_ebitda": _ratio(fin, "net_debt_ebitda"),
        "current_ratio": _ratio(fin, "current_ratio"),
        "net_margin": _ratio(fin, "net_margin"),
    }


def _negative_gemi_status(profile: dict[str, Any] | None) -> str:
    status = str((profile or {}).get("status") or "").strip()
    if not status:
        gemi = (profile or {}).get("gemi") or {}
        status = str(gemi.get("status") or "").strip()
    folded = status.lower()
    bad = ("πτωχευ", "λυση", "εκκαθα", "αναστολη", "διαγραφ", "αδραν")
    return status if any(word in folded for word in bad) else ""


def _company_name(company: dict[str, Any], profile: dict[str, Any] | None) -> str:
    return str(
        company.get("name")
        or (profile or {}).get("name_el")
        or (profile or {}).get("name")
        or company.get("vat")
        or "Εταιρεία"
    ).strip()


def _top_authority(edges: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, float, float]:
    total = sum(_f(e.get("total_eur"), 0.0) or 0.0 for e in edges)
    top = max(edges, key=lambda e: _f(e.get("total_eur"), 0.0) or 0.0) if edges else None
    top_eur = _f((top or {}).get("total_eur"), 0.0) or 0.0
    return top, total, top_eur


def _signal(
    signals: list[dict[str, Any]],
    *,
    code: str,
    label: str,
    weight: int,
    quote: str,
    source: str,
    source_type: str = "structured",
    url: str = "",
    observed_at: Any = None,
    reliability: float = 0.9,
) -> None:
    signals.append({
        "code": code,
        "label": label,
        "weight": weight,
        "quote": quote[:600],
        "source": source,
        "source_type": source_type,
        "url": url,
        "observed_at": observed_at,
        "reliability": reliability,
    })


def build_cash_stress_finding(
    *,
    org_id: ObjectId,
    vat: str,
    company: dict[str, Any],
    edges: list[dict[str, Any]],
    financial: dict[str, Any] | None,
    profile: dict[str, Any] | None,
    incidents: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    vat = normalize_vat(vat)
    if not vat or not company:
        return None

    name = _company_name(company, profile)
    signals: list[dict[str, Any]] = []
    top, edge_total, top_eur = _top_authority(edges or [])
    total_eur = _f(company.get("total_eur"), 0.0) or edge_total
    dependency = (top_eur / edge_total) if edge_total > 0 else 0.0
    high_dependency = dependency >= 0.60
    material_dependency = dependency >= 0.45 and total_eur >= 100_000_000

    if high_dependency:
        _signal(
            signals,
            code="authority_dependency_high",
            label=f"Εξάρτηση {dependency * 100:.0f}% από έναν φορέα",
            weight=50,
            quote=(
                f"Ο φορέας {str((top or {}).get('dst_label') or '—')[:100]} "
                f"αντιπροσωπεύει {dependency * 100:.0f}% της αξίας συμβάσεων "
                f"({top_eur:,.0f}€ από {edge_total:,.0f}€)."
            ),
            source="market_graph_edges",
            source_type="structured",
        )
    elif dependency >= 0.45:
        _signal(
            signals,
            code="authority_dependency_material",
            label=f"Συγκέντρωση {dependency * 100:.0f}% σε έναν φορέα",
            weight=40,
            quote=(
                f"Ο φορέας {str((top or {}).get('dst_label') or '—')[:100]} "
                f"αντιπροσωπεύει {dependency * 100:.0f}% της αξίας συμβάσεων."
            ),
            source="market_graph_edges",
        )
    elif dependency >= 0.35:
        _signal(
            signals,
            code="authority_dependency_medium",
            label=f"Συγκέντρωση {dependency * 100:.0f}% σε έναν φορέα",
            weight=25,
            quote=(
                f"Ο φορέας {str((top or {}).get('dst_label') or '—')[:100]} "
                f"αντιπροσωπεύει {dependency * 100:.0f}% της αξίας συμβάσεων."
            ),
            source="market_graph_edges",
        )

    fin = _financials(financial)
    if fin["equity"] is not None and fin["equity"] < 0:
        _signal(
            signals,
            code="negative_equity",
            label="Αρνητικά ίδια κεφάλαια",
            weight=25,
            quote=f"Ίδια κεφάλαια: {fin['equity']:,.0f}€.",
            source="invest_financials",
            observed_at=(financial or {}).get("period_end") or (financial or {}).get("year"),
            reliability=0.85,
        )
    if (
        fin["net_income"] is not None
        and fin["revenue"]
        and fin["revenue"] > 0
        and fin["net_income"] < 0
        and abs(fin["net_income"]) > 0.5 * fin["revenue"]
    ):
        _signal(
            signals,
            code="deep_loss",
            label="Ζημιά > 50% του κύκλου εργασιών",
            weight=20,
            quote=(
                f"Καθαρό αποτέλεσμα {fin['net_income']:,.0f}€ σε κύκλο "
                f"εργασιών {fin['revenue']:,.0f}€."
            ),
            source="invest_financials",
            observed_at=(financial or {}).get("period_end") or (financial or {}).get("year"),
            reliability=0.85,
        )
    if fin["net_debt_ebitda"] is not None and fin["net_debt_ebitda"] > 4:
        _signal(
            signals,
            code="high_leverage",
            label="Υψηλή μόχλευση",
            weight=20,
            quote=f"Net debt/EBITDA: {fin['net_debt_ebitda']:.2f}x.",
            source="invest_financials",
            observed_at=(financial or {}).get("period_end") or (financial or {}).get("year"),
            reliability=0.85,
        )
    if fin["current_ratio"] is not None and fin["current_ratio"] < 1:
        _signal(
            signals,
            code="liquidity_gap",
            label="Χάσμα ρευστότητας",
            weight=20,
            quote=f"Current ratio: {fin['current_ratio']:.2f}.",
            source="invest_financials",
            observed_at=(financial or {}).get("period_end") or (financial or {}).get("year"),
            reliability=0.85,
        )

    sanctions = (company.get("sanctions") or (profile or {}).get("sanctions") or {})
    if isinstance(sanctions, dict) and sanctions.get("hit"):
        entries = sanctions.get("entries") or []
        first = entries[0] if entries else {}
        _signal(
            signals,
            code="sanctions_hit",
            label="Κύρωση / αποκλεισμός",
            weight=50,
            quote=(
                "Καταχώριση σε λίστα κυρώσεων: "
                + str(first.get("name") or first.get("program") or "—")[:160]
            ),
            source="sanctions",
            reliability=0.95,
        )

    gemi_status = _negative_gemi_status(profile)
    if gemi_status:
        _signal(
            signals,
            code="gemi_negative_status",
            label="Αρνητική κατάσταση ΓΕΜΗ",
            weight=25,
            quote=f"Κατάσταση ΓΕΜΗ: {gemi_status[:160]}.",
            source="company_profiles",
            reliability=0.85,
        )

    for incident in (incidents or [])[:2]:
        text = str(
            incident.get("sanitized_summary")
            or (incident.get("triage_result") or {}).get("sanitized_summary")
            or incident.get("text")
            or ""
        ).strip()
        if not text:
            continue
        _signal(
            signals,
            code="incident_claim",
            label="Αναφορά περιστατικού/διαρροής",
            weight=20,
            quote=text,
            source=str(incident.get("channel_name") or incident.get("source_type") or "OSINT"),
            source_type=str(incident.get("source_type") or "osint"),
            url=str(incident.get("source_url") or ""),
            observed_at=incident.get("published_at") or incident.get("collected_at"),
            reliability=0.45,
        )

    if int(company.get("n_suspect") or 0) > 0:
        _signal(
            signals,
            code="suspect_amounts",
            label="Ύποπτα ποσά συμβάσεων",
            weight=10,
            quote=f"{int(company.get('n_suspect') or 0)} συμβάσεις με ύποπτο ποσό.",
            source="market_companies",
            reliability=0.7,
        )

    score = min(100, sum(int(s["weight"]) for s in signals))
    sanctions_only = any(s["code"] == "sanctions_hit" for s in signals)
    if not (score >= 50 or (material_dependency and score >= 40)):
        return None
    if len(signals) < 2 and not (
        sanctions_only or high_dependency or material_dependency
    ):
        return None

    severity = "critical" if score >= 85 else ("high" if score >= 70 else "medium")
    top_labels = [s["label"] for s in sorted(signals, key=lambda s: -s["weight"])[:3]]
    summary = (
        f"{name}: " + ", ".join(top_labels[:2]) + "."
        + (f" Συνολική αξία συμβάσεων {total_eur:,.0f}€." if total_eur else "")
    )
    why_now = (
        "Η πιο πρόσφατη διαθέσιμη εικόνα εμφανίζει "
        + ", ".join(top_labels[:3])
        + ". Τα στοιχεία είναι προς διερεύνηση και δεν αποτελούν επιβεβαιωμένο γεγονός."
    )

    actions: list[dict[str, Any]] = []
    if sanctions_only:
        actions.append({
            "action": "Έλεγχος επιλεξιμότητας/κυρώσεων πριν από οποιαδήποτε ανάθεση ή πληρωμή.",
            "owner_role": "compliance",
            "urgency": "now",
            "rationale": "Υπάρχει καταχώριση σε λίστα κυρώσεων.",
        })
    if (fin["equity"] is not None and fin["equity"] < 0) or (
        fin["current_ratio"] is not None and fin["current_ratio"] < 1
    ):
        actions.append({
            "action": "Ζήτησε ενημερωμένες οικονομικές καταστάσεις και σχέδιο ρευστότητας.",
            "owner_role": "analyst",
            "urgency": "7d",
            "rationale": "Αρνητικά ίδια κεφάλαια ή χάσμα ρευστότητας.",
        })
    if dependency >= 0.35:
        actions.append({
            "action": "Αξιολόγησε εναλλακτικούς προμηθευτές/ανάδοχους για τον κρίσιμο φορέα.",
            "owner_role": "procurement",
            "urgency": "30d",
            "rationale": f"Εξάρτηση {dependency * 100:.0f}% από έναν φορέα.",
        })
    if incidents:
        actions.append({
            "action": "Επιβεβαίωσε την πηγή του περιστατικού και ζήτησε continuity plan.",
            "owner_role": "security",
            "urgency": "7d",
            "rationale": "Υπάρχει αναφορά περιστατικού/διαρροής σε δημόσια πηγή.",
        })
    actions.append({
        "action": "Ανάθεσε σε αναλυτή για επαλήθευση πριν από οποιαδήποτε ενέργεια.",
        "owner_role": "analyst",
        "urgency": "7d",
        "rationale": "Κάθε finding είναι ένδειξη, όχι επιβεβαιωμένο γεγονός.",
    })

    evidence: list[dict[str, Any]] = []
    for signal in signals:
        evidence.append({
            "source": signal["source"],
            "source_type": signal["source_type"],
            "url": signal["url"],
            "quote": signal["quote"],
            "observed_at": signal["observed_at"],
            "source_hash": stable_hash(signal["source"], signal["quote"])[:24],
            "reliability": signal["reliability"],
        })

    coverage_domains = sum(bool(x) for x in (
        company, edges, financial, profile or company.get("gemi"),
        sanctions, incidents,
    ))
    coverage = round(coverage_domains / 6, 2)
    confidence_score = min(
        0.9,
        round(0.35 + 0.08 * min(len(signals), 4) + 0.2 * coverage, 3),
    )
    created = now_utc()
    entity_key = vat
    top_authority = str((top or {}).get("dst_label") or "")

    graph_path = []
    if top:
        graph_path.append({
            "from": name,
            "relation": "AWARDED_TO",
            "to": top_authority,
            "source": "market_graph_edges",
            "confidence": 1.0,
        })

    title = "Κίνδυνος αντισυμβαλλομένου: " + name
    if sanctions_only:
        title = "Κυρώσεις: " + name
    elif high_dependency and len(signals) == 1:
        title = "Εξάρτηση από φορέα: " + name
    elif material_dependency and len(signals) == 1:
        title = "Συγκέντρωση εσόδων: " + name
    elif (fin["equity"] is not None and fin["equity"] < 0) or (
        fin["current_ratio"] is not None and fin["current_ratio"] < 1
    ):
        title = "Πίεση ρευστότητας: " + name

    return {
        "dedup_key": dedup_key("cash_stress", entity_key),
        "org_id": org_id,
        "scope": "org",
        "type": "cash_stress",
        "severity": severity,
        "severity_rank": severity_rank(severity),
        "status": "new",
        "title": title,
        "summary": summary[:1200],
        "why_now": why_now[:2000],
        "entities": [{
            "kind": "company",
            "name": name,
            "afm": vat,
            "lei": "",
            "role": "counterparty",
        }],
        "authority": {"name": top_authority[:160], "afm": ""} if top_authority else None,
        "tender_ids": [],
        "award_ids": [],
        "contract_ids": [],
        "project_ids": [],
        "graph_path": graph_path,
        "evidence": evidence,
        "materiality": {
            "contract_eur": round(total_eur, 2) if total_eur else None,
            "pipeline_eur": None,
            "dependency_pct": round(dependency * 100, 1) if dependency else None,
            "deadline_days": None,
            "exposure_eur": round(total_eur * dependency, 2) if total_eur and dependency else None,
        },
        "confidence": {
            "score": confidence_score,
            "coverage": coverage,
            "corroboration_n": len(signals),
            "contradiction_n": 0,
            "reason": (
                f"{len(signals)} ανεξάρτητα σήματα · κάλυψη δεδομένων "
                f"{coverage * 100:.0f}%"
            ),
        },
        "actions": actions[:4],
        "algorithm": {
            "name": "cash_stress",
            "version": "1.1",
            "input_hash": stable_hash(
                vat, total_eur, (financial or {}).get("year"),
                (financial or {}).get("period_end"), len(signals),
                top_authority,
            )[:32],
            "run_id": "",
        },
        "valid_from": created,
        "valid_to": None,
        "supersedes": None,
        "feedback": dict(DEFAULT_FEEDBACK),
        "outcome": dict(DEFAULT_OUTCOME),
        "note": (
            "Deterministic finding από δημόσια/εσωτερικά δεδομένα. "
            "Προς διερεύνηση — δεν αποτελεί επιβεβαιωμένο γεγονός ή επενδυτική συμβουλή."
        ),
        "created_at": created,
        "updated_at": created,
    }


async def collect_cash_stress_inputs(
    db: Any, vat: str,
) -> dict[str, Any] | None:
    vat = normalize_vat(vat)
    if not vat:
        return None
    company = await db["market_companies"].find_one({"vat": vat})
    if not company:
        return None
    edges = await db["market_graph_edges"].find(
        {"src_key": vat, "relation": "AWARDED_TO"},
        {"dst_label": 1, "total_eur": 1, "decayed_eur": 1,
         "n_contracts": 1, "last_at": 1},
    ).sort("total_eur", -1).to_list(200)
    financial = await db["invest_financials"].find_one(
        {"afm": vat}, sort=[("year", -1)])
    profile = await db["company_profiles"].find_one({"afm": vat})
    incidents = await db["dark_signals_raw"].find(
        {"source_type": "ransomwatch", "linked_entities.afm": vat},
        {"text": 1, "sanitized_summary": 1, "triage_result": 1,
         "source_type": 1, "source_url": 1, "channel_name": 1,
         "published_at": 1, "collected_at": 1},
    ).sort("collected_at", -1).limit(5).to_list(5)
    return {
        "vat": vat,
        "company": company,
        "edges": edges,
        "financial": financial,
        "profile": profile,
        "incidents": incidents,
        "fetched_at": datetime.now(UTC),
    }
