"""Deep Competitor Research agent — live web research (local stack).

Sister agent to the existing ``competitor_intelligence`` (which is
authority-scoped and uses internal awards data). This one goes WIDE: it
uses Brave Search + local fetch + the LLM to find competitors, market
positioning, recent contract awards, public reviews and company-level
intelligence relevant to the tender at hand.

Production rules:
- No Jina dependency in the production path; legacy Jina path is legacy and
  disabled. The value is live web research with citations.
- Output is free-form Markdown stored under ``payload.report_md`` together
  with the retrieved citations.
- Cached per (tender_id, user_id) via the standard ``agent_reports``
  collection.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import httpx
from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.db.repositories import agent_report_repo
from backend.models.agent_report import AgentReport, TokenUsage
from backend.models.tender import Tender


_SYSTEM_PROMPT = (
    "Είσαι senior B2G market analyst για ελληνικούς δημόσιους διαγωνισμούς. "
    "Απάντα πάντα στα Ελληνικά και μόνο για τον συγκεκριμένο διαγωνισμό. "
    "Μη γράφεις γενικό άρθρο. Αν δεν βρίσκεις αξιόπιστα στοιχεία, πες το καθαρά. "
    "Παρήγαγε πρακτικό Markdown report με links στις πηγές που χρησιμοποίησε το search."
)

_GREEK_TEXT_RE = re.compile(r"[Α-Ωα-ωΆ-ώ]")
_TOKEN_RE = re.compile(r"[A-Za-zΑ-Ωα-ωΆ-ώ0-9]{4,}")
_PROCUREMENT_TERMS = (
    "διαγωνισ",
    "προμηθει",
    "ανάδοχ",
    "αναδοχ",
    "σύμβασ",
    "συμβασ",
    "ανταγωνισ",
    "φορέ",
    "φορε",
)
_STOPWORDS = {
    "και",
    "των",
    "της",
    "για",
    "στο",
    "στη",
    "στις",
    "τους",
    "προς",
    "από",
    "απο",
    "την",
    "τον",
    "του",
    "με",
    "σε",
}


def _build_query(tender: Tender, *, user_company: str | None) -> str:
    cpv = ", ".join(tender.cpv_codes[:5]) if tender.cpv_codes else "—"
    parts = [
        f"Φορέας: {tender.authority_name}",
        f"Τίτλος διαγωνισμού: {tender.title}",
        f"CPV: {cpv}",
    ]
    if tender.estimated_value_eur is not None:
        parts.append(f"Προϋπολογισμός: {tender.estimated_value_eur:,.2f} €")
    if tender.deadline:
        parts.append(f"Προθεσμία: {tender.deadline.isoformat()}")

    request = (
        "Κάνε στοχευμένη live web έρευνα ανταγωνισμού για τον παρακάτω δημόσιο "
        "διαγωνισμό. Επέστρεψε Markdown έως 900 λέξεις με αυτές τις ενότητες:\n\n"
        "1. **Τι ζητά ο διαγωνισμός** — πρακτική περιγραφή της κατηγορίας.\n"
        "2. **Πιθανοί ανταγωνιστές στην Ελλάδα** — έως 8 εταιρείες/brands με λόγο "
        "σχετικότητας και link πηγής όταν υπάρχει.\n"
        "3. **Πρόσφατες δημόσιες αναθέσεις/ενδείξεις** — μόνο ό,τι τεκμηριώνεται "
        "με δημόσια πηγή.\n"
        "4. **Τεχνικά/πιστοποιήσεις** — CE, ISO ή ειδικές απαιτήσεις που είναι πιθανό "
        "να κρίνουν την προσφορά.\n"
        "5. **Συστάσεις συμμετοχής** — 5 συγκεκριμένες κινήσεις για να κερδίσει ο πελάτης.\n\n"
        "Μην απαντήσεις για τεχνητή νοημοσύνη ή γενικό business strategy. "
        "Αν τα δημόσια στοιχεία είναι λίγα, κράτησε το report σύντομο και δήλωσέ το."
    )
    if user_company:
        request += (
            f"\n\n6. **Σχέση με τον πελάτη μας ({user_company})** — αν η "
            "εταιρεία αυτή έχει δημόσιο proof στο web (awards, press), "
            "παράθεσέ το και πες πώς συγκρίνεται με τους ανταγωνιστές."
        )
    return "\n".join(parts) + "\n\n" + request


def _fail_report(report: AgentReport, message: str) -> None:
    report.payload = {"summary_gr": message, "error": message}
    report.mark_failed(message)


def _significant_tender_tokens(tender: Tender) -> list[str]:
    text = f"{tender.title or ''} {tender.authority_name or ''}".lower()
    tokens = []
    for token in _TOKEN_RE.findall(text):
        token = token.lower()
        if token in _STOPWORDS or len(token) < 4:
            continue
        if token not in tokens:
            tokens.append(token)
    return tokens[:16]


def _looks_like_procurement_report(content: str, tender: Tender) -> bool:
    lowered = content.lower()
    if not _GREEK_TEXT_RE.search(content):
        return False

    has_procurement_context = any(term in lowered for term in _PROCUREMENT_TERMS)
    has_tender_signal = any(token in lowered for token in _significant_tender_tokens(tender))
    has_cpv_signal = any(code and code in lowered for code in tender.cpv_codes[:5])
    return has_procurement_context and (has_tender_signal or has_cpv_signal)


async def deep_research_competitors(
    tender: Tender,
    *,
    user_id: ObjectId | None = None,
    user_company: str | None = None,
    persist: bool = True,
) -> AgentReport:
    """Live web research: Brave Search + τοπικό fetch (SSRF-guarded) +
    σύνθεση LLM. Ο αντικαταστάτης του legacy Jina path (χωρίς εξωτερικό API)."""
    settings = get_settings()

    if tender.id is None:
        raise ValueError("Tender missing _id")

    report = AgentReport(
        tender_id=tender.id,
        user_id=user_id,
        kind="deep_competitor_research",
    )
    report.mark_started()

    if not settings.brave_search_api_key:
        _fail_report(
            report,
            "Η βαθιά έρευνα εξωτερικών πηγών δεν είναι ενεργή αυτή τη στιγμή "
            "(δεν υπάρχει πάροχος web search).",
        )
        if persist:
            await agent_report_repo.upsert_report(report)
        return report

    from backend.core.agent.market_pulse import fetch_headlines
    from backend.core.ai.llm_client import NO_THINKING, get_llm_client
    from backend.core.web.local_fetch import fetch_web_text_async

    started = time.perf_counter()
    query = _build_query(tender, user_company=user_company)
    web_query = f"{tender.title[:120]} {tender.authority_name} διαγωνισμός ανάδοχος σύμβαση"

    try:
        results = await fetch_headlines(web_query, count=5)
        if not results:
            _fail_report(report, "Η αναζήτηση δεν επέστρεψε αποτελέσματα για τον διαγωνισμό.")
            if persist:
                await agent_report_repo.upsert_report(report)
            return report

        # Τοπικό fetch των 3 κορυφαίων πηγών (παράλληλα, SSRF-guarded)
        fetched_texts: list[str] = []
        for item in results[:3]:
            try:
                text = await fetch_web_text_async(item["url"])
                if text:
                    fetched_texts.append(
                        f"ΠΗΓΗ: {item['title']} ({item['url']})\n{text[:6000]}"
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("deep research: fetch failed for {}: {}", item["url"], exc)

        sources_block = "\n\n".join(
            f"[{i+1}] {r['title']} — {r['url']}\n{r['description']}"
            for i, r in enumerate(results)
        )
        fetched_block = "\n\n".join(fetched_texts) if fetched_texts else "(δεν έγινε ανάκτηση σώματος σελίδων)"

        prompt = (
            f"{_SYSTEM_PROMPT}\n\n"
            f"ΣΤΟΙΧΕΙΑ ΔΙΑΓΩΝΙΣΜΟΥ:\n{query}\n\n"
            f"ΑΠΟΤΕΛΕΣΜΑΤΑ ΑΝΑΖΗΤΗΣΗΣ:\n{sources_block}\n\n"
            f"ΚΕΙΜΕΝΑ ΣΕΛΙΔΩΝ:\n{fetched_block}\n\n"
            "Γράψε πρακτικό Markdown report με citations (links) στις πηγές."
        )
        client = get_llm_client()
        resp = await client.chat.completions.create(
            model=settings.llm_model_reasoner,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=2200,
            extra_body=NO_THINKING,
        )
        content = (resp.choices[0].message.content or "").strip()
        usage = resp.usage
    except Exception as exc:  # noqa: BLE001
        logger.exception("deep_competitor_research: research failed for tender {}: {}", tender.source_id, exc)
        _fail_report(report, "Η βαθιά έρευνα αγοράς απέτυχε. Δοκίμασε ξανά σε λίγο.")
        if persist:
            await agent_report_repo.upsert_report(report)
        return report

    duration = time.perf_counter() - started
    if not content:
        _fail_report(report, "Η έρευνα επέστρεψε κενή απάντηση για τον διαγωνισμό.")
        if persist:
            await agent_report_repo.upsert_report(report)
        return report

    if not _looks_like_procurement_report(content, tender):
        _fail_report(report, "Η έρευνα επέστρεψε άσχετη ή μη ελληνική απάντηση. Δοκίμασε ξανά σε λίγο.")
        if persist:
            await agent_report_repo.upsert_report(report)
        return report

    citations: list[Any] = [
        {"title": r["title"], "url": r["url"]} for r in results
    ]
    payload: dict[str, Any] = {
        "summary_gr": content,
        "report_md": content,
        "citations": citations[:50],
        "visited_urls": [r["url"] for r in results],
        "query": query,
    }
    report.payload = payload
    report.usage = TokenUsage(
        input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
        output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
        cost_eur=0.0,
        model=settings.llm_model_reasoner,
    )
    report.duration_seconds = duration
    report.mark_completed()
    if persist:
        await agent_report_repo.upsert_report(report)
    logger.info(
        "deep_competitor_research: completed for tender={} in {:.1f}s ({} sources)",
        tender.source_id, duration, len(citations),
    )
    return report


__all__ = ["deep_research_competitors"]
