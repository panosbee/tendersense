"""Pre-tender window finding engine.

Deterministic stage/CPV/authority checks only. The output is an estimated
window, never a single promised date.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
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

PRE_STAGES = (
    "funding_call", "included", "technical_sheet", "feasibility",
    "commitment", "programmatic", "budget_revision", "consultation",
)
CLOSED_STAGES = {"tendered", "awarded", "contract", "payments"}

WINDOW_DAYS = {
    "funding_call": (120, 240),
    "included": (90, 180),
    "technical_sheet": (60, 150),
    "feasibility": (60, 150),
    "commitment": (45, 120),
    "programmatic": (45, 120),
    "budget_revision": (30, 90),
    "consultation": (30, 90),
}

MIN_BUDGET_EUR = 500_000.0


def _f(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _budget(project: dict[str, Any]) -> float | None:
    for key in ("budget_current", "budget_eur", "amount_eur",
                "estimated_value_eur"):
        value = _f(project.get(key))
        if value and value > 0:
            return value
    return None


def _latest_stage(project: dict[str, Any]) -> dict[str, Any]:
    history = project.get("stage_history") or []
    if not history:
        return {}
    return max(
        history,
        key=lambda s: str(s.get("date") or ""),
    )


def _is_closed(project: dict[str, Any]) -> bool:
    if str(project.get("current_stage") or "") in CLOSED_STAGES:
        return True
    return any(
        str(s.get("stage") or "") in CLOSED_STAGES
        for s in (project.get("stage_history") or [])
    )


def _parse_dt(value: Any) -> datetime | None:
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


def _days_left(value: datetime | None, now: datetime | None = None) -> int | None:
    if not value:
        return None
    now = now or datetime.now(UTC)
    return max(0, (value.date() - now.date()).days)


def _candidate(
    *,
    source: str,
    source_id: str,
    title: str,
    authority: str = "",
    cpv_codes: list[str] | None = None,
    budget: float | None = None,
    window_from: Any = None,
    window_to: Any = None,
    published_at: Any = None,
    url: str = "",
    confidence: float = 0.5,
    quote: str = "",
) -> dict[str, Any]:
    return {
        "source": source,
        "source_id": source_id,
        "title": str(title or "").strip()[:300],
        "authority": str(authority or "").strip()[:200],
        "cpv_codes": [str(c) for c in (cpv_codes or []) if str(c).strip()][:12],
        "budget": _f(budget) if budget else None,
        "window_from": _parse_dt(window_from),
        "window_to": _parse_dt(window_to),
        "published_at": _parse_dt(published_at),
        "url": str(url or ""),
        "confidence": max(0.0, min(1.0, float(confidence or 0))),
        "quote": str(quote or "").strip()[:700],
    }


def _twin_candidate(
    row: dict[str, Any], authorities: list[str],
) -> dict[str, Any] | None:
    fields = row.get("fields") or {}
    budget_field = fields.get("budget") or {}
    budget_value = (budget_field.get("value") or {}) if isinstance(budget_field, dict) else {}
    budget = _f(
        budget_value.get("last")
        if isinstance(budget_value, dict) else None
    )
    if budget is None and isinstance(budget_value, dict):
        budget = _f(budget_value.get("max") or budget_value.get("min"))
    cpv_field = fields.get("cpv_families") or {}
    cpv_value = (cpv_field.get("value") or []) if isinstance(cpv_field, dict) else []
    window_field = fields.get("publication_window") or {}
    window_value = (window_field.get("value") or {}) if isinstance(window_field, dict) else {}
    title = str(row.get("project_title") or row.get("key") or "")
    if not title:
        return None
    authority = authorities[0] if authorities else str(row.get("authority") or "")
    return _candidate(
        source="future_twin",
        source_id=str(row.get("key") or ""),
        title=title,
        authority=authority,
        cpv_codes=cpv_value if isinstance(cpv_value, list) else [],
        budget=budget,
        window_from=(window_value.get("from") if isinstance(window_value, dict) else None),
        window_to=(window_value.get("to") if isinstance(window_value, dict) else None),
        published_at=row.get("updated_at"),
        url="/radar",
        confidence=float(row.get("overall_confidence") or 0.8),
        quote=(
            f"Future Tender Twin: {title[:220]}"
            + (f" · budget {budget:,.0f}€" if budget else "")
        ),
    )


def _ted_candidate(
    row: dict[str, Any], *, lead: dict[str, Any],
) -> dict[str, Any] | None:
    title = str(row.get("title") or "")
    pub_number = str(row.get("publication_number") or "")
    if not title or not pub_number:
        return None
    pub = _parse_dt(row.get("publication_date"))
    median = _f(lead.get("median_days"))
    max_days = _f(lead.get("max"))
    mid = int(median) if median is not None else 4
    upper = int(max_days) if max_days is not None else 8
    window_to = (pub + timedelta(days=max(upper, mid + 2))) if pub else None
    return _candidate(
        source="ted",
        source_id=pub_number,
        title=title,
        authority=str(row.get("buyer_name") or ""),
        cpv_codes=row.get("cpv_codes") or [],
        budget=row.get("amount_eur"),
        window_from=pub,
        window_to=window_to,
        published_at=pub,
        url=str(row.get("html_url") or row.get("xml_url") or ""),
        confidence=0.65,
        quote=(
            f"TED {pub_number}: {title[:220]}"
            + (f" · {float(row['amount_eur']):,.0f}€" if row.get("amount_eur") else "")
        ),
    )


def _funding_candidate(row: dict[str, Any]) -> dict[str, Any] | None:
    title = str(row.get("subject") or "")
    if not title:
        return None
    issue = _parse_dt(row.get("issue_date"))
    return _candidate(
        source="funding_call",
        source_id=str(row.get("_id") or row.get("ada") or ""),
        title=title,
        authority=str(row.get("organization") or ""),
        cpv_codes=row.get("cpv_codes") or [],
        budget=row.get("amount_eur"),
        window_from=issue,
        window_to=(issue + timedelta(days=60)) if issue else None,
        published_at=issue,
        url=str(row.get("url") or ""),
        confidence=0.55,
        quote=(
            f"Χρηματοδότηση: {title[:220]}"
            + (f" · {float(row['amount_eur']):,.0f}€" if row.get("amount_eur") else "")
        ),
    )


def _signal_candidate(row: dict[str, Any]) -> dict[str, Any] | None:
    title = str(row.get("subject") or "")
    if not title:
        return None
    issue = _parse_dt(row.get("issue_date"))
    return _candidate(
        source="pre_tender_signal",
        source_id=str(row.get("_id") or row.get("ada") or ""),
        title=title,
        authority=str(row.get("organization") or ""),
        published_at=issue,
        window_from=issue,
        window_to=(issue + timedelta(days=45)) if issue else None,
        url=str(row.get("url") or ""),
        confidence=0.5,
        quote=f"Προ-διαγωνιστικό σήμα: {title[:220]}",
    )


def _candidate_score(
    candidate: dict[str, Any], *, cpv2: str, company_auths: set[str],
    now: datetime,
) -> tuple[float, bool, bool]:
    cpv_match = bool(cpv2) and any(
        str(c).startswith(cpv2) for c in (candidate.get("cpv_codes") or []))
    auth_match = bool(candidate.get("authority")) and (
        candidate["authority"] in company_auths)
    if not cpv_match and not auth_match:
        return (-1.0, cpv_match, auth_match)
    weights = {"future_twin": 5.0, "ted": 4.0,
               "funding_call": 3.0, "pre_tender_signal": 2.0}
    score = weights.get(candidate.get("source") or "", 1.0)
    score += 2.0 if cpv_match else 0.0
    score += 2.0 if auth_match else 0.0
    if candidate.get("budget") and float(candidate["budget"]) >= MIN_BUDGET_EUR:
        score += 1.0
    window_to = candidate.get("window_to")
    if isinstance(window_to, datetime):
        score += 1.0 if window_to >= now else -2.0
    return (score, cpv_match, auth_match)


def build_pre_tender_from_candidates(
    *,
    org_id: ObjectId,
    vat: str,
    company: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> dict[str, Any] | None:
    vat = normalize_vat(vat)
    if not vat or not company or not candidates:
        return None
    name = str(company.get("name") or vat)
    cpv2 = "".join(c for c in str(company.get("cpv2") or "") if c.isdigit())[:2]
    company_auths = {
        str(a).strip() for a in (company.get("top_authorities") or [])
        if str(a).strip()
    }
    now = datetime.now(UTC)
    best: tuple[float, dict[str, Any], bool, bool] | None = None
    for candidate in candidates:
        score, cpv_match, auth_match = _candidate_score(
            candidate, cpv2=cpv2, company_auths=company_auths, now=now)
        if score < 0:
            continue
        if best is None or score > best[0]:
            best = (score, candidate, cpv_match, auth_match)
    if not best:
        return None

    _score, candidate, cpv_match, auth_match = best
    source = str(candidate.get("source") or "pre_tender")
    title = str(candidate.get("title") or "")
    budget = _f(candidate.get("budget"))
    window_from = candidate.get("window_from")
    window_to = candidate.get("window_to")
    authority = str(candidate.get("authority") or "")
    published = candidate.get("published_at")
    deadline_days = _days_left(window_to, now) if isinstance(window_to, datetime) else None
    expired = bool(isinstance(window_to, datetime) and window_to < now)
    severity = "high" if budget and budget >= 5_000_000 else (
        "medium" if (budget and budget >= 1_000_000)
        or source == "future_twin" else "low")
    if expired:
        severity = "low" if severity == "medium" else severity
    confidence = float(candidate.get("confidence") or 0.5)
    confidence += 0.05 if cpv_match else 0.0
    confidence += 0.05 if auth_match else 0.0
    if not budget:
        confidence -= 0.05
    confidence = round(max(0.35, min(0.88, confidence)), 3)

    from_label, now_label = "—", "—"
    if isinstance(window_from, datetime):
        from_label = window_from.date().isoformat()
    if isinstance(window_to, datetime):
        now_label = window_to.date().isoformat()
    window_text = (
        f"{from_label} → {now_label}" if from_label != "—" else "χωρίς μετρημένο παράθυρο"
    )
    if expired:
        window_text += " (πέρασε — παρακολούθηση)"
    source_label = {
        "future_twin": "Future Tender Twin",
        "ted": "TED early warning",
        "funding_call": "Χρηματοδότηση / ένταξη",
        "pre_tender_signal": "Προ-διαγωνιστικό σήμα",
    }.get(source, source)
    budget_text = f"{budget:,.0f}€" if budget else "ποσό σε αποχή"
    summary = (
        f"{source_label}: {title[:220]}. {budget_text}. "
        f"Παράθυρο: {window_text}."
        + (" Ίδιο CPV." if cpv_match else "")
        + (" Ίδιος φορέας." if auth_match else "")
    )
    if source == "ted":
        why_now = (
            "Το TED δημοσιεύει πριν από τα εθνικά portals. "
            "Ιστορικό lead-time TED → ΕΣΗΔΗΣ: ~4 ημέρες (0-8, n=2). "
            "Η ένδειξη είναι έγκαιρη προειδοποίηση, όχι εγγύηση."
        )
    elif source == "future_twin":
        why_now = (
            "Το Future Tender Twin δείχνει έργο που χρηματοδοτήθηκε/ωρίμασε "
            "και δεν έχει ακόμη προκηρυχθεί. Το παράθυρο είναι εκτίμηση."
        )
    else:
        why_now = (
            "Το σήμα αφορά προ-διαγωνιστικό στάδιο (χρηματοδότηση/ένταξη/διαβούλευση). "
            "Απαιτείται ανθρώπινη επαλήθευση."
        )
    actions = [
        {
            "action": "Προετοίμασε προκαταρκτική προσέγγιση/partner list.",
            "owner_role": "sales",
            "urgency": "30d",
            "rationale": f"Παράθυρο: {window_text}.",
        },
        {
            "action": "Παρακολούθησε τον φορέα/ΤΕD για προκήρυξη.",
            "owner_role": "analyst",
            "urgency": "7d",
            "rationale": "Προ-διαγωνιστικό σήμα.",
        },
        {
            "action": "Έλεγξε απαιτήσεις/προδιαγραφές πριν από την προετοιμασία.",
            "owner_role": "bid_manager",
            "urgency": "30d",
            "rationale": "Δεν υπάρχει ακόμη τελικό τεύχος.",
        },
    ]
    observed = published or window_from or now
    evidence = [{
        "source": source,
        "source_type": "structured",
        "url": candidate.get("url") or "",
        "quote": candidate.get("quote") or title[:500],
        "observed_at": observed,
        "source_hash": stable_hash(source, candidate.get("source_id"), title)[:24],
        "reliability": 0.9 if source in ("ted", "future_twin") else 0.75,
    }]
    graph_path = [{
        "from": name,
        "relation": "MATCHES_CPV" if cpv_match else "HAS_AUTHORITY_HISTORY",
        "to": title[:180],
        "source": source,
        "confidence": 0.7,
    }]
    if authority:
        graph_path.append({
            "from": title[:180],
            "relation": "BUYER",
            "to": authority[:180],
            "source": source,
            "confidence": 0.8,
        })
    created = now
    source_prefix = "TED early warning" if source == "ted" else "Pre-tender"
    return {
        "dedup_key": dedup_key(
            "pre_tender", f"{vat}:{source}:{candidate.get('source_id')}"),
        "org_id": org_id,
        "scope": "org",
        "type": "pre_tender",
        "severity": severity,
        "severity_rank": severity_rank(severity),
        "status": "new",
        "title": f"{source_prefix}: {title[:180]}",
        "summary": summary[:1200],
        "why_now": why_now[:2000],
        "entities": [{
            "kind": "company", "name": name, "afm": vat,
            "lei": "", "role": "candidate",
        }],
        "authority": {"name": authority[:160], "afm": ""} if authority else None,
        "tender_ids": [],
        "award_ids": [],
        "contract_ids": [],
        "project_ids": [str(candidate.get("source_id"))] if source == "future_twin" else [],
        "graph_path": graph_path,
        "evidence": evidence,
        "materiality": {
            "contract_eur": round(budget, 2) if budget else None,
            "pipeline_eur": round(budget, 2) if budget else None,
            "dependency_pct": None,
            "deadline_days": deadline_days,
            "exposure_eur": round(budget, 2) if budget else None,
        },
        "confidence": {
            "score": confidence,
            "coverage": round(
                (1 if cpv_match else 0) + (1 if auth_match else 0)
                + (1 if budget else 0), 2) / 3,
            "corroboration_n": 1,
            "contradiction_n": 0,
            "reason": f"{source_label} + CPV/authority match.",
        },
        "actions": actions,
        "algorithm": {
            "name": "pre_tender",
            "version": "2.0",
            "input_hash": stable_hash(
                vat, source, candidate.get("source_id"), title)[:32],
            "run_id": "",
        },
        "valid_from": created,
        "valid_to": None,
        "supersedes": None,
        "feedback": dict(DEFAULT_FEEDBACK),
        "outcome": dict(DEFAULT_OUTCOME),
        "note": (
            "Pre-tender εκτίμηση από δημόσια δεδομένα (TED/Twin/funding/signals). "
            "Το παράθυρο δεν είναι εγγύηση· απαιτείται ανθρώπινη επαλήθευση."
        ),
        "created_at": created,
        "updated_at": created,
    }


def build_pre_tender_finding(
    *,
    org_id: ObjectId,
    vat: str,
    company: dict[str, Any],
    projects: list[dict[str, Any]],
) -> dict[str, Any] | None:
    vat = normalize_vat(vat)
    if not vat or not company:
        return None
    name = str(company.get("name") or vat)
    cpv2 = "".join(c for c in str(company.get("cpv2") or "") if c.isdigit())[:2]
    company_auths = {
        str(a).strip()
        for a in (company.get("top_authorities") or [])
        if str(a).strip()
    }

    best: tuple[float, dict[str, Any], dict[str, Any], bool, bool] | None = None
    for project in projects:
        if _is_closed(project):
            continue
        stage = str(project.get("current_stage") or "")
        if stage not in PRE_STAGES:
            continue
        budget = _budget(project)
        if not budget or budget < MIN_BUDGET_EUR:
            continue
        cpvs = [str(c) for c in (project.get("cpv_all") or [])]
        cpv_match = bool(cpv2) and any(c.startswith(cpv2) for c in cpvs)
        auths = {str(a).strip() for a in (project.get("authorities") or [])}
        auth_match = bool(company_auths & auths)
        if not cpv_match and not auth_match:
            continue
        stage_rank = len(PRE_STAGES) - PRE_STAGES.index(stage)
        strength = (
            (2.0 if cpv_match else 0.0)
            + (2.0 if auth_match else 0.0)
            + stage_rank * 0.1
            + min(budget / 10_000_000, 1.0)
        )
        if best is None or strength > best[0]:
            best = (strength, project, {
                "stage": stage, "budget": budget,
                "cpv_match": cpv_match, "auth_match": auth_match,
            }, cpv_match, auth_match)

    if not best:
        return None

    _strength, project, info, cpv_match, auth_match = best
    key = str(project.get("key") or project.get("_id") or "")
    if not key:
        return None
    title = str(project.get("canonical_title") or project.get("title") or key)
    authority = next(
        (str(a) for a in (project.get("authorities") or []) if str(a).strip()),
        "",
    )
    low, high = WINDOW_DAYS.get(info["stage"], (60, 150))
    stage_doc = _latest_stage(project)
    cpv_text = ", ".join((project.get("cpv_all") or [])[:4])
    budget = info["budget"]
    now = now_utc()

    evidence = [{
        "source": "projects",
        "source_type": "structured",
        "url": "",
        "quote": (
            f"Έργο «{title[:180]}», στάδιο {info['stage']}, "
            f"προϋπολογισμός {budget:,.0f}€."
        ),
        "observed_at": project.get("last_seen") or project.get("first_seen"),
        "source_hash": stable_hash("projects", key, info["stage"])[:24],
        "reliability": 0.85,
    }]
    if stage_doc:
        evidence.append({
            "source": str(stage_doc.get("source") or "stage_history"),
            "source_type": "structured",
            "url": "",
            "quote": (
                f"Στάδιο {stage_doc.get('stage')} · "
                f"{str(stage_doc.get('title') or '')[:160]}"
            ),
            "observed_at": stage_doc.get("date"),
            "source_hash": stable_hash("stage", key, stage_doc.get("stage"))[:24],
            "reliability": 0.8,
        })
    if cpv_text:
        evidence.append({
            "source": "projects.cpv_all",
            "source_type": "structured",
            "url": "",
            "quote": f"CPV: {cpv_text}",
            "observed_at": None,
            "source_hash": stable_hash("cpv", key, cpv_text)[:24],
            "reliability": 0.85,
        })
    if authority:
        evidence.append({
            "source": "projects.authorities",
            "source_type": "structured",
            "url": "",
            "quote": f"Φορέας: {authority[:180]}",
            "observed_at": None,
            "source_hash": stable_hash("authority", key, authority)[:24],
            "reliability": 0.85,
        })

    severity = "high" if budget >= 5_000_000 else (
        "medium" if budget >= 1_000_000 else "low")
    match_bits = []
    if cpv_match:
        match_bits.append("ίδια CPV οικογένεια")
    if auth_match:
        match_bits.append("ίδιος φορέας στο ιστορικό")
    summary = (
        f"Έργο «{title[:180]}» με προϋπολογισμό {budget:,.0f}€ "
        f"σε στάδιο {info['stage']}. "
        + ("Match: " + ", ".join(match_bits) + ". " if match_bits else "")
        + f"Εκτιμώμενο παράθυρο διαγωνισμού: {low}-{high} ημέρες."
    )
    graph_path = [{
        "from": name,
        "relation": "MATCHES_CPV" if cpv_match else "HAS_AUTHORITY_HISTORY",
        "to": title[:180],
        "source": "projects",
        "confidence": 0.7,
    }]
    if authority:
        graph_path.append({
            "from": title[:180],
            "relation": "AUTHORITY",
            "to": authority[:180],
            "source": "projects",
            "confidence": 0.8,
        })

    actions = [
        {
            "action": "Προετοίμασε προκαταρκτική προσέγγιση/partner list.",
            "owner_role": "sales",
            "urgency": "30d",
            "rationale": f"Εκτιμώμενο παράθυρο {low}-{high} ημέρες.",
        },
        {
            "action": "Παρακολούθησε τον φορέα για προκήρυξη/διαβούλευση.",
            "owner_role": "analyst",
            "urgency": "7d",
            "rationale": "Το έργο είναι σε προ-διαγωνιστικό στάδιο.",
        },
        {
            "action": "Έλεγξε απαιτήσεις/προδιαγραφές πριν από την προετοιμασία.",
            "owner_role": "bid_manager",
            "urgency": "30d",
            "rationale": "Δεν υπάρχει ακόμη τεύχος διαγωνισμού.",
        },
    ]

    return {
        "dedup_key": dedup_key("pre_tender", f"{vat}:{key}"),
        "org_id": org_id,
        "scope": "org",
        "type": "pre_tender",
        "severity": severity,
        "severity_rank": severity_rank(severity),
        "status": "new",
        "title": "Pre-tender: " + title[:180],
        "summary": summary[:1200],
        "why_now": (
            "Το έργο εμφανίζεται σε προ-διαγωνιστικό στάδιο με "
            "χρηματοδότηση/ωριμότητα και ταιριάζει με το προφίλ της εταιρείας. "
            "Το παράθυρο είναι εκτίμηση, όχι δέσμευση."
        ),
        "entities": [{
            "kind": "company", "name": name, "afm": vat,
            "lei": "", "role": "candidate",
        }],
        "authority": {"name": authority[:160], "afm": ""} if authority else None,
        "tender_ids": [],
        "award_ids": [],
        "contract_ids": [],
        "project_ids": [key],
        "graph_path": graph_path,
        "evidence": evidence,
        "materiality": {
            "contract_eur": round(budget, 2),
            "pipeline_eur": round(budget, 2),
            "dependency_pct": None,
            "deadline_days": low,
            "exposure_eur": round(budget, 2),
        },
        "confidence": {
            "score": round(min(
                0.85, 0.4 + (0.15 if cpv_match else 0)
                + (0.15 if auth_match else 0) + 0.1), 2),
            "coverage": round(
                (1 if cpv_match else 0) + (1 if auth_match else 0)
                + (1 if stage_doc else 0), 2) / 3,
            "corroboration_n": len(evidence),
            "contradiction_n": 0,
            "reason": "Στάδιο + CPV/φορέας + προϋπολογισμός.",
        },
        "actions": actions,
        "algorithm": {
            "name": "pre_tender",
            "version": "1.0",
            "input_hash": stable_hash(vat, key, info["stage"])[:32],
            "run_id": "",
        },
        "valid_from": now,
        "valid_to": None,
        "supersedes": None,
        "feedback": dict(DEFAULT_FEEDBACK),
        "outcome": dict(DEFAULT_OUTCOME),
        "note": (
            "Pre-tender εκτίμηση από δημόσια δεδομένα. "
            "Το παράθυρο δεν είναι εγγύηση· απαιτείται ανθρώπινη επαλήθευση."
        ),
        "created_at": now,
        "updated_at": now,
    }


def _apply_source(project: dict[str, Any], source: dict[str, Any] | None) -> dict[str, Any]:
    if not source:
        return project
    if not _budget(project):
        project["budget_current"] = source.get("amount_eur")
    if not project.get("cpv_all"):
        project["cpv_all"] = list(source.get("cpv_codes") or [])[:10]
    org = str(source.get("organization") or "").strip()
    if org:
        authorities = list(project.get("authorities") or [])
        if org not in authorities:
            authorities.append(org)
        project["authorities"] = authorities[:12]
    project["_funding_source"] = str(
        source.get("subject") or source.get("title") or ""
    )[:300]
    project["_funding_source_url"] = str(source.get("url") or "")
    return project


async def collect_pre_tender_inputs(db: Any, vat: str) -> dict[str, Any] | None:
    vat = normalize_vat(vat)
    if not vat:
        return None
    company = await db["market_companies"].find_one(
        {"vat": vat},
        {"vat": 1, "name": 1, "cpv2": 1, "total_eur": 1,
         "n_contracts": 1},
    )
    if not company:
        return None
    authority_rows = await db["market_graph_edges"].find(
        {"src_key": vat, "relation": "AWARDED_TO"},
        {"dst_label": 1, "total_eur": 1},
    ).sort("total_eur", -1).limit(5).to_list(5)
    company["top_authorities"] = [
        str(r.get("dst_label") or "") for r in authority_rows
        if str(r.get("dst_label") or "").strip()
    ]
    cpv2 = "".join(c for c in str(company.get("cpv2") or "") if c.isdigit())[:2]
    auths = set(company["top_authorities"])
    now = datetime.now(UTC)
    candidates: list[dict[str, Any]] = []

    if cpv2:
        twins = await db["future_twins"].find(
            {"status": "ACTIVE",
             "fields.budget.abstained": False,
             "fields.cpv_families.value": cpv2},
            {"_id": 0, "key": 1, "project_title": 1, "authority": 1,
             "overall_confidence": 1, "updated_at": 1, "fields": 1},
        ).sort("overall_confidence", -1).limit(30).to_list(30)
        project_auths: dict[str, list[str]] = {}
        keys = [str(t.get("key") or "") for t in twins if t.get("key")]
        if keys:
            rows = await db["projects"].find(
                {"key": {"$in": keys}},
                {"key": 1, "authorities": 1},
            ).to_list(len(keys))
            for row in rows:
                project_auths[str(row.get("key"))] = [
                    str(a).strip() for a in (row.get("authorities") or [])
                    if str(a).strip()
                ]
        for twin in twins:
            candidate = _twin_candidate(
                twin, project_auths.get(str(twin.get("key") or ""), []))
            if candidate:
                candidates.append(candidate)

        cutoff_date = (now - timedelta(days=45)).date().isoformat()
        ted_rows = await db["ted_notices"].find(
            {"$or": [
                {"country": {"$in": ["GR", "GRC", "EL"]}},
                {"buyer_country": {"$in": ["GR", "GRC", "EL"]}},
             ],
             "cpv_codes": {"$regex": f"^{cpv2}"},
             "publication_date": {"$gte": cutoff_date}},
            {"_id": 0, "publication_number": 1, "title": 1, "buyer_name": 1,
             "cpv_codes": 1, "amount_eur": 1, "publication_date": 1,
             "html_url": 1, "xml_url": 1},
        ).sort("publication_date", -1).limit(30).to_list(30)
        try:
            from backend.core.crawler.ted_lead_time import compute_ted_lead_time

            lead = await compute_ted_lead_time()
        except Exception:
            lead = {}
        for row in ted_rows:
            candidate = _ted_candidate(row, lead=lead)
            if candidate:
                candidates.append(candidate)

        cutoff_dt = now - timedelta(days=180)
        funding_rows = await db["funding_calls"].find(
            {"cpv_codes": {"$regex": f"^{cpv2}"},
             "amount_eur": {"$gt": 0},
             "issue_date": {"$gte": cutoff_dt}},
            {"_id": 1, "subject": 1, "organization": 1, "cpv_codes": 1,
             "amount_eur": 1, "issue_date": 1, "url": 1},
        ).sort("issue_date", -1).limit(20).to_list(20)
        for row in funding_rows:
            candidate = _funding_candidate(row)
            if candidate:
                candidates.append(candidate)

    if auths:
        cutoff_dt = now - timedelta(days=180)
        signal_rows = await db["pre_tender_signals"].find(
            {"organization": {"$in": list(auths)},
             "issue_date": {"$gte": cutoff_dt}},
            {"_id": 1, "subject": 1, "organization": 1, "issue_date": 1,
             "url": 1, "signal_type": 1},
        ).sort("issue_date", -1).limit(20).to_list(20)
        for row in signal_rows:
            candidate = _signal_candidate(row)
            if candidate:
                candidates.append(candidate)

    return {
        "vat": vat,
        "company": company,
        "candidates": candidates,
        "projects": [],
    }
