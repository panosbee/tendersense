"""FundSense — Evidence Assistant (RAG με αποδείξεις).

Απαντά **μόνο από τα δεδομένα μας** (fs_opportunities / fs_funded_projects)
με παραπομπές `[n]` σε πραγματικές εγγραφές. Όταν η ανάκληση δεν βρει
επαρκή στοιχεία → **ρητή άρνηση** (abstention), ποτέ επινόηση.

Μοντέλο: deepseek-flash με thinking disabled (γρήγορο, φθηνό) — το evidence
layer είναι δικό μας· το LLM μόνο συνθέτει.
"""
from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

from backend.core.ai.llm_client import NO_THINKING, get_llm_client

_MODEL = "deepseek-flash"
_MAX_CONTEXT_ROWS = 8
AI_USAGE = "fs_ai_usage"
ASSISTANT_CACHE = "fs_assistant_cache"
DAILY_CALL_LIMIT = 60          # ανά χρήστη/ημέρα (cost guard)
CACHE_TTL_HOURS = 24


def cache_key(question: str, kind: str, lang: str, web: bool) -> str:
    """Σταθερό κλειδί cache — ίδια ερώτηση, ίδια απάντηση, μηδέν κόστος."""
    raw = f"{kind}|{lang}|{int(bool(web))}|{' '.join((question or '').split()).casefold()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def limit_message(lang: str) -> str:
    return ("Έφτασες το ημερήσιο όριο ερωτήσεων του Βοηθού Αποδείξεων. "
            "Δοκίμασε ξανά αύριο — το όριο προστατεύει το κόστος για όλους."
            if lang != "en" else
            "You reached the daily question limit of the Evidence Assistant. "
            "Try again tomorrow — the limit protects cost for everyone.")


async def check_and_count(db: Any, user_id: Any,
                          *, limit: int = DAILY_CALL_LIMIT) -> tuple[bool, int]:
    """Ατομικός μετρητής ανά ημέρα. Επιστρέφει (allowed, calls)."""
    now = datetime.now(timezone.utc)
    day = now.strftime("%Y-%m-%d")
    doc = await db[AI_USAGE].find_one_and_update(
        {"user_id": user_id, "day": day},
        {"$inc": {"calls": 1}, "$setOnInsert": {"created_at": now}},
        upsert=True, return_document=True)
    calls = int((doc or {}).get("calls") or 1)
    return calls <= limit, calls


async def get_cached(db: Any, key: str) -> dict[str, Any] | None:
    now = datetime.now(timezone.utc)
    doc = await db[ASSISTANT_CACHE].find_one(
        {"key": key, "expires_at": {"$gt": now}})
    if not doc:
        return None
    payload = doc.get("answer") or {}
    payload = dict(payload)
    payload["cached"] = True
    return payload


async def put_cached(db: Any, key: str, answer: dict[str, Any]) -> None:
    now = datetime.now(timezone.utc)
    await db[ASSISTANT_CACHE].update_one(
        {"key": key},
        {"$set": {"answer": answer, "updated_at": now,
                  "expires_at": now + timedelta(hours=CACHE_TTL_HOURS)},
         "$setOnInsert": {"created_at": now}},
        upsert=True)

_SYSTEM_EL = (
    "Είσαι ο Βοηθός Αποδείξεων του FundSense. Απαντάς ΑΠΟΚΛΕΙΣΤΙΚΑ με βάση "
    "τις εγγραφές που σου δίνονται. Κάθε ουσιαστικός ισχυρισμός παίρνει "
    "παραπομπή [n] στην αντίστοιχη εγγραφή. Αν σου δοθούν αποτελέσματα web "
    "[W#], χρησιμοποίησέ τα ΜΟΝΟ συμπληρωματικά και σήμανέ τα ρητά ως web "
    "(εκτός corpus). Αν οι εγγραφές δεν αρκούν, πες ρητά: «Δεν υπάρχει "
    "επαρκής απόδειξη στα δεδομένα για αυτό» και εξήγησε τι λείπει — μην "
    "επινοήσεις τίποτα. Ποτέ μην υποσχεθείς χρηματοδότηση ή έγκριση. Ύφος: "
    "σύντομο, σοβαρό, επαγγελματικό."
)
_SYSTEM_EN = (
    "You are the FundSense Evidence Assistant. Answer EXCLUSIVELY from the "
    "records provided. Every substantive claim gets a citation [n] to the "
    "corresponding record. If web results [W#] are provided, use them ONLY as "
    "a supplement and clearly mark them as web (outside the corpus). If the "
    "records are insufficient, state clearly: “There is not enough evidence "
    "in the data for this” and explain what is missing — never invent. Never "
    "promise funding or approval. Tone: brief, serious, professional."
)


class AssistantAsk(BaseModel):
    question: str = Field(min_length=4, max_length=500)
    lang: str = Field(default="el", pattern="^(el|en)$")
    kind: str = Field(default="opportunities",
                      pattern="^(opportunities|funded|both)$")
    web: bool = False


def _budget(row: dict[str, Any]) -> str | None:
    value = row.get("budget_eur") or row.get("ec_contribution_eur")
    if value is None:
        return None
    try:
        return f"{float(value):,.0f}€"
    except (TypeError, ValueError):
        return None


def build_context(rows: list[dict[str, Any]]) -> str:
    """Αριθμημένες εγγραφές [1..n] — η βάση των citations."""
    lines: list[str] = []
    for i, row in enumerate(rows[: _MAX_CONTEXT_ROWS], start=1):
        parts = [f"[{i}] {row.get('title') or '—'}"]
        if row.get("program"):
            parts.append(f"πρόγραμμα: {row['program']}")
        if row.get("source"):
            parts.append(f"πηγή: {row['source']}")
        if row.get("status"):
            parts.append(f"κατάσταση: {row['status']}")
        if row.get("deadline"):
            parts.append(f"προθεσμία: {row['deadline']}")
        budget = _budget(row)
        if budget:
            parts.append(f"ποσό: {budget}")
        if row.get("acronym"):
            parts.append(f"ακρωνύμιο: {row['acronym']}")
        if row.get("keywords"):
            parts.append("λέξεις: " + ", ".join(
                str(k) for k in row["keywords"][:6]))
        if row.get("url"):
            parts.append(f"url: {row['url']}")
        lines.append(" · ".join(parts))
    return "\n".join(lines)


def build_prompt(question: str, rows: list[dict[str, Any]], lang: str,
                 web_rows: list[dict[str, Any]] | None = None) -> str:
    header = ("ΕΡΩΤΗΣΗ" if lang != "en" else "QUESTION")
    evidence = ("ΕΓΓΡΑΦΕΙΣ" if lang != "en" else "RECORDS")
    parts = [f"{evidence}:\n{build_context(rows)}"]
    if web_rows:
        web_label = ("ΑΠΟΤΕΛΕΣΜΑΤΑ WEB (εκτός corpus — σήμανέ τα ως [W#])"
                     if lang != "en" else
                     "WEB RESULTS (outside the corpus — mark them [W#])")
        lines = []
        for i, row in enumerate(web_rows[:5], start=1):
            lines.append(f"[W{i}] {row.get('title')} — {row.get('url')}"
                         + (f" — {row.get('snippet')}"
                            if row.get("snippet") else ""))
        parts.append(f"{web_label}:\n" + "\n".join(lines))
    parts.append(f"{header}: {question.strip()}")
    return "\n\n".join(parts)


def abstain(lang: str) -> dict[str, Any]:
    answer = (
        "Δεν υπάρχει επαρκής απόδειξη στα δεδομένα για αυτό. Δοκίμασε πιο "
        "συγκεκριμένους όρους ή διαφορετικό θέμα — δεν δίνω απαντήσεις χωρίς "
        "απόδειξη."
        if lang != "en" else
        "There is not enough evidence in the data for this. Try more specific "
        "terms or a different topic — I do not answer without evidence."
    )
    return {"answer": answer, "citations": [], "abstained": True,
            "method": "rag_evidence", "model": _MODEL}


def citations_of(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, row in enumerate(rows[: _MAX_CONTEXT_ROWS], start=1):
        out.append({
            "n": i,
            "title": row.get("title"),
            "source": row.get("source"),
            "status": row.get("status"),
            "deadline": row.get("deadline"),
            "url": row.get("url"),
            "source_id": row.get("source_id"),
            "score": row.get("score"),
        })
    return out


async def _retrieve(db: Any, *, question: str, kind: str,
                    limit: int) -> list[dict[str, Any]]:
    from backend.core.fundsense.semantic import (
        KIND_FUNDED, KIND_OPPORTUNITY, semantic_search)

    if kind == "opportunities":
        return await semantic_search(db, kind=KIND_OPPORTUNITY, query=question,
                                     limit=limit)
    if kind == "funded":
        return await semantic_search(db, kind=KIND_FUNDED, query=question,
                                     limit=limit)
    opps = await semantic_search(db, kind=KIND_OPPORTUNITY, query=question,
                                 limit=limit)
    funded = await semantic_search(db, kind=KIND_FUNDED, query=question,
                                   limit=limit)
    merged = sorted(opps + funded,
                    key=lambda r: float(r.get("score") or 0), reverse=True)
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in merged:
        sid = str(row.get("source_id"))
        if sid in seen:
            continue
        seen.add(sid)
        out.append(row)
    return out[:limit]


async def _web_evidence(
    question: str,
) -> tuple[list[dict[str, Any]], str | None]:
    """Web search με open-source providers (DDGS → SearXNG → Jina).

    Ποτέ δεν σπάει τη ροή· αν όλοι αποτύχουν, το note εξηγεί ρητά γιατί.
    """
    from backend.core.fundsense.websearch import search_web as web_search

    try:
        return await web_search(question, top_n=5)
    except Exception as exc:  # noqa: BLE001
        return [], f"web_unavailable: {type(exc).__name__}"


async def answer_question(
    db: Any, *, question: str, lang: str = "el",
    kind: str = "opportunities", limit: int = _MAX_CONTEXT_ROWS,
    web: bool = False, user_id: Any = None,
) -> dict[str, Any]:
    """RAG απάντηση με citations ή ρητή άρνηση (+ web, cache, cost guard)."""
    key = cache_key(question, kind, lang, web) if user_id is not None else None
    if key:
        cached = await get_cached(db, key)
        if cached:
            return cached
    if user_id is not None:
        allowed, calls = await check_and_count(db, user_id)
        if not allowed:
            return {"answer": limit_message(lang), "citations": [],
                    "abstained": True, "method": "limit",
                    "limit_reached": True, "calls_today": calls,
                    "model": _MODEL}

    rows = await _retrieve(db, question=question, kind=kind, limit=limit)
    web_rows: list[dict[str, Any]] = []
    web_note: str | None = None
    if web:
        web_rows, web_note = await _web_evidence(question)
    if not rows and not web_rows:
        result = abstain(lang)
        if web_note:
            result["web_note"] = web_note
        return result

    context = build_prompt(question, rows, lang, web_rows=web_rows)
    client = get_llm_client()
    answer: str | None = None
    for attempt in range(2):
        try:
            resp = await client.chat.completions.create(
                model=_MODEL,
                messages=[
                    {"role": "system",
                     "content": _SYSTEM_EL if lang != "en" else _SYSTEM_EN},
                    {"role": "user", "content": context},
                ],
                temperature=0.2,
                max_tokens=700,
                extra_body=NO_THINKING,
            )
            raw = (resp.choices[0].message.content or "").strip()
            if raw:
                answer = raw
                break
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "assistant: LLM attempt {} failed: {}", attempt + 1, exc)
            await asyncio.sleep(1.5 * (attempt + 1))
    if answer is None:
        raise RuntimeError("Ο βοηθός δεν απάντησε — δοκιμάστε ξανά.")

    citations = citations_of(rows)
    for i, row in enumerate(web_rows[:5], start=1):
        citations.append({
            "n": f"W{i}", "type": "web", "title": row.get("title"),
            "url": row.get("url"), "snippet": row.get("snippet"),
        })
    result = {
        "answer": answer,
        "citations": citations,
        "abstained": False,
        "method": "rag_evidence+web" if web_rows else "rag_evidence",
        "model": _MODEL,
        "web_note": web_note,
    }
    if key:
        try:
            await put_cached(db, key, result)
        except Exception:  # noqa: BLE001 — το cache δεν σπάει τη ροή
            pass
    return result
