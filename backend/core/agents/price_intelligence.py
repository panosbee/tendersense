"""Price Intelligence agent.

Παίρνει ένα tender (ιδανικά μετά από Tender Analyzer για να έχουμε τα items)
και χτίζει price benchmark / σύσταση τιμής:

1. Για κάθε item της διακήρυξης:
   - Κάνει query στη Διαύγεια (free-text + προαιρετικά CPV)
   - Καταγράφει ιστορικές αναθέσεις (ποσά + ανάδοχοι)
2. Συλλέγει επίσης ολόκληρο το ιστορικό αναθέσεων του ίδιου φορέα.
3. Στέλνει στο DeepSeek V4-Pro όλα τα συγκεντρωμένα data + του ζητάει JSON
   ``PriceIntelligencePayload`` με συστάσεις τιμής, top competitors κλπ.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import THINKING_ENABLED, estimate_cost_eur, get_llm_client
from backend.core.diavgeia.client import (
    search_awards,
)
from backend.db.repositories import agent_report_repo, award_repo
from backend.models.agent_report import (
    AgentReport,
    PriceIntelligencePayload,
    TokenUsage,
)
from backend.models.tender import Tender

# ── Tunables ───────────────────────────────────────────────────────────────
MAX_ITEMS_TO_QUERY = 12        # γρήγορος budget έλεγχος για ογκώδεις διακηρύξεις
PER_ITEM_RESULTS = 15          # ιστορικά awards ανά item
AUTHORITY_HISTORY_LIMIT = 25   # ιστορικό φορέα συνολικά
CPV_HISTORY_RESULTS = 15       # ιστορικά awards ανά 6ψήφια κατηγορία CPV
MAX_CPV_QUERIES = 4            # cap σε CPV queries (κόστος/χρόνος)
MAX_AWARDS_TO_LLM = 60         # cap στα prompts για να μη φουσκώνει
MAX_QUERY_PARALLELISM = 4      # μη χτυπάμε API πολύ γρήγορα

_SYSTEM_PROMPT = """Είσαι senior σύμβουλος pricing για ελληνικές δημόσιες
συμβάσεις, με 15+ έτη εμπειρία σε προμήθειες νοσοκομείων και δημοσίου.
Σου δίνονται:
1) Τα στοιχεία ενός τρέχοντος διαγωνισμού (φορέας, items, προϋπολογισμός).
2) Ιστορικά awards από Διαύγεια (πραγματικές κατακυρώσεις/αναθέσεις του ίδιου
   ή παρόμοιου φορέα για παρόμοια items).
3) Πρόσφατο ιστορικό του ίδιου φορέα (ποιους αναδόχους προτιμάει).

Έργο σου: παράγεις JSON με:
- recommended_unit_price_eur ανά item της τρέχουσας διακήρυξης
- recommended_total_eur (άθροισμα × ποσότητες)
- suggested_discount_pct: πόσο % κάτω από τον προϋπολογισμό προτείνεις
- top_competitors / frequent_winners: ονόματα από τα awards
- authority_history_note: μοτίβα του φορέα

ΑΥΣΤΗΡΟΙ ΚΑΝΟΝΕΣ:
1. Απαντάς ΜΟΝΟ έγκυρο JSON, χωρίς εξηγήσεις πριν/μετά.
2. Όλο το ελεύθερο κείμενο στα Ελληνικά.
3. Μην εφευρίσκεις τιμές. Αν δεν υπάρχουν αρκετά ιστορικά (≥3 με ποσό),
   βάλε ``confidence="low"`` και άφησε τα recommendations null.
4. Όταν τα ιστορικά είναι ομοιόμορφα → confidence="high".
5. Όταν τα awards αφορούν εντελώς διαφορετικά items, ΜΗΝ τα χρησιμοποιήσεις
   ως μπενchmark — βάλε confidence="low" και εξήγησε στο rationale.
6. Suggested_discount_pct: ρεαλιστικό 0-15% (σπάνια >15% σε νοσοκομεία).

ΣΧΗΜΑ ΕΞΟΔΟΥ (JSON object):
{
  "summary_gr": "string",
  "estimated_budget_eur": number|null,
  "suggested_total_bid_eur": number|null,
  "suggested_discount_pct": number|null,
  "item_recommendations": [{
    "tender_item_description":"string","quantity":number|null,"unit":"string|null",
    "historical_min_eur":number|null,"historical_max_eur":number|null,
    "historical_median_eur":number|null,"historical_count":int,
    "recommended_unit_price_eur":number|null,"recommended_total_eur":number|null,
    "confidence":"high|medium|low","rationale":"string",
    "top_competitors":["string"]
  }],
  "frequent_winners": ["string"],
  "authority_history_note": "string|null"
}
"""


# ── Διαύγεια query helpers ─────────────────────────────────────────────────
async def _cached_search(
    query: str, organization_id: str | None = None, size: int = 15
) -> list[dict[str, Any]]:
    """search_awards με Mongo cache + persistent awards collection."""
    cached = await award_repo.get_cached_search(
        query, organization_id, page=0, size=size, award_only=True
    )
    if cached:
        return cached.get("decisions", [])
    try:
        result = await search_awards(
            query, organization_id=organization_id, size=size, page=0, award_only=True
        )
    except Exception as e:
        logger.warning("Διαύγεια search failed for {!r}: {}", query, e)
        return []
    await award_repo.set_cached_search(
        query, organization_id, 0, size, True, result
    )
    decisions = result.get("decisions", [])
    if decisions:
        await award_repo.upsert_decisions(decisions)
    return decisions


_WORD_RE = re.compile(r"[Α-Ωα-ωA-Za-z]{3,}")


def _query_for_item(item: dict[str, Any]) -> str:
    """Φτιάχνει σύντομο, στοχευμένο query από το item description.

    Μόνο καθαρές ελληνικές/λατινικές λέξεις — η ΚΗΜΔΗΣ βάζει συχνά σκουπίδια
    («ΓΑΝΤΙΑ (218969) Περιγραφή όρους CPVS: [33141420-0]-...») που ρίχνουν
    400 στο Διαύγεια API.
    """
    desc = (item.get("description") or "").strip()
    words = _WORD_RE.findall(desc)[:6]
    base = " ".join(words) or desc[:60]
    return base[:80].strip()


def _dedupe_awards(awards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for a in awards:
        ada = a.get("ada")
        if not ada or ada in seen:
            continue
        seen.add(ada)
        out.append(a)
    return out


def _award_to_compact(a: dict[str, Any]) -> dict[str, Any]:
    """Συμπυκνωμένη μορφή για prompt — μόνο τα απαραίτητα."""
    issue = a.get("issue_date")
    issue_str = issue.isoformat() if hasattr(issue, "isoformat") else (issue or None)
    return {
        "ada": a.get("ada"),
        "subject": (a.get("subject") or "")[:240],
        "organization": a.get("organization_label"),
        "issue_date": issue_str,
        "amount_eur": a.get("amount_eur"),
        "contractor": a.get("contractor_name"),
        "decision_type": a.get("decision_type"),
        "cpv": a.get("cpv"),
    }


# ── Data gathering ─────────────────────────────────────────────────────────
async def _gather_historical_data(
    tender: Tender,
    items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], list[str]]:
    """Παράλληλα queries για κάθε item + ιστορικό φορέα.

    Returns:
        (authority_history, per_item_awards, executed_queries)
    """
    queries_executed: list[str] = []
    org_id = (tender.extra_metadata or {}).get("organization_id") or None
    # iSupplies authority docs δεν έχουν Διαύγεια org_id — αναζητούμε με όνομα
    org_filter = org_id if isinstance(org_id, str) else None

    # 1) Ιστορικό φορέα συνολικά (μόνο αν έχουμε org_id ή authority name)
    authority_query = (tender.authority_name or "").split("|")[0].strip()
    authority_query = re.sub(r"\s+", " ", authority_query)[:80]
    auth_history: list[dict[str, Any]] = []
    if authority_query:
        auth_history = await _cached_search(
            authority_query, organization_id=org_filter, size=AUTHORITY_HISTORY_LIMIT
        )
        queries_executed.append(f"authority:{authority_query}")

    # 2) Per-item queries σε batches
    sem = asyncio.Semaphore(MAX_QUERY_PARALLELISM)
    per_item: dict[str, list[dict[str, Any]]] = {}

    async def _one(item: dict[str, Any]) -> None:
        q = _query_for_item(item)
        if not q:
            return
        async with sem:
            results = await _cached_search(q, organization_id=org_filter, size=PER_ITEM_RESULTS)
        per_item[item["description"]] = results
        queries_executed.append(f"item:{q}")

    await asyncio.gather(*(_one(it) for it in items[:MAX_ITEMS_TO_QUERY]))

    # 3) CPV-category history: για κάθε 6ψήφιο CPV του tender, ένα query
    #    με τον αριθμό — πιάνει κατακυρώσεις που δεν αναφέρουν το keyword
    #    αλλά ανήκουν στην ίδια κατηγορία προϊόντων.
    cpv_prefixes: set[str] = set()
    for code in tender.cpv_codes or []:
        digits = "".join(ch for ch in code if ch.isdigit())
        if len(digits) >= 6:
            cpv_prefixes.add(digits[:6])
    for item in items[:MAX_ITEMS_TO_QUERY]:
        for code in item.get("cpv_codes") or []:
            digits = "".join(ch for ch in str(code) if ch.isdigit())
            if len(digits) >= 6:
                cpv_prefixes.add(digits[:6])
    cpv_awards: dict[str, list[dict[str, Any]]] = {}
    if cpv_prefixes:
        sem_cpv = asyncio.Semaphore(MAX_QUERY_PARALLELISM)

        async def _one_cpv(prefix: str) -> None:
            async with sem_cpv:
                results = await _cached_search(prefix, size=CPV_HISTORY_RESULTS)
            cpv_awards[prefix] = results
            queries_executed.append(f"cpv:{prefix}")

        await asyncio.gather(*(_one_cpv(p) for p in sorted(cpv_prefixes)[:MAX_CPV_QUERIES]))

    return auth_history, per_item, cpv_awards, queries_executed


# ── Prompt building ────────────────────────────────────────────────────────
def _build_user_prompt(
    tender: Tender,
    items: list[dict[str, Any]],
    auth_history: list[dict[str, Any]],
    per_item: dict[str, list[dict[str, Any]]],
    cpv_awards: dict[str, list[dict[str, Any]]] | None = None,
    kimdis_prices: list[dict[str, Any]] | None = None,
    rag_context: str = "",
) -> str:
    sections: list[str] = []
    sections.append("=== ΤΡΕΧΩΝ ΔΙΑΓΩΝΙΣΜΟΣ ===")
    sections.append(f"Φορέας: {tender.authority_name}")
    sections.append(f"Τίτλος: {tender.title}")
    if tender.estimated_value_eur:
        sections.append(f"Προϋπολογισμός: {tender.estimated_value_eur:,.2f} €")
    if tender.cpv_codes:
        sections.append(f"CPV: {', '.join(tender.cpv_codes)}")

    sections.append("")
    sections.append("=== ITEMS ΠΡΟΣ ΤΙΜΟΛΟΓΗΣΗ ===")
    for i, it in enumerate(items, 1):
        line = f"{i}. {it.get('description')}"
        if it.get("quantity"):
            line += f" — Ποσότητα: {it['quantity']} {it.get('unit') or ''}"
        if it.get("cpv"):
            line += f" — CPV: {it['cpv']}"
        sections.append(line)

    if rag_context:
        sections.append("")
        sections.append("=== ΑΠΟΣΠΑΣΜΑΤΑ ΤΕΥΧΟΥΣ (RAG — τιμές/ποσότητες/πληρωμές, με σελίδες) ===")
        sections.append(rag_context)

    sections.append("")
    sections.append("=== ΙΣΤΟΡΙΚΟ ΑΝΑΘΕΣΕΩΝ ΤΟΥ ΦΟΡΕΑ (Διαύγεια) ===")
    if auth_history:
        compact = [_award_to_compact(a) for a in auth_history[:20]]
        sections.append(json.dumps(compact, ensure_ascii=False, indent=1, default=str))
    else:
        sections.append("(δεν βρέθηκαν αναθέσεις του φορέα στη Διαύγεια)")

    sections.append("")
    sections.append("=== ΙΣΤΟΡΙΚΑ AWARDS ΑΝΑ ITEM (Διαύγεια) ===")
    if per_item:
        for desc, awards in per_item.items():
            sections.append(f"--- ITEM: {desc} ---")
            if not awards:
                sections.append("(κανένα ιστορικό match)")
                continue
            compact = [_award_to_compact(a) for a in awards[:10]]
            sections.append(json.dumps(compact, ensure_ascii=False, indent=1, default=str))
    else:
        sections.append("(δεν εκτελέστηκαν item queries)")

    if cpv_awards:
        sections.append("")
        sections.append("=== ΙΣΤΟΡΙΚΑ AWARDS ΑΝΑ ΚΑΤΗΓΟΡΙΑ CPV (Διαύγεια) ===")
        for prefix, awards in cpv_awards.items():
            sections.append(f"--- CPV {prefix} ---")
            if not awards:
                sections.append("(κανένα ιστορικό match)")
                continue
            compact = [_award_to_compact(a) for a in awards[:10]]
            sections.append(json.dumps(compact, ensure_ascii=False, indent=1, default=str))

    if kimdis_prices:
        sections.append("")
        sections.append("=== ΙΣΤΟΡΙΚΕΣ ΤΙΜΕΣ ΑΝΑ ΜΟΝΑΔΑ (ΚΗΜΔΗΣ συμβάσεις) ===")
        sections.append(
            "Πραγματικές μοναδιαίες τιμές που πλήρωσαν δημόσιοι φορείς σε "
            "παρόμοια είδη. Αυτά είναι τα πιο αξιόπιστα benchmarks — χρησιμοποίησέ "
            "τα για τα item_recommendations."
        )
        sections.append(json.dumps(kimdis_prices, ensure_ascii=False, indent=1, default=str))

    sections.append("")
    sections.append(
        "Παρήγαγε JSON ανάλυση τιμής σύμφωνα με το schema του system prompt. "
        "Επίστρεψε ΜΟΝΟ JSON object."
    )
    return "\n".join(sections)


# ── Public entrypoint ──────────────────────────────────────────────────────
class NoTenderItemsError(ValueError):
    pass


async def _load_items_from_analyzer(
    tender_id: ObjectId,
    *,
    user_id: ObjectId | None = None,
) -> list[dict[str, Any]]:
    """Δοκιμάζει να φέρει τα items από προηγούμενη Tender Analyzer ανάλυση."""
    candidates: list[dict[str, Any]] = []
    if user_id is not None:
        user_report = await agent_report_repo.get_report(tender_id, "tender_analyzer", user_id)
        if user_report:
            candidates.append(user_report)
    shared_report = await agent_report_repo.get_report(tender_id, "tender_analyzer", None)
    if shared_report:
        candidates.append(shared_report)
    for cached in candidates:
        if cached.get("status") != "completed":
            continue
        payload = cached.get("payload") or {}
        items = payload.get("extracted_items") or []
        if items:
            return items
    return []


def _items_from_tender(tender: Tender) -> list[dict[str, Any]]:
    """Items από το Tender object ή, για thin sources, από το procurement scope."""
    out: list[dict[str, Any]] = []
    for it in tender.items or []:
        out.append({
            "description": it.description,
            "quantity": it.quantity,
            "unit": it.unit,
            "cpv": (it.cpv_codes or tender.cpv_codes or [None])[0],
        })
    if out:
        return out

    description = (tender.title or tender.description or "").strip()
    if description:
        out.append({
            "description": description,
            "quantity": None,
            "unit": None,
            "cpv": (tender.cpv_codes or [None])[0],
        })
    return out


def _fingerprint(tender: Tender, items: list[dict[str, Any]]) -> str:
    h = hashlib.sha256()
    h.update(tender.source_id.encode())
    for it in items:
        h.update((it.get("description") or "").encode())
        h.update(b",")
    return h.hexdigest()[:24]


# ── ΚΗΜΔΗΣ unit-price cross-feed (BI → pricing agent) ──────────────────────
_KIMDIS_MAX_ITEMS = 8
_KIMDIS_MAX_PER_ITEM = 5
_KIMDIS_MAX_TOTAL = 24


async def _load_kimdis_unit_prices(
    tender: Tender,
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Ιστορικές μοναδιαίες τιμές από συμβάσεις ΚΗΜΔΗΣ για τα items.

    Το πραγματικό benchmark "τι πληρώθηκε ανά μονάδα" — συμπληρώνει τις
    κατακυρώσεις Διαύγειας που βλέπει ήδη ο agent.
    """
    import re

    from backend.db.mongo import get_db
    from backend.db.repositories import kimdis_repo

    db = get_db()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    for item in items[:_KIMDIS_MAX_ITEMS]:
        desc = (item.get("description") or "").strip()
        if not desc or len(out) >= _KIMDIS_MAX_TOTAL:
            break
        term = re.escape(desc[:60])
        cpv_match: list[str] = []
        for code in item.get("cpv_codes") or item.get("cpv") or []:
            digits = "".join(ch for ch in str(code) if ch.isdigit())
            if len(digits) >= 6:
                cpv_match.append(digits[:6])
        for code in tender.cpv_codes or []:
            digits = "".join(ch for ch in str(code) if ch.isdigit())
            if len(digits) >= 6:
                cpv_match.append(digits[:6])
        cpv_match = cpv_match[:2]

        q: dict[str, Any] = {
            "cancelled": False,
            "objects.unit_price_eur": {"$ne": None},
            "$or": [
                {"objects.short_description": {"$regex": term, "$options": "i"}},
                {"objects.cpvs": {"$regex": f"^({ '|'.join(re.escape(c) for c in cpv_match) })"}},
            ],
        }
        cursor = (
            db[kimdis_repo.CONTRACTS]
            .find(q, {
                "adam": 1, "organization_name": 1, "contract_signed_date": 1,
                "objects": 1,
            })
            .sort("contract_signed_date", -1)
            .limit(20)
        )
        got = 0
        async for doc in cursor:
            for obj in doc.get("objects") or []:
                if obj.get("unit_price_eur") is None:
                    continue
                key = f"{doc.get('adam')}:{(obj.get('short_description') or '')[:50]}"
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    "adam": doc.get("adam"),
                    "authority": doc.get("organization_name"),
                    "signed_date": (
                        doc.get("contract_signed_date").isoformat()
                        if doc.get("contract_signed_date") else None
                    ),
                    "description": (obj.get("short_description") or "").strip()[:160],
                    "quantity": obj.get("quantity"),
                    "unit": obj.get("unit"),
                    "unit_price_eur": obj.get("unit_price_eur"),
                    "total_cost_eur": obj.get("cost_without_vat"),
                })
                got += 1
                if got >= _KIMDIS_MAX_PER_ITEM or len(out) >= _KIMDIS_MAX_TOTAL:
                    break
            if got >= _KIMDIS_MAX_PER_ITEM or len(out) >= _KIMDIS_MAX_TOTAL:
                break
    return out


async def analyze_pricing(
    tender: Tender,
    *,
    user_id: ObjectId | None = None,
    persist: bool = True,
) -> AgentReport:
    """Run Price Intelligence agent end-to-end."""
    settings = get_settings()
    if tender.id is None:
        raise ValueError("Tender must be persisted (have an _id) before pricing analysis.")

    report = AgentReport(
        tender_id=tender.id,
        user_id=user_id,
        kind="price_intelligence",
        status="pending",
    )
    report.mark_started()

    try:
        # 1) Items: από Analyzer αν υπάρχει, αλλιώς από το Tender
        items = await _load_items_from_analyzer(tender.id, user_id=user_id)
        if not items:
            items = _items_from_tender(tender)
        if not items:
            raise NoTenderItemsError(
                "No items available. Run Tender Analyzer first or ensure tender has items."
            )

        report.inputs_fingerprint = _fingerprint(tender, items)

        # 2) Συλλογή ιστορικών (παράλληλα)
        t0 = time.perf_counter()
        auth_history, per_item, cpv_awards, queries = await _gather_historical_data(tender, items)
        # BI cross-feed: μοναδιαίες τιμές από συμβάσεις ΚΗΜΔΗΣ
        kimdis_prices = await _load_kimdis_unit_prices(tender, items)
        gather_t = time.perf_counter() - t0
        total_awards = (
            len(auth_history)
            + sum(len(v) for v in per_item.values())
            + sum(len(v) for v in cpv_awards.values())
        )
        logger.info(
            "Price intel [{}] gathered {} awards + {} kimdis unit prices across {} queries in {:.1f}s",
            tender.source_id, total_awards, len(kimdis_prices), len(queries), gather_t,
        )

        # Cap τα δεδομένα που πάνε στο LLM
        all_awards = _dedupe_awards(
            auth_history
            + [a for arr in per_item.values() for a in arr]
            + [a for arr in cpv_awards.values() for a in arr]
        )
        if len(all_awards) > MAX_AWARDS_TO_LLM:
            # κρατάμε τα πιο πρόσφατα
            all_awards.sort(key=lambda a: a.get("issue_date") or "", reverse=True)
            all_awards = all_awards[:MAX_AWARDS_TO_LLM]
            # ξανα-χτίζω auth_history, per_item & cpv_awards περιορισμένα
            ada_set = {x["ada"] for x in all_awards}
            auth_history = [a for a in auth_history if a.get("ada") in ada_set]
            for k in list(per_item.keys()):
                per_item[k] = [a for a in per_item[k] if a.get("ada") in ada_set]
            for k in list(cpv_awards.keys()):
                cpv_awards[k] = [a for a in cpv_awards[k] if a.get("ada") in ada_set]

        # 3) LLM call
        client = get_llm_client()
        rag_context = ""
        if tender.id is not None:
            try:
                from backend.core.documents.tender_fulltext import (
                    PRICE_RAG_QUERIES,
                    rag_sections,
                )

                rag_context = rag_sections(
                    str(tender.id), PRICE_RAG_QUERIES, per_query=2, max_total_chars=1600
                )
            except Exception:  # noqa: BLE001
                rag_context = ""
        user_prompt = _build_user_prompt(
            tender, items, auth_history, per_item, cpv_awards, kimdis_prices, rag_context
        )

        t1 = time.perf_counter()
        resp = await client.chat.completions.create(
            model=settings.llm_model_reasoner,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            max_tokens=int(settings.llm_max_tokens),
            response_format={"type": "json_object"},
            extra_body=THINKING_ENABLED,
        )
        llm_t = time.perf_counter() - t1
        raw = resp.choices[0].message.content or "{}"

        from backend.core.ai.json_utils import loads_lenient

        try:
            parsed = loads_lenient(raw)
        except ValueError as e:
            raise ValueError(f"LLM returned invalid JSON: {e}: {raw[:500]}") from e

        # Συμπλήρωσε metadata πριν το validate
        parsed.setdefault("estimated_budget_eur", tender.estimated_value_eur)
        parsed["queries_executed"] = queries
        # Compact historical_awards για debugging/UI
        parsed["historical_awards"] = [
            {
                "ada": a.get("ada") or "",
                "subject": (a.get("subject") or "")[:240],
                "organization_label": a.get("organization_label"),
                "decision_type": a.get("decision_type"),
                "issue_date": a.get("issue_date"),
                "amount_eur": a.get("amount_eur"),
                "contractor_name": a.get("contractor_name"),
                "cpv": a.get("cpv") if isinstance(a.get("cpv"), list) else None,
                "url": a.get("url"),
                "relevance_score": 0.0,
            }
            for a in all_awards
        ]

        analysis = PriceIntelligencePayload.model_validate(parsed)
        report.payload = analysis.model_dump(mode="json")

        usage = resp.usage
        in_tok = getattr(usage, "prompt_tokens", 0) if usage else 0
        out_tok = getattr(usage, "completion_tokens", 0) if usage else 0
        report.usage = TokenUsage(
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_eur=estimate_cost_eur(settings.llm_model_reasoner, in_tok, out_tok),
            model=settings.llm_model_reasoner,
        )
        report.mark_completed()
        logger.info(
            "Price intel [{}] OK: {} items, {} awards used, "
            "tokens={}/{}, cost=€{:.5f}, gather={:.1f}s llm={:.1f}s",
            tender.source_id, len(items), len(all_awards),
            in_tok, out_tok, report.usage.cost_eur, gather_t, llm_t,
        )
    except NoTenderItemsError as e:
        report.mark_failed(str(e))
        logger.warning("Price intel skipped for {}: {}", tender.source_id, e)
    except Exception as e:
        report.mark_failed(str(e))
        logger.exception("Price intel failed for {}: {}", tender.source_id, e)

    if persist:
        await agent_report_repo.ensure_indexes()
        await agent_report_repo.upsert_report(report)

    return report
