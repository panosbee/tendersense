from __future__ import annotations

import json
import re
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.core.ai.json_utils import loads_lenient
from backend.core.ai.llm_client import NO_THINKING, get_llm_client, get_llm_semaphore
from backend.core.company_knowledge.service import _jsonable, tenant_id_for
from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.bid_proposal import (
    BidProposalSection,
    ProposalCitation,
    ProposalCompositionPayload,
)

SECTION_SPECS = [
    ("executive_summary", "Σύνοψη"),
    ("company_profile", "Εταιρικό προφίλ"),
    ("understanding", "Κατανόηση απαιτήσεων"),
    ("technical_solution", "Τεχνική λύση"),
    ("methodology", "Μεθοδολογία υλοποίησης"),
    ("team", "Ομάδα έργου"),
    ("experience", "Προηγούμενη εμπειρία"),
    ("compliance", "Συμμόρφωση"),
    ("delivery", "Παράδοση & εγγυήσεις"),
    ("commercial_note", "Εμπορική επισήμανση"),
]
SECTION_TITLES = dict(SECTION_SPECS)
SECTION_CATEGORIES = {
    "understanding": {"participation_document", "contract_term", "other"},
    "technical_solution": {"technical_specification", "technical_capacity"},
    "methodology": {"methodology", "deliverable", "timeline"},
    "team": {"staffing"},
    "experience": {"technical_capacity", "other"},
    "compliance": set(),
    "delivery": {"deliverable", "timeline", "guarantee"},
}


def _short(value: Any, limit: int = 700) -> str:
    return " ".join(str(value or "").split())[:limit]


async def _context(user: Any, bid_id: str, org: dict[str, Any] | None,
                   db: Any) -> dict[str, Any]:
    try:
        room_id = ObjectId(bid_id)
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Invalid bid id") from exc
    room = await db["bid_rooms"].find_one({"_id": room_id, "user_id": user.id})
    if not room:
        raise LookupError("Bid room not found")
    tenant_id = ObjectId(str(room.get("tenant_id") or user.id))
    requirements = await db["tender_requirements"].find({
        "tenant_id": tenant_id, "bid_id": room_id, "status": {"$ne": "superseded"},
    }).to_list(2000)
    assessments = await db["bid_compliance_assessments"].find({
        "tenant_id": tenant_id, "bid_id": room_id,
    }).to_list(2000)
    by_requirement = {row.get("requirement_id"): row for row in assessments}
    evidence: list[dict[str, Any]] = []
    evidence_labels: dict[str, dict[str, Any]] = {}
    req_context = []
    unverified = []
    for requirement in requirements:
        assessment = by_requirement.get(requirement["_id"]) or {}
        status = assessment.get("status") or "missing"
        requirement_item = {
            "id": str(requirement["_id"]),
            "category": requirement.get("category"),
            "stage": requirement.get("stage"),
            "text": _short(requirement.get("text"), 600),
            "mandatory": bool(requirement.get("mandatory")),
            "status": status,
            "evidence": [],
        }
        if status == "verified":
            for match in assessment.get("matches") or []:
                for ref in match.get("evidence_refs") or []:
                    key = f"EV-{len(evidence) + 1}"
                    item = {
                        "label": key,
                        "candidate": match.get("label") or match.get("candidate_type") or "",
                        "document_id": ref.get("document_id"),
                        "page_number": ref.get("page_number"),
                        "quote": _short(ref.get("quote"), 500),
                    }
                    evidence.append(item)
                    evidence_labels[key] = item
                    requirement_item["evidence"].append(key)
        else:
            unverified.append({
                "text": requirement_item["text"],
                "status": status,
                "mandatory": requirement_item["mandatory"],
            })
        req_context.append(requirement_item)
    entity = await db["company_entities"].find_one({"tenant_id": tenant_id}) or {}
    projects = await db["company_projects"].find(
        {"tenant_id": tenant_id}).limit(12).to_list(12)
    personnel = await db["company_personnel"].find(
        {"tenant_id": tenant_id}).limit(12).to_list(12)
    certifications = await db["company_certifications"].find(
        {"tenant_id": tenant_id}).limit(20).to_list(20)
    technical = await db["company_technical_capabilities"].find(
        {"tenant_id": tenant_id}).limit(20).to_list(20)
    documents = await db["company_documents"].find(
        {"tenant_id": tenant_id}).limit(20).to_list(20)
    for document in documents:
        if document.get("verification_status") != "verified":
            continue
        key = f"CO-{len(evidence) + 1}"
        pages = document.get("pages") or []
        first_page = pages[0] if pages else {}
        item = {
            "label": key,
            "candidate": document.get("filename") or document.get("title") or "",
            "document_id": document.get("_id"),
            "page_number": first_page.get("page_number"),
            "quote": _short(first_page.get("text") or document.get("filename"), 500),
        }
        evidence.append(item)
        evidence_labels[key] = item
    for project in projects:
        if project.get("verification_status") != "verified":
            continue
        key = f"CO-{len(evidence) + 1}"
        item = {
            "label": key,
            "candidate": project.get("title") or "έργο",
            "document_id": None,
            "page_number": None,
            "quote": _short(project.get("summary") or project.get("title"), 500),
        }
        evidence.append(item)
        evidence_labels[key] = item
    for cert in certifications:
        if cert.get("verification_status") != "verified":
            continue
        key = f"CO-{len(evidence) + 1}"
        item = {
            "label": key,
            "candidate": cert.get("name") or "πιστοποιητικό",
            "document_id": None,
            "page_number": None,
            "quote": _short(cert.get("issuer") or cert.get("name"), 500),
        }
        evidence.append(item)
        evidence_labels[key] = item
    for person in personnel:
        if person.get("verification_status") != "verified":
            continue
        key = f"CO-{len(evidence) + 1}"
        item = {
            "label": key,
            "candidate": person.get("full_name") or "στέλεχος",
            "document_id": None,
            "page_number": None,
            "quote": _short(person.get("role") or person.get("full_name"), 500),
        }
        evidence.append(item)
        evidence_labels[key] = item
    for capability in technical:
        if capability.get("verification_status") != "verified":
            continue
        key = f"CO-{len(evidence) + 1}"
        item = {
            "label": key,
            "candidate": capability.get("title") or "ικανότητα",
            "document_id": None,
            "page_number": None,
            "quote": _short(capability.get("description") or capability.get("title"), 500),
        }
        evidence.append(item)
        evidence_labels[key] = item
    return {
        "bid_id": str(room_id),
        "tenant_id": str(tenant_id),
        "tender_id": str(room.get("tender_id") or ""),
        "title": room.get("title") or "",
        "authority": room.get("authority_name") or room.get("authority") or "",
        "deadline": room.get("deadline"),
        "entity": _jsonable(entity),
        "requirements": req_context,
        "unverified": unverified,
        "evidence": [item for item in evidence if item.get("quote") or item.get("page_number")],
        "evidence_labels": evidence_labels,
        "projects": _jsonable(projects),
        "personnel": _jsonable(personnel),
        "certifications": _jsonable(certifications),
        "technical": _jsonable(technical),
        "documents": _jsonable(documents),
    }


def _prompt(context: dict[str, Any]) -> str:
    compact = {
        "tender": {
            "title": context["title"],
            "authority": context["authority"],
            "deadline": context["deadline"],
        },
        "company": context["entity"],
        "requirements": context["requirements"][:80],
        "unverified_requirements": context["unverified"][:40],
        "verified_evidence": context["evidence"][:40],
        "projects": context["projects"][:12],
        "personnel": context["personnel"][:12],
        "certifications": context["certifications"][:20],
        "technical_capabilities": context["technical"][:20],
    }
    return json.dumps(compact, ensure_ascii=False, default=str)


async def _call_llm(context: dict[str, Any]) -> ProposalCompositionPayload:
    from backend.config import get_settings

    settings = get_settings()
    client = get_llm_client()
    system = (
        "Είσαι senior bid manager και τεχνικός συγγραφέας δημόσιων διαγωνισμών. "
        "Γράφεις επαγγελματική ελληνική τεχνική προσφορά, όχι μάρκετινγκ. "
        "Χρησιμοποίησε ΑΠΟΚΛΕΙΣΤΙΚΑ τα facts και τα verified evidence που δίνονται. "
        "Μην εφεύρεις πελάτες, έργα, πιστοποιήσεις, τεχνικά χαρακτηριστικά ή τιμές. "
        "Αν κάτι δεν τεκμηριώνεται, γράψε ρητά «Προς επιβεβαίωση» και βάλε το στα gaps. "
        "Κάθε ισχυρισμός πρέπει να παραπέμπει σε evidence label όπως [EV-1]. "
        "Επέστρεψε ΜΟΝΟ JSON με: summary_gr, sections[{key,title,body_md,citations}], gaps[]."
    )
    body = (
        "Απόδειξε ότι κατάλαβες τις απαιτήσεις και σύνθεσε πλήρη προσφορά. "
        "Χρησιμοποίησε αυτές τις ενότητες: " +
        ", ".join(f"{key} ({title})" for key, title in SECTION_SPECS) +
        ". Κάθε body_md να είναι ουσιαστικό, δομημένο και συγκεκριμένο. "
        "Οι πίνακες συμμόρφωσης να είναι σαφείς. "
        "Το commercial_note δεν πρέπει να περιέχει εφευρημένη τιμή.\\n\\n" +
        _prompt(context)
    )
    async with get_llm_semaphore():
        response = await client.chat.completions.create(
            model=settings.llm_model_reasoner,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": body},
            ],
            temperature=0.2,
            max_tokens=min(int(settings.llm_max_tokens), 24000),
            response_format={"type": "json_object"},
            extra_body=NO_THINKING,
        )
    raw = response.choices[0].message.content if response.choices else ""
    try:
        parsed = loads_lenient(raw or "")
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"LLM returned invalid proposal JSON: {raw[:300]}") from exc
    return ProposalCompositionPayload.model_validate(parsed)


async def generate_proposal(user: Any, bid_id: str,
                            org: dict[str, Any] | None = None,
                            db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    context = await _context(user, bid_id, org, db)
    if not context["requirements"]:
        raise LookupError("Δεν υπάρχουν requirements. Κάνε extraction πρώτα.")
    payload = await _call_llm(context)
    if not payload.sections:
        raise ValueError("Το LLM δεν επέστρεψε ενότητες.")
    tenant_id = ObjectId(str(context.get("tenant_id") or user.id))
    bid_oid = ObjectId(bid_id)
    tender_oid = ObjectId(str(context["tender_id"])) if context["tender_id"] else None
    if tender_oid is None:
        raise LookupError("Bid room has no valid tender")
    for section in payload.sections:
        key = str(section.key or "").strip()
        if not key:
            continue
        title = section.title or SECTION_TITLES.get(key, key)
        citations = []
        cited_labels = [str(label) for label in (section.citations or [])]
        for label in re.findall(r"\[((?:EV|CO)-\d+)\]", str(section.body_md or "")):
            if label not in cited_labels:
                cited_labels.append(label)
        section_gaps = list(payload.gaps or [])
        body_md = str(section.body_md or "")
        for label in cited_labels:
            item = context["evidence_labels"].get(str(label))
            if not item:
                section_gaps.append(f"Μη επαληθευμένη παραπομπή {label} — αφαιρέθηκε από το evidence.")
                body_md = body_md.replace(f"[{label}]", "")
                continue
            try:
                citations.append(ProposalCitation(
                    label=str(label),
                    document_id=ObjectId(str(item["document_id"])) if item.get("document_id") else None,
                    page_number=item.get("page_number"),
                    quote=str(item.get("quote") or "")[:600],
                ))
            except Exception:  # noqa: BLE001
                section_gaps.append(f"Μη έγκυρη παραπομπή {label}.")
        row = BidProposalSection(
            tenant_id=tenant_id,
            bid_id=bid_oid,
            tender_id=tender_oid,
            created_by=user.id,
            section_key=key,
            title=title,
            body_md=body_md,
            citations=citations,
            status="draft",
            version=1,
            model=get_settings_model(),
            gaps=section_gaps[:20],
        )
        existing = await db["bid_proposal_sections"].find_one({
            "tenant_id": tenant_id, "bid_id": bid_oid, "section_key": key})
        update = row.to_mongo()
        update.pop("_id", None)
        update.pop("created_at", None)
        update["updated_at"] = utcnow()
        if existing:
            update["version"] = int(existing.get("version") or 1) + 1
            update["created_at"] = existing.get("created_at") or utcnow()
        await db["bid_proposal_sections"].update_one(
            {"tenant_id": tenant_id, "bid_id": bid_oid, "section_key": key},
            {"$set": update},
            upsert=True,
        )
    return await list_proposal(user, bid_id, org=org, db=db)


def get_settings_model() -> str:
    from backend.config import get_settings

    return str(get_settings().llm_model_reasoner)


async def list_proposal(user: Any, bid_id: str,
                        org: dict[str, Any] | None = None,
                        db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    try:
        bid_oid = ObjectId(bid_id)
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Invalid bid id") from exc
    room = await db["bid_rooms"].find_one({"_id": bid_oid, "user_id": user.id})
    if not room:
        raise LookupError("Bid room not found")
    tenant_id = ObjectId(str(room.get("tenant_id") or user.id))
    rows = await db["bid_proposal_sections"].find({
        "tenant_id": tenant_id, "bid_id": bid_oid}).to_list(200)
    items = [BidProposalSection.model_validate(row).model_dump(mode="json") for row in rows]
    return {"bid_id": str(bid_oid), "sections": items, "total": len(items)}


async def update_section(user: Any, bid_id: str, section_id: str,
                         data: dict[str, Any],
                         org: dict[str, Any] | None = None,
                         db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    try:
        bid_oid = ObjectId(bid_id)
        section_oid = ObjectId(section_id)
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Invalid id") from exc
    room = await db["bid_rooms"].find_one({"_id": bid_oid, "user_id": user.id})
    if not room:
        raise LookupError("Bid room not found")
    tenant_id = ObjectId(str(room.get("tenant_id") or user.id))
    before = await db["bid_proposal_sections"].find_one({"_id": section_oid})
    fields: dict[str, Any] = {"updated_at": utcnow()}
    if data.get("status") in ("draft", "reviewed", "approved", "stale"):
        fields["status"] = data["status"]
    if data.get("body_md") is not None:
        fields["body_md"] = str(data["body_md"])[:60000]
    if data.get("status") == "approved":
        fields["approved_by"] = user.id
    result = await db["bid_proposal_sections"].update_one(
        {"_id": section_oid, "tenant_id": tenant_id, "bid_id": bid_oid},
        {"$set": fields})
    if not result.matched_count:
        raise LookupError("Section not found")
    row = await db["bid_proposal_sections"].find_one({"_id": section_oid})
    if data.get("status") and data.get("status") != (before or {}).get("status"):
        from backend.core.agent.bid_audit import record_bid_event
        await record_bid_event(
            user_id=user.id, bid_id=bid_oid,
            action="proposal.section_status_changed", entity_type="proposal_section",
            entity_id=str(section_oid), previous=(before or {}).get("status"),
            current=data.get("status"),
        )
    return BidProposalSection.model_validate(row).model_dump(mode="json")
