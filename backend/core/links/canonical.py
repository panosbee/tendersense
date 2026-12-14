"""Canonical object links across TenderSense, FundSense and InvestSense.

Read-only. Explicit identifiers only (VAT, project key, tender id, ADA/ADAM);
no title guessing and no second copy of the graph. The response is a small
subgraph: nodes + typed edges with the source collection on every edge.
"""
from __future__ import annotations

from typing import Any

from bson import ObjectId

MAX_PER_TYPE = 20
MAX_NODES = 80


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _money(value: Any) -> float | None:
    try:
        return round(float(value), 2) if value is not None else None
    except (TypeError, ValueError):
        return None


class _Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: list[dict[str, Any]] = []
        self._seen_edges: set[tuple[str, str, str]] = set()

    def node(self, type_name: str, object_id: Any, title: Any = "",
             **extra: Any) -> str:
        object_id = str(object_id or "")
        key = f"{type_name}:{object_id}"
        if object_id and key not in self.nodes and len(self.nodes) < MAX_NODES:
            self.nodes[key] = {
                "key": key,
                "type": type_name,
                "id": object_id,
                "title": str(title or "")[:180],
                **{k: v for k, v in extra.items() if v is not None},
            }
        return key

    def edge(self, src: str, dst: str, relation: str, source: str,
             confidence: float = 1.0, **extra: Any) -> None:
        if not src or not dst or src == dst:
            return
        marker = (src, dst, relation)
        if marker in self._seen_edges:
            return
        self._seen_edges.add(marker)
        self.edges.append({
            "from": src, "to": dst, "relation": relation,
            "source": source, "confidence": confidence,
            **{k: v for k, v in extra.items() if v is not None},
        })

    def payload(self, root: dict[str, Any]) -> dict[str, Any]:
        return {
            "root": root,
            "nodes": list(self.nodes.values()),
            "edges": self.edges[:MAX_NODES],
            "counts": {
                "nodes": len(self.nodes),
                "edges": len(self.edges),
            },
            "note": ("Exact identifiers only: VAT, project_key, ObjectId, "
                     "ADA/ADAM. Καμία εικασία τίτλου."),
        }


def _oid(value: Any) -> ObjectId | None:
    value = str(value or "")
    return ObjectId(value) if ObjectId.is_valid(value) else None


async def _project_for_adam(db: Any, adam: str) -> dict[str, Any] | None:
    if not adam:
        return None
    return await db["projects"].find_one(
        {"$or": [
            {"adam_refs": adam},
            {"contracts.adam": adam},
            {"stage_history": {"$elemMatch": {
                "source": "kimdis_contracts", "source_id": adam}}},
        ]},
        {"key": 1, "canonical_title": 1, "current_stage": 1},
    )


async def _company_links(db: Any, vat: str, limit: int) -> dict[str, Any]:
    from backend.core.market_graph.companies import normalize_vat

    vat = normalize_vat(vat)
    root = {"type": "Company", "id": vat}
    graph = _Graph()
    company = await db["market_companies"].find_one(
        {"vat": vat}, {"name": 1, "cpv2_name": 1})
    if company is None:
        return graph.payload(root)
    root_key = graph.node("Company", vat, company.get("name"),
                          sector=company.get("cpv2_name"))

    contracts = await db["kimdis_contracts"].find(
        {"contractors.vat_number": vat},
        {"adam": 1, "title": 1, "contract_budget": 1,
         "total_cost_without_vat": 1, "contract_signed_date": 1,
         "organization_name": 1, "refs": 1},
    ).sort("contract_signed_date", -1).limit(limit).to_list(limit)
    adams = []
    for c in contracts:
        adam = str(c.get("adam") or "")
        if not adam:
            continue
        adams.append(adam)
        ckey = graph.node("Contract", adam, c.get("title"),
                          value_eur=_money(c.get("contract_budget")
                                           or c.get("total_cost_without_vat")),
                          signed_at=_iso(c.get("contract_signed_date")),
                          authority=c.get("organization_name"))
        graph.edge(root_key, ckey, "company_contracted", "kimdis_contracts")

    if adams:
        projects = await db["projects"].find(
            {"$or": [{"adam_refs": {"$in": adams}},
                     {"contracts.adam": {"$in": adams}}]},
            {"key": 1, "canonical_title": 1, "current_stage": 1},
        ).limit(limit).to_list(limit)
        for p in projects:
            pkey = graph.node("Project", p.get("key"), p.get("canonical_title"),
                              stage=p.get("current_stage"))
            for adam in adams:
                if adam in (p.get("adam_refs") or []) or any(
                        (c or {}).get("adam") == adam
                        for c in (p.get("contracts") or [])):
                    graph.edge(pkey, graph.node("Contract", adam),
                               "project_contract", "projects")

    awards = await db["awards"].find(
        {"contractor_afm": vat},
        {"ada": 1, "subject": 1, "amount_eur": 1, "issue_date": 1,
         "organization_label": 1},
    ).sort("issue_date", -1).limit(limit).to_list(limit)
    for a in awards:
        ada = str(a.get("ada") or a.get("_id") or "")
        akey = graph.node("Award", ada, a.get("subject"),
                          value_eur=_money(a.get("amount_eur")),
                          issued_at=_iso(a.get("issue_date")),
                          authority=a.get("organization_label"))
        graph.edge(root_key, akey, "company_awarded", "awards")

    links = await db["tender_awards"].find(
        {"award_afm": vat},
        {"tender_id": 1, "award_ada": 1, "award_amount_eur": 1,
         "tender_title": 1, "award_contractor": 1},
    ).limit(limit).to_list(limit)
    for row in links:
        tid = row.get("tender_id")
        if not tid:
            continue
        tkey = graph.node("Tender", tid, row.get("tender_title"))
        graph.edge(root_key, tkey, "company_participated", "tender_awards")
        ada = str(row.get("award_ada") or "")
        if ada:
            akey = graph.node("Award", ada, None,
                              value_eur=_money(row.get("award_amount_eur")))
            graph.edge(tkey, akey, "tender_award", "tender_awards")
    return graph.payload(root)


async def _project_links(db: Any, key: str, limit: int) -> dict[str, Any]:
    root = {"type": "Project", "id": key}
    graph = _Graph()
    project = await db["projects"].find_one({"key": key})
    if project is None:
        return graph.payload(root)
    pkey = graph.node("Project", key, project.get("canonical_title"),
                      stage=project.get("current_stage"),
                      authorities=project.get("authorities"))

    tenders = await db["tenders"].find(
        {"linked_to_project": key},
        {"_id": 1, "title": 1, "estimated_value_eur": 1, "deadline": 1},
    ).limit(limit).to_list(limit)
    for t in tenders:
        tkey = graph.node("Tender", t.get("_id"), t.get("title"),
                          value_eur=_money(t.get("estimated_value_eur")),
                          deadline=_iso(t.get("deadline")))
        graph.edge(pkey, tkey, "project_tender", "tenders.linked_to_project")

    funding_ids = {
        str(st.get("source_id")) for st in (project.get("stage_history") or [])
        if st.get("source") == "funding_calls" and st.get("source_id")
    }
    for fid in list(funding_ids)[:limit]:
        oid = _oid(fid)
        if oid is None:
            continue
        f = await db["funding_calls"].find_one(
            {"_id": oid}, {"subject": 1, "amount_eur": 1, "issue_date": 1,
                          "organization": 1})
        if f:
            fkey = graph.node("FundingCall", fid, f.get("subject"),
                              value_eur=_money(f.get("amount_eur")),
                              issued_at=_iso(f.get("issue_date")),
                              organization=f.get("organization"))
            graph.edge(fkey, pkey, "funding_project", "projects.stage_history")

    stages = project.get("stage_history") or []
    tender_ids = [str(s.get("source_id")) for s in stages
                  if s.get("source") == "tenders" and s.get("source_id")]
    for tid in tender_ids[:limit]:
        oid_t = _oid(tid)
        t = await db["tenders"].find_one(
            {"_id": oid_t} if oid_t else {"source_id": tid},
            {"_id": 1, "title": 1, "estimated_value_eur": 1,
             "deadline": 1})
        if t:
            tkey = graph.node("Tender", t.get("_id"), t.get("title"),
                              value_eur=_money(t.get("estimated_value_eur")),
                              deadline=_iso(t.get("deadline")))
            graph.edge(pkey, tkey, "project_tender", "projects.stage_history")

    award_ids = [str(s.get("source_id")) for s in stages
                 if s.get("source") == "awards" and s.get("source_id")]
    for aid in award_ids[:limit]:
        a = await db["awards"].find_one(
            {"$or": [{"ada": aid}, {"_id": aid}]},
            {"ada": 1, "subject": 1, "contractor_afm": 1,
             "contractor_name": 1, "amount_eur": 1})
        if a:
            akey = graph.node("Award", a.get("ada") or aid, a.get("subject"),
                              value_eur=_money(a.get("amount_eur")))
            graph.edge(akey, pkey, "award_project", "projects.stage_history")
            vat = str(a.get("contractor_afm") or "")
            if vat:
                ckey = graph.node("Company", vat,
                                  a.get("contractor_name"))
                graph.edge(ckey, akey, "company_awarded", "awards")

    contracts = []
    for adam in (project.get("adam_refs") or []):
        contracts.append(str(adam))
    for c in (project.get("contracts") or []):
        if c.get("adam"):
            contracts.append(str(c["adam"]))
    for s in stages:
        if s.get("source") == "kimdis_contracts" and s.get("source_id"):
            contracts.append(str(s["source_id"]))
    for adam in list(dict.fromkeys(contracts))[:limit]:
        c = await db["kimdis_contracts"].find_one(
            {"adam": adam},
            {"adam": 1, "title": 1, "contract_budget": 1,
             "total_cost_without_vat": 1, "contractors": 1})
        if not c:
            continue
        ckey = graph.node("Contract", adam, c.get("title"),
                          value_eur=_money(c.get("contract_budget")
                                           or c.get("total_cost_without_vat")))
        graph.edge(pkey, ckey, "project_contract", "projects")
        for contractor in (c.get("contractors") or [])[:5]:
            vat = str(contractor.get("vat_number") or "")
            if vat:
                company_key = graph.node(
                    "Company", vat, contractor.get("name"))
                graph.edge(company_key, ckey, "company_contracted",
                           "kimdis_contracts")
    return graph.payload(root)


async def _tender_links(db: Any, tender_id: str, limit: int) -> dict[str, Any]:
    root = {"type": "Tender", "id": tender_id}
    graph = _Graph()
    oid = _oid(tender_id)
    tender = await db["tenders"].find_one(
        {"_id": oid} if oid else {"source_id": tender_id},
        {"_id": 1, "title": 1, "linked_to_project": 1, "deadline": 1,
         "estimated_value_eur": 1})
    if tender is None:
        return graph.payload(root)
    tid = str(tender.get("_id"))
    tkey = graph.node("Tender", tid, tender.get("title"),
                      value_eur=_money(tender.get("estimated_value_eur")),
                      deadline=_iso(tender.get("deadline")))
    project_key = tender.get("linked_to_project")
    p = None
    if project_key and project_key != "QUEUE":
        p = await db["projects"].find_one(
            {"key": project_key}, {"key": 1, "canonical_title": 1})
    if p is None:
        p = await db["projects"].find_one(
            {"stage_history": {"$elemMatch": {
                "source": "tenders", "source_id": tid}}},
            {"key": 1, "canonical_title": 1})
    if p:
        pkey = graph.node("Project", p.get("key"), p.get("canonical_title"))
        graph.edge(pkey, tkey, "project_tender",
                   "tenders.linked_to_project" if project_key else
                   "projects.stage_history")

    rows = await db["tender_awards"].find(
        {"tender_id": tender.get("_id")},
        {"award_ada": 1, "award_afm": 1, "award_contractor": 1,
         "award_amount_eur": 1},
    ).limit(limit).to_list(limit)
    for row in rows:
        ada = str(row.get("award_ada") or "")
        if ada:
            akey = graph.node("Award", ada, None,
                              value_eur=_money(row.get("award_amount_eur")))
            graph.edge(tkey, akey, "tender_award", "tender_awards")
        vat = str(row.get("award_afm") or "")
        if vat:
            ckey = graph.node("Company", vat, row.get("award_contractor"))
            graph.edge(ckey, tkey, "company_participated", "tender_awards")
    return graph.payload(root)


async def _funding_links(db: Any, funding_id: str, limit: int) -> dict[str, Any]:
    root = {"type": "FundingCall", "id": funding_id}
    graph = _Graph()
    oid = _oid(funding_id)
    f = await db["funding_calls"].find_one(
        {"_id": oid} if oid else {"ada": funding_id},
        {"_id": 1, "subject": 1, "amount_eur": 1, "issue_date": 1,
         "organization": 1})
    if f is None:
        return graph.payload(root)
    fid = str(f.get("_id"))
    fkey = graph.node("FundingCall", fid, f.get("subject"),
                      value_eur=_money(f.get("amount_eur")),
                      issued_at=_iso(f.get("issue_date")),
                      organization=f.get("organization"))
    projects = await db["projects"].find(
        {"stage_history": {"$elemMatch": {
            "source": "funding_calls", "source_id": fid}}},
        {"key": 1, "canonical_title": 1, "current_stage": 1},
    ).limit(limit).to_list(limit)
    for p in projects:
        pkey = graph.node("Project", p.get("key"), p.get("canonical_title"),
                          stage=p.get("current_stage"))
        graph.edge(fkey, pkey, "funding_project", "projects.stage_history")
    return graph.payload(root)


async def _award_links(db: Any, ada: str, limit: int) -> dict[str, Any]:
    root = {"type": "Award", "id": ada}
    graph = _Graph()
    a = await db["awards"].find_one(
        {"$or": [{"ada": ada}, {"_id": ada}]},
        {"ada": 1, "subject": 1, "contractor_afm": 1, "contractor_name": 1,
         "amount_eur": 1, "issue_date": 1})
    if a is None:
        return graph.payload(root)
    aid = str(a.get("ada") or a.get("_id") or ada)
    akey = graph.node("Award", aid, a.get("subject"),
                      value_eur=_money(a.get("amount_eur")),
                      issued_at=_iso(a.get("issue_date")))
    vat = str(a.get("contractor_afm") or "")
    if vat:
        ckey = graph.node("Company", vat, a.get("contractor_name"))
        graph.edge(ckey, akey, "company_awarded", "awards")
    rows = await db["tender_awards"].find(
        {"award_ada": aid}, {"tender_id": 1, "tender_title": 1},
    ).limit(limit).to_list(limit)
    for row in rows:
        if row.get("tender_id"):
            tkey = graph.node("Tender", row["tender_id"],
                              row.get("tender_title"))
            graph.edge(tkey, akey, "tender_award", "tender_awards")
    p = await db["projects"].find_one(
        {"stage_history": {"$elemMatch": {
            "source": "awards", "source_id": aid}}},
        {"key": 1, "canonical_title": 1})
    if p:
        pkey = graph.node("Project", p.get("key"), p.get("canonical_title"))
        graph.edge(akey, pkey, "award_project", "projects.stage_history")
    contracts = await db["kimdis_contracts"].find(
        {"$or": [{"refs.decision_ada": aid}, {"refs.diavgeia_ada": aid}]},
        {"adam": 1, "title": 1},
    ).limit(limit).to_list(limit)
    for c in contracts:
        ckey = graph.node("Contract", c.get("adam"), c.get("title"))
        graph.edge(akey, ckey, "award_contract", "kimdis_contracts.refs")
    return graph.payload(root)


async def _contract_links(db: Any, adam: str, limit: int) -> dict[str, Any]:
    root = {"type": "Contract", "id": adam}
    graph = _Graph()
    c = await db["kimdis_contracts"].find_one(
        {"adam": adam},
        {"adam": 1, "title": 1, "contractors": 1, "organization_name": 1,
         "contract_budget": 1, "total_cost_without_vat": 1, "refs": 1})
    if c is None:
        return graph.payload(root)
    ckey = graph.node("Contract", adam, c.get("title"),
                      value_eur=_money(c.get("contract_budget")
                                       or c.get("total_cost_without_vat")),
                      authority=c.get("organization_name"))
    for contractor in (c.get("contractors") or [])[:limit]:
        vat = str(contractor.get("vat_number") or "")
        if vat:
            company_key = graph.node(
                "Company", vat, contractor.get("name"))
            graph.edge(company_key, ckey, "company_contracted",
                       "kimdis_contracts")
    p = await _project_for_adam(db, adam)
    if p:
        pkey = graph.node("Project", p.get("key"), p.get("canonical_title"))
        graph.edge(pkey, ckey, "project_contract", "projects")
    refs = c.get("refs") or {}
    for ada in (refs.get("decision_ada"), refs.get("diavgeia_ada")):
        if ada:
            a = await db["awards"].find_one(
                {"$or": [{"ada": str(ada)}, {"_id": str(ada)}]},
                {"ada": 1, "subject": 1})
            if a:
                akey = graph.node("Award", a.get("ada") or ada,
                                  a.get("subject"))
                graph.edge(akey, ckey, "award_contract",
                           "kimdis_contracts.refs")
    return graph.payload(root)


async def resolve_links(
    db: Any, kind: str, object_id: str, *, limit: int = 20,
) -> dict[str, Any]:
    kind = str(kind or "").strip().lower()
    limit = max(1, min(int(limit or 20), MAX_PER_TYPE))
    if kind == "company":
        return await _company_links(db, object_id, limit)
    if kind == "project":
        return await _project_links(db, object_id, limit)
    if kind == "tender":
        return await _tender_links(db, object_id, limit)
    if kind in {"funding", "fundingcall", "funding_call"}:
        return await _funding_links(db, object_id, limit)
    if kind == "award":
        return await _award_links(db, object_id, limit)
    if kind in {"contract", "contracts"}:
        return await _contract_links(db, object_id, limit)
    return {
        "root": {"type": kind, "id": object_id},
        "nodes": [], "edges": [], "counts": {"nodes": 0, "edges": 0},
        "note": ("Supported: company, project, tender, funding, award, "
                 "contract."),
    }


__all__ = ["resolve_links"]
