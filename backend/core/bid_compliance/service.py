from __future__ import annotations

import asyncio
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId

from backend.core.company_knowledge.service import tenant_id_for
from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.bid_compliance import (
    BidComplianceAssessment,
    BidEvidenceMatch,
    ComplianceStatus,
    EvidenceCandidate,
)
from backend.models.company_knowledge import EvidenceRef

CATEGORY_TYPES = {
    "participation_document": {"certification", "document", "partnership"},
    "guarantee": {"document"},
    "financial_capacity": {"financial", "document"},
    "technical_specification": {"technical", "project", "document"},
    "methodology": {"technical", "project", "document"},
    "staffing": {"personnel"},
    "timeline": {"technical", "project", "document"},
    "deliverable": {"technical", "project", "document"},
    "contract_term": {"document", "certification"},
    "other": {
        "project", "personnel", "certification", "partnership",
        "document", "financial", "technical",
    },
}
OWNER_ROLE = {
    "participation_document": "legal",
    "guarantee": "finance",
    "financial_capacity": "finance",
    "technical_specification": "technical",
    "methodology": "technical",
    "staffing": "hr",
    "timeline": "bid_manager",
    "deliverable": "technical",
    "contract_term": "legal",
    "other": "bid_manager",
}
ACTION = {
    "participation_document": "Σύνδεσε ή ανέβασε το απαιτούμενο δικαιολογητικό.",
    "guarantee": "Εξέδωσε/επιβεβαίωσε την εγγυητική και σύνδεσε το έγγραφο.",
    "financial_capacity": "Επιβεβαίωσε οικονομικά στοιχεία και σύνδεσε το επίσημο έγγραφο.",
    "technical_specification": "Σύνδεσε τεχνικό φυλλάδιο ή τεκμηρίωση που καλύπτει την προδιαγραφή.",
    "methodology": "Σύνδεσε εγκεκριμένη μεθοδολογία ή έργο αναφοράς.",
    "staffing": "Όρισε διαθέσιμο στέλεχος με τα απαιτούμενα προσόντα.",
    "timeline": "Επιβεβαίωσε χρονοδιάγραμμα/παραδοτέα.",
    "deliverable": "Επιβεβαίωσε παραδοτέο και σύνδεσε σχετική τεκμηρίωση.",
    "contract_term": "Έλεγξε τον όρο και σύνδεσε τη σχετική δήλωση/έγγραφο.",
    "other": "Έλεγξε την απαίτηση και σύνδεσε το κατάλληλο evidence.",
}
DOC_TYPE_HINTS = (
    ("guarantee", ("εγγυητ", "εγγύηση", "guarantee", "bond")),
    ("insurance", ("ασφαλιστ", "insurance")),
    ("financial", ("ισολογισμ", "φορολογικ", "οικονομικ", "τζιρ", "financial")),
    ("reference", ("βεβαιωσ", "εμπειρ", "reference", "συστατ")),
    ("methodology", ("μεθοδολογ", "methodology")),
    ("legal", ("καταστατικ", "νομιμοποιητ", "legal", "εκπροσωπηση")),
    ("policy", ("πολιτικ", "policy", "gdpr")),
    ("sla", ("sla", "service level")),
    ("declaration", ("δηλωσ", "declaration")),
    ("datasheet", ("datasheet", "τεχνικο φυλλαδιο", "τεχνικά χαρακτηριστικά")),
    ("manual", ("manual", "εγχειριδι")),
)
CATEGORY_DOC_TYPES = {
    "guarantee": {"guarantee"},
    "financial_capacity": {"financial"},
    "technical_specification": {"datasheet", "manual", "brochure", "methodology", "reference", "sla"},
    "methodology": {"methodology", "reference", "sla", "policy", "datasheet", "manual"},
    "deliverable": {"methodology", "reference", "sla", "policy", "datasheet", "manual"},
    "timeline": {"methodology", "reference", "sla", "policy"},
    "contract_term": {"legal", "policy", "declaration", "sla"},
    "participation_document": {
        "declaration", "insurance", "financial", "legal", "reference",
        "policy", "sla", "guarantee",
    },
}
STOPWORDS = {
    "απαιτειται", "απαιτουνται", "πρεπει", "οποιο", "οποια", "οπως",
    "συμφωνα", "με", "για", "των", "την", "της", "του", "στο", "στη",
    "και", "ή", "η", "το", "τα", "οι", "ο", "σε", "από", "που", "να",
    "the", "and", "for", "with", "must", "shall", "required",
}


def _fold(text: str) -> str:
    value = unicodedata.normalize("NFD", text or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", value).lower().strip()


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[α-ωά-ώa-z0-9]{3,}", _fold(text))
    return {word for word in words if word not in STOPWORDS}


def _score(requirement: str, candidate: str) -> tuple[float, list[str]]:
    wanted = _tokens(requirement)
    if not wanted:
        return 0.0, []
    found = _tokens(candidate)
    matched = sorted(wanted & found)
    return round(len(matched) / len(wanted), 3), matched


def _candidate_text(kind: str, row: dict[str, Any]) -> str:
    if kind == "document":
        return " ".join(str(row.get(key) or "") for key in (
            "title", "filename", "document_type", "summary", "document_type_gr"))
    if kind == "certification":
        return " ".join(str(row.get(key) or "") for key in (
            "name", "standard", "issuer", "scope"))
    if kind == "project":
        return " ".join(str(row.get(key) or "") for key in (
            "title", "summary", "client_name", "authority_name", "role")) + " " + " ".join(
                str(x) for x in (row.get("technologies") or []) + (row.get("cpv_codes") or []))
    if kind == "personnel":
        return " ".join(str(row.get(key) or "") for key in (
            "full_name", "role", "seniority")) + " " + " ".join(
                str(x) for x in (row.get("skills") or []) + (row.get("certifications") or []))
    if kind == "partnership":
        return " ".join(str(row.get(key) or "") for key in (
            "partner_name", "scope", "relationship_type")) + " " + " ".join(
                str(x) for x in (row.get("cpv_codes") or []))
    if kind == "financial":
        return " ".join(str(row.get(key) or "") for key in (
            "fiscal_year", "revenue_eur", "equity_eur", "financial_ratio"))
    return " ".join(str(row.get(key) or "") for key in (
        "title", "description", "delivery_capacity")) + " " + " ".join(
            str(x) for x in (row.get("cpv_codes") or []) + (row.get("keywords") or []))


def _expected_doc_types(text: str) -> set[str]:
    folded = _fold(text)
    return {kind for kind, needles in DOC_TYPE_HINTS
            if any(needle in folded for needle in needles)}


def _allowed_doc_types(category: str, text: str) -> set[str]:
    expected = _expected_doc_types(text)
    if expected:
        return expected
    return CATEGORY_DOC_TYPES.get(category, set())


def _label(kind: str, row: dict[str, Any]) -> str:
    if kind == "document":
        return str(row.get("filename") or row.get("title") or "έγγραφο")
    if kind == "certification":
        return str(row.get("name") or "πιστοποιητικό")
    if kind == "project":
        return str(row.get("title") or "έργο")
    if kind == "personnel":
        return str(row.get("full_name") or "στέλεχος")
    if kind == "partnership":
        return str(row.get("partner_name") or "συνεργασία")
    if kind == "financial":
        return "οικονομικά " + str(row.get("fiscal_year") or "")
    return str(row.get("title") or "ικανότητα")


def _refs(kind: str, row: dict[str, Any]) -> list[EvidenceRef]:
    if kind == "document":
        refs = [EvidenceRef(
            document_id=row["_id"],
            quote=str(row.get("filename") or row.get("title") or "")[:500],
        )]
        for raw in row.get("_page_refs") or []:
            try:
                refs.append(EvidenceRef.model_validate(raw))
            except Exception:  # noqa: BLE001
                continue
        return refs[:8]
    refs: list[EvidenceRef] = []
    raw_refs = list(row.get("evidence_refs") or []) + list(row.get("_project_evidence_refs") or [])
    for raw in raw_refs:
        try:
            refs.append(EvidenceRef.model_validate(raw))
        except Exception:  # noqa: BLE001
            if isinstance(raw, dict) and raw.get("document_id"):
                try:
                    refs.append(EvidenceRef.model_validate({
                        "document_id": raw["document_id"],
                        "page_number": raw.get("page_number"),
                        "quote": raw.get("quote") or "",
                    }))
                except Exception:  # noqa: BLE001
                    continue
    return refs


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        if isinstance(value, datetime):
            parsed = value
        else:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except Exception:  # noqa: BLE001
        return None


def _due(value: Any) -> datetime | None:
    parsed = _parse_dt(value)
    return parsed - timedelta(days=2) if parsed else None


async def _room(db: Any, user: Any, bid_id: str) -> dict[str, Any]:
    try:
        oid = ObjectId(bid_id)
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Invalid bid id") from exc
    room = await db["bid_rooms"].find_one({"_id": oid, "user_id": user.id})
    if not room:
        raise LookupError("Bid room not found")
    return room


async def _semantic_scores(
    requirements: list[dict[str, Any]],
    pool: list[tuple[str, dict[str, Any]]],
) -> dict[tuple[str, str], float]:
    if not requirements or not pool:
        return {}
    try:
        from backend.core.embeddings.embedder import embed_texts
    except Exception:  # noqa: BLE001
        return {}
    try:
        requirement_vectors = await asyncio.to_thread(
            embed_texts, [str(row.get("text") or "") for row in requirements], query=True)
        candidate_texts = [_candidate_text(kind, row) for kind, row in pool]
        candidate_vectors = await asyncio.to_thread(
            embed_texts, candidate_texts, query=False)
    except Exception:  # noqa: BLE001
        return {}
    scores: dict[tuple[str, str], float] = {}
    for index, requirement in enumerate(requirements):
        req_vector = requirement_vectors[index]
        for candidate_index, (kind, row) in enumerate(pool):
            cand_vector = candidate_vectors[candidate_index]
            dot = sum(a * b for a, b in zip(req_vector, cand_vector))
            req_norm = sum(a * a for a in req_vector) ** 0.5
            cand_norm = sum(b * b for b in cand_vector) ** 0.5
            if req_norm and cand_norm:
                scores[(kind, str(row.get("_id") or ""))] = round(dot / (req_norm * cand_norm), 3)
    return scores


async def _pool(db: Any, tenant_id: ObjectId) -> list[tuple[str, dict[str, Any]]]:
    rows: list[tuple[str, dict[str, Any]]] = []
    for kind, collection in (
        ("technical", "company_technical_capabilities"),
        ("project", "company_projects"),
        ("personnel", "company_personnel"),
        ("certification", "company_certifications"),
        ("partnership", "company_partnerships"),
        ("financial", "company_financial_capabilities"),
        ("document", "company_documents"),
    ):
        for row in await db[collection].find({"tenant_id": tenant_id}).to_list(500):
            rows.append((kind, row))
    projects = [row for kind, row in rows if kind == "project"]
    documents = [row for kind, row in rows if kind == "document"]
    if documents:
        legacy_ids = []
        for row in documents:
            try:
                legacy_ids.append(ObjectId(str(row.get("legacy_id"))))
            except Exception:  # noqa: BLE001
                continue
        if legacy_ids:
            legacy = await db["product_knowledge_documents"].find(
                {"_id": {"$in": legacy_ids}},
                {"facts": 1, "certifications": 1},
            ).to_list(1000)
            by_legacy = {str(row["_id"]): row for row in legacy}
            for document in documents:
                page_refs: list[dict[str, Any]] = []
                source = by_legacy.get(str(document.get("legacy_id"))) or {}
                for group in (source.get("facts") or [], source.get("certifications") or []):
                    for fact in group:
                        for evidence in (fact.get("evidence") or [])[:3]:
                            if not evidence.get("quote"):
                                continue
                            page_refs.append({
                                "document_id": document["_id"],
                                "page_number": evidence.get("page_number"),
                                "quote": str(evidence.get("quote") or "")[:600],
                            })
                document["_page_refs"] = page_refs[:8]
    if projects:
        project_ids = [row["_id"] for row in projects]
        evidence = await db["company_project_evidence"].find(
            {"project_id": {"$in": project_ids}}).to_list(2000)
        by_project: dict[str, list[dict[str, Any]]] = {}
        for row in evidence:
            by_project.setdefault(str(row.get("project_id")), []).append(row)
        for project in projects:
            refs = []
            for row in by_project.get(str(project.get("_id")), []):
                ref = row.get("evidence_ref") or {}
                refs.append({
                    "document_id": row.get("document_id"),
                    "page_number": ref.get("page_number"),
                    "quote": ref.get("quote") or "",
                })
            project["_project_evidence_refs"] = refs
    return rows


def _candidates(requirement: dict[str, Any],
                pool: list[tuple[str, dict[str, Any]]],
                semantic_scores: dict[tuple[str, str], float] | None = None) -> list[EvidenceCandidate]:
    allowed = CATEGORY_TYPES.get(requirement.get("category") or "other", CATEGORY_TYPES["other"])
    semantic_scores = semantic_scores or {}
    out: list[EvidenceCandidate] = []
    for kind, row in pool:
        if kind not in allowed:
            continue
        requirement_text = str(requirement.get("text") or "")
        lexical_score, matched = _score(requirement_text, _candidate_text(kind, row))
        score = lexical_score
        semantic = semantic_scores.get((kind, str(row.get("_id") or "")), 0.0)
        if semantic >= 0.55:
            score = max(score, semantic)
        expected_types = _expected_doc_types(requirement_text)
        if (kind == "document" and semantic >= 0.55 and lexical_score < 0.12
                and row.get("document_type") not in _allowed_doc_types(
                    requirement.get("category") or "other", requirement_text)):
            continue
        if kind == "document" and row.get("document_type") in expected_types:
            score = max(score, 0.4)
        if kind == "certification" and "πιστοποιητ" in _fold(requirement_text):
            score = max(score, 0.35)
        if kind == "financial" and requirement.get("category") == "financial_capacity":
            score = max(score, 0.25)
        if kind == "personnel" and requirement.get("category") == "staffing":
            score = max(score, 0.2)
        if score < 0.12:
            continue
        evidence_refs = _refs(kind, row)
        out.append(EvidenceCandidate(
            candidate_type=kind,
            candidate_id=str(row.get("_id") or ""),
            label=_label(kind, row),
            score=max(0.0, min(1.0, score)),
            matched_tokens=matched[:12],
            evidence_refs=evidence_refs,
            checks={
                "lexical": round(score, 3),
                "semantic": round(semantic, 3),
                "verification": row.get("verification_status") or "declared",
                "evidence_count": len(evidence_refs),
            },
        ))
    out.sort(key=lambda row: row.score, reverse=True)
    return out[:5]


def _assessment(requirement: dict[str, Any],
                matches: list[EvidenceCandidate], room: dict[str, Any]) -> BidComplianceAssessment:
    category = requirement.get("category") or "other"
    if matches:
        status: ComplianceStatus = "needs_review"
        gap = ""
        confidence = matches[0].score
    else:
        status = "missing"
        gap = "Δεν βρέθηκε επαρκές ή συνδεδεμένο εταιρικό evidence."
        confidence = 0.0
    return BidComplianceAssessment(
        tenant_id=requirement["tenant_id"],
        bid_id=requirement["bid_id"],
        requirement_id=requirement["_id"],
        created_by=requirement.get("created_by"),
        status=status,
        confidence=confidence,
        matches=matches,
        gap=gap,
        action=ACTION.get(category, ACTION["other"]),
        owner_role=OWNER_ROLE.get(category, OWNER_ROLE["other"]),
        due_at=_due(room.get("deadline")),
    )


async def match_requirements(user: Any, bid_id: str,
                             org: dict[str, Any] | None = None,
                             db: Any | None = None,
                             semantic: bool = False) -> dict[str, Any]:
    db = db if db is not None else get_db()
    room = await _room(db, user, bid_id)
    tenant_id = ObjectId(str(room.get("tenant_id") or user.id))
    requirements = await db["tender_requirements"].find({
        "tenant_id": tenant_id,
        "bid_id": room["_id"],
        "status": {"$ne": "superseded"},
    }).to_list(1000)
    pool = await _pool(db, tenant_id)
    semantic_scores: dict[tuple[str, str], float] = {}
    if semantic:
        try:
            from backend.core.bid_compliance.index import semantic_scores_from_index

            semantic_scores = await semantic_scores_from_index(
                user, requirements, org=org, db=db)
        except Exception:  # noqa: BLE001
            semantic_scores = {}
        if not semantic_scores:
            semantic_scores = await _semantic_scores(requirements, pool)
    for requirement in requirements:
        matches = _candidates(requirement, pool, semantic_scores)
        assessment = _assessment(requirement, matches, room)
        existing = await db["bid_compliance_assessments"].find_one({
            "tenant_id": tenant_id,
            "bid_id": room["_id"],
            "requirement_id": requirement["_id"],
        })
        payload = assessment.to_mongo()
        payload.pop("_id", None)
        payload.pop("created_at", None)
        payload["updated_at"] = utcnow()
        if existing:
            for preserve in ("owner_user_id", "due_at", "notes", "approved_by"):
                if existing.get(preserve) is not None:
                    payload[preserve] = existing[preserve]
            if existing.get("approved_by") and existing.get("status") in ("verified", "non_compliant"):
                payload["status"] = existing["status"]
            await db["bid_compliance_assessments"].update_one(
                {"_id": existing["_id"], "tenant_id": tenant_id}, {"$set": payload})
            assessment_id = existing["_id"]
        else:
            result = await db["bid_compliance_assessments"].insert_one(payload)
            assessment_id = result.inserted_id
        await db["bid_evidence_matches"].delete_many({
            "tenant_id": tenant_id,
            "bid_id": room["_id"],
            "requirement_id": requirement["_id"],
        })
        if matches:
            await db["bid_evidence_matches"].insert_many([
                BidEvidenceMatch(
                    tenant_id=tenant_id,
                    bid_id=room["_id"],
                    requirement_id=requirement["_id"],
                    candidate_type=row.candidate_type,
                    candidate_id=row.candidate_id,
                    label=row.label,
                    score=row.score,
                    matched_tokens=row.matched_tokens,
                    evidence_refs=row.evidence_refs,
                    checks=row.checks,
                ).to_mongo()
                for row in matches
            ])
        _ = assessment_id
    return await list_assessments(user, bid_id, org=org, db=db)


async def list_assessments(user: Any, bid_id: str,
                           org: dict[str, Any] | None = None,
                           db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    room = await _room(db, user, bid_id)
    tenant_id = ObjectId(str(room.get("tenant_id") or user.id))
    rows = await db["bid_compliance_assessments"].find({
        "tenant_id": tenant_id, "bid_id": room["_id"]
    }).to_list(1000)
    items = [BidComplianceAssessment.model_validate(row).model_dump(mode="json") for row in rows]
    by_status: dict[str, int] = {}
    for row in rows:
        status = row.get("status") or "needs_review"
        by_status[status] = by_status.get(status, 0) + 1
    requirements = await db["tender_requirements"].find({
        "tenant_id": tenant_id,
        "bid_id": room["_id"],
        "status": {"$ne": "superseded"},
    }).to_list(1000)
    mandatory_ids = {
        row["_id"] for row in requirements if row.get("mandatory")
    }
    blocking = [
        row for row in rows
        if row.get("requirement_id") in mandatory_ids
        and row.get("status") != "verified"
    ]
    verified = sum(
        1 for row in rows
        if row.get("requirement_id") in mandatory_ids and row.get("status") == "verified")
    gate = {
        "ready": bool(mandatory_ids) and not blocking,
        "mandatory": len(mandatory_ids),
        "verified": verified,
        "blocking": len(blocking),
        "missing": sum(1 for row in blocking if row.get("status") == "missing"),
        "needs_review": sum(1 for row in blocking if row.get("status") == "needs_review"),
        "non_compliant": sum(1 for row in blocking if row.get("status") == "non_compliant"),
    }
    return {
        "bid_id": str(room["_id"]),
        "total": len(items),
        "by_status": by_status,
        "gate": gate,
        "assessments": items,
    }


async def update_assessment(user: Any, bid_id: str, assessment_id: str,
                            data: dict[str, Any],
                            org: dict[str, Any] | None = None,
                            db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    room = await _room(db, user, bid_id)
    tenant_id = ObjectId(str(room.get("tenant_id") or user.id))
    try:
        oid = ObjectId(assessment_id)
        requirement_id = ObjectId(str(data["requirement_id"])) if data.get("requirement_id") else None
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Invalid assessment id") from exc
    query = {"_id": oid, "tenant_id": tenant_id, "bid_id": room["_id"]}
    if requirement_id is not None:
        query["requirement_id"] = requirement_id
    before = await db["bid_compliance_assessments"].find_one(query)
    fields: dict[str, Any] = {"updated_at": utcnow()}
    if data.get("status") in ("verified", "needs_review", "missing", "non_compliant"):
        fields["status"] = data["status"]
    if data.get("owner_role"):
        fields["owner_role"] = str(data["owner_role"])
    if data.get("notes") is not None:
        fields["notes"] = str(data["notes"])[:2000]
    if data.get("gap") is not None:
        fields["gap"] = str(data["gap"])[:2000]
    if data.get("action") is not None:
        fields["action"] = str(data["action"])[:2000]
    if data.get("due_at"):
        fields["due_at"] = _parse_dt(data["due_at"])
    if data.get("approved"):
        fields["approved_by"] = user.id
    result = await db["bid_compliance_assessments"].update_one(query, {"$set": fields})
    if not result.matched_count:
        raise LookupError("Assessment not found")
    row = await db["bid_compliance_assessments"].find_one(query)
    if before and data.get("status") and data.get("status") != before.get("status"):
        from backend.core.agent.bid_audit import record_bid_event
        await record_bid_event(
            user_id=user.id, bid_id=room["_id"],
            action="assessment.status_changed", entity_type="assessment",
            entity_id=str(oid), previous=before.get("status"),
            current=data.get("status"),
            metadata={"requirement_id": str(requirement_id or before.get("requirement_id") or "")},
        )
    return BidComplianceAssessment.model_validate(row).model_dump(mode="json")
