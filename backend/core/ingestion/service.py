"""Ingestion orchestrator — ties together extractors → normalizer → enrichers."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Iterable

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.embeddings.catalog_indexer import index_products
from backend.core.embeddings.ingestion_chunk_indexer import index_ingestion_chunks
from backend.core.crawler.catalog_scan import trigger_catalog_source_scan
from backend.core.ai.domain_detector import detect_catalog_domain
from backend.core.ingestion.canonicalizer import CANONICAL_MAX_CHARS, canonicalize_catalog
from backend.core.ingestion.chat_extractor import ChatTurn, build_chat_corpus
from backend.core.ingestion.cpv_suggester import sanitize_cpv_codes, suggest_cpv
from backend.core.ingestion.normalizer import build_catalog_text_chunks, normalize_text_to_products
from backend.core.ingestion.pdf_extractor import extract_pdf_file
from backend.core.ingestion.synonym_generator import generate_synonyms
from backend.core.ingestion.web_scraper import crawl_website
from backend.db.mongo import get_db
from backend.db.repositories import match_repo
from backend.models.catalog import (
    AIGenerationMetadata,
    CatalogProduct,
    IngestionSource,
    Pricing,
    ProductDraft,
)
from backend.models.ingestion import (
    CrawlLogEntry,
    IngestionSession,
    LLMCall,
    UploadedFile,
)
from backend.utils.hashing import save_bytes_sharded


# ─────────────────────── DB helpers ───────────────────────

async def _save_session(session: IngestionSession) -> None:
    db = get_db()
    session.updated_at = datetime.now(timezone.utc)
    data = session.to_mongo()
    if session.id:
        await db.ingestion_sessions.replace_one({"_id": session.id}, data, upsert=True)
    else:
        res = await db.ingestion_sessions.insert_one(data)
        session.id = res.inserted_id


async def get_session(session_id: str, user_id: ObjectId) -> IngestionSession | None:
    if not ObjectId.is_valid(session_id):
        return None
    doc = await get_db().ingestion_sessions.find_one(
        {"_id": ObjectId(session_id), "user_id": user_id, "deleted_at": None}
    )
    return IngestionSession(**doc) if doc else None


# ─────────────────────── Mode A: PDF ───────────────────────

async def create_pdf_session(
    user_id: ObjectId,
    files: list[tuple[str, bytes]],
) -> IngestionSession:
    settings = get_settings()
    session = IngestionSession(
        user_id=user_id,
        mode="pdf",
        status="uploading",
        progress_phase="uploading",
        progress_message="Αποθήκευση PDF αρχείων…",
        progress_updated_at=datetime.now(timezone.utc),
    )
    await _save_session(session)

    saved_files: list[UploadedFile] = []
    for filename, blob in files:
        if not blob:
            continue
        if len(blob) > settings.ingestion_max_file_mb * 1024 * 1024:
            session.error_message = f"File {filename} exceeds {settings.ingestion_max_file_mb}MB limit"
            session.status = "failed"
            await _save_session(session)
            return session

        digest, path = save_bytes_sharded(settings.upload_dir, blob, ext="pdf")
        saved_files.append(UploadedFile(
            filename=filename,
            sha256=digest,
            size_bytes=len(blob),
            page_count=None,
            storage_path=str(path),
        ))

    if not saved_files:
        session.error_message = "No PDF content received"
        session.status = "failed"
        session.progress_phase = "failed"
        await _save_session(session)
        return session

    session.uploaded_files = saved_files
    session.progress_message = f"Αποθηκεύτηκαν {len(saved_files)} PDF. Ξεκινά εξαγωγή κειμένου…"
    session.progress_updated_at = datetime.now(timezone.utc)
    await _save_session(session)
    return session


async def run_pdf_session(session: IngestionSession) -> IngestionSession:
    settings = get_settings()
    session.status = "extracting"
    session.progress_phase = "extracting"
    session.progress_message = "Εξαγωγή κειμένου από PDF…"
    session.progress_updated_at = datetime.now(timezone.utc)
    await _save_session(session)

    saved_files: list[UploadedFile] = []
    full_text_parts: list[str] = []
    for index, uploaded in enumerate(session.uploaded_files, start=1):
        try:
            extraction = extract_pdf_file(
                uploaded.storage_path,
                max_pages=settings.ingestion_max_pages,
            )
        except Exception as e:
            logger.exception("PDF extraction failed for {}", uploaded.filename)
            session.error_message = f"PDF extraction failed for {uploaded.filename}: {e}"
            session.status = "failed"
            session.progress_phase = "failed"
            await _save_session(session)
            return session

        uploaded.page_count = extraction.page_count
        saved_files.append(uploaded)
        logger.info(
            "PDF extracted [{}] file={} pages={} chars={} used_ocr={} warnings={}",
            session.id,
            uploaded.filename,
            extraction.page_count,
            len(extraction.text),
            extraction.used_ocr,
            len(extraction.warnings),
        )
        if extraction.text.strip():
            full_text_parts.append(f"### FILE: {uploaded.filename}\n{extraction.text}")
        session.progress_pages_done = index
        session.progress_pages_total = len(session.uploaded_files)
        session.progress_updated_at = datetime.now(timezone.utc)
        await _save_session(session)

    session.uploaded_files = saved_files
    session.raw_text_chars = sum(len(p) for p in full_text_parts)
    session.raw_text = "\n\n".join(full_text_parts)
    if not session.raw_text.strip():
        session.error_message = "No extractable text found in PDF files"
        session.status = "failed"
        session.progress_phase = "failed"
        await _save_session(session)
        return session

    await _save_session(session)

    await _normalize_and_enrich(session, session.raw_text, source="pdf_upload")
    return session


async def start_pdf_session(
    user_id: ObjectId,
    files: list[tuple[str, bytes]],
) -> IngestionSession:
    session = await create_pdf_session(user_id, files)
    if session.status != "failed":
        await run_pdf_session(session)
    return session


# ─────────────────────── Mode B: Website ───────────────────────

async def create_website_session(
    user_id: ObjectId, url: str,
) -> IngestionSession:
    """Create an empty website ingestion session and return it immediately
    so the API can respond fast and the frontend can start polling."""
    session = IngestionSession(
        user_id=user_id, mode="website", source_url=url, status="extracting",
    )
    session.progress_phase = "starting"
    session.progress_message = "Προετοιμασία crawl…"
    session.progress_updated_at = datetime.now(timezone.utc)
    await _save_session(session)
    return session


async def run_website_session(session: IngestionSession) -> IngestionSession:
    """Execute the actual crawl + LLM pipeline. Designed to run as a
    background task. Mutates `session` in place and persists progress."""
    settings = get_settings()
    url = session.source_url
    async def _progress(phase, done, total, current_url, msg):
        session.progress_phase = phase
        session.progress_pages_done = done
        session.progress_pages_total = total
        session.progress_current_url = current_url
        session.progress_message = msg
        session.progress_updated_at = datetime.now(timezone.utc)
        # Lightweight partial update — avoid serializing whole session each tick
        from backend.db.mongo import get_db as _gdb
        await _gdb().ingestion_sessions.update_one(
            {"_id": session.id},
            {"$set": {
                "progress_phase": phase,
                "progress_pages_done": done,
                "progress_pages_total": total,
                "progress_current_url": current_url,
                "progress_message": msg,
                "progress_updated_at": session.progress_updated_at,
                "pages_crawled": done,
            }},
        )

    try:
        crawl = await crawl_website(
            url,
            max_pages=settings.ingestion_web_max_pages,
            rate_limit_sec=settings.ingestion_web_rate_limit_sec,
            concurrency=getattr(settings, "ingestion_web_concurrency", 8),
            max_playwright_pages=getattr(settings, "ingestion_web_max_playwright", 8),
            progress_cb=_progress,
        )
    except Exception as e:
        logger.exception("Website crawl failed")
        session.error_message = f"Crawl failed: {e}"
        session.status = "failed"
        session.progress_phase = "failed"
        session.progress_message = str(e)
        await _save_session(session)
        return session

    now = datetime.now(timezone.utc)
    session.pages_crawled = len(crawl.pages)
    session.crawl_log = [
        CrawlLogEntry(url=p.url, status=p.status, bytes=p.bytes_len, error=p.error, at=now)
        for p in crawl.pages
    ]
    session.raw_text_chars = len(crawl.full_text)
    session.raw_text = crawl.full_text  # persist so we can resume after restart
    session.progress_phase = "extracting"
    session.progress_message = f"Crawl ολοκληρώθηκε: {len(crawl.pages)} σελίδες, {len(crawl.full_text):,} χαρακτήρες"
    await _save_session(session)

    if not crawl.full_text.strip():
        session.error_message = "No extractable content found on the website"
        session.status = "failed"
        session.progress_phase = "failed"
        await _save_session(session)
        return session

    await _normalize_and_enrich(session, crawl.full_text, source="website")
    return session


async def start_website_session(user_id: ObjectId, url: str) -> IngestionSession:
    """Backwards-compatible synchronous helper (used by scripts/tests)."""
    session = await create_website_session(user_id, url)
    return await run_website_session(session)


# ─────────────────────── Resume ───────────────────────

async def resume_stuck_sessions() -> int:
    """Find ingestion sessions interrupted by a server restart and resume them.

    A session is considered "stuck" if it is in normalizing/synonyms/cpv/extracting
    phase (or pending statuses) and has raw_text persisted. Returns the number of
    sessions that were re-launched as background tasks.
    """
    import asyncio as _asyncio
    db = get_db()
    cur = db.ingestion_sessions.find({
        "status": {"$in": ["normalizing", "extracting", "uploading"]},
        "deleted_at": None,
        "$or": [
            {"raw_text": {"$ne": None}},
            {"mode": "pdf", "uploaded_files.0": {"$exists": True}},
            {"mode": "website", "source_url": {"$ne": None}},
        ],
    })
    resumed = 0
    async for doc in cur:
        try:
            session = IngestionSession(**doc)
        except Exception as e:
            logger.warning("Skipping malformed session {}: {}", doc.get("_id"), e)
            continue
        text = session.raw_text or ""
        logger.info("Resuming stuck ingestion session {} (mode={}, phase={}, chars={})",
                    session.id, session.mode, session.progress_phase, len(text))

        async def _resume(s=session, t=text):
            try:
                if s.mode == "pdf" and not t:
                    await run_pdf_session(s)
                elif s.mode == "website" and not t:
                    # Website session που κόπηκε mid-crawl: ξανατρέχει το
                    # crawl από την αρχή (πριν ΔΕΝ το έπιανε καν το φίλτρο).
                    await run_website_session(s)
                else:
                    await _normalize_and_enrich(s, t, source=_source_from_mode(s.mode))
            except Exception as exc:  # noqa: BLE001
                logger.exception("Resume failed for session {}: {}", s.id, exc)
                s.status = "failed"
                s.progress_phase = "failed"
                s.error_message = f"Resume failed: {exc}"
                await _save_session(s)

        _asyncio.create_task(_resume())
        resumed += 1
    if resumed:
        logger.info("Auto-resumed {} stuck ingestion session(s)", resumed)
    return resumed


# ─────────────────────── Mode C: Chat ───────────────────────

async def start_chat_session(
    user_id: ObjectId, turns: list[ChatTurn],
) -> IngestionSession:
    session = await create_chat_session(user_id, turns)
    if session.status != "failed":
        await run_chat_session(session)
    return session


async def create_gemi_session(user_id: ObjectId, afm: str) -> IngestionSession:
    """🏢 GEMI Autopilot session — ΑΦΜ → ΚΑΔ → CPV drafts (ίδιο review flow!).

    Ο runner τρέχει το autocatalog (ΓΕΜΗ + LLM) και γεμίζει το session με
    ProductDraft — μετά: ΤΟ ΙΔΙΟ polling → step 3 (approval!) → catalogs!
    """
    now = datetime.now(timezone.utc)
    session = IngestionSession(
        user_id=user_id,
        mode="gemi",
        status="extracting",
        progress_phase="extracting",
        progress_message="Ανάλυση ΓΕΜΗ: ΚΑΔ → CPV…",
        progress_updated_at=now,
    )
    await _save_session(session)

    # Το ΑΦΜ του onboarding = δήλωση εταιρείας: το κρατάμε στο user ώστε
    # Capabilities/Discovery/Knowledge να βλέπουν το ίδιο ΑΦΜ (αμφίδρομα).
    try:
        await get_db()["users"].update_one(
            {"_id": user_id}, {"$set": {"vat_number": str(afm).strip()}})
    except Exception as exc:  # noqa: BLE001
        logger.warning("gemi session: user vat save failed: {}", exc)

    async def _runner() -> None:
        try:
            from backend.core.ingestion.gemi_autopilot import (
                generate_catalog_draft,
            )

            out = await generate_catalog_draft(get_db(), afm)
            if not out.get("available"):
                session.status = "failed"
                session.error_message = out.get("reason") or "Αποτυχία"
                session.progress_phase = "failed"
                session.progress_message = session.error_message
                session.progress_updated_at = datetime.now(timezone.utc)
                await _save_session(session)
                return
            drafts: list[ProductDraft] = []
            for i, it in enumerate(out.get("items") or [], 1):
                name = str(it.get("name") or "").strip()
                if len(name) < 4:
                    continue
                base = (re.sub(r"[^A-ZΑ-Ω0-9]", "", name.upper())[:10]
                        or "GEMI")
                from backend.core.ingestion.official_cpv import (
                    is_specific_cpv,
                )

                codes = [str(c) for c in
                         (it.get("cpv_codes") or [])][:4]
                specific = any(is_specific_cpv(c) for c in codes)
                drafts.append(ProductDraft(
                    sku=f"{base}-{i:02d}",
                    name=name[:160],
                    category="ΓΕΜΗ Autopilot",
                    description=str(it.get("description") or "")[:300],
                    ai_generated_cpv=codes,
                    ai_generated_keywords=[str(k) for k in
                                           (it.get("keywords") or [])][:8],
                    cpv_source="inferred" if specific else "",
                    confidence=0.75 if specific else 0.45,
                ))
            session.drafts = drafts
            session.raw_text_chars = len(out.get("objective") or "")
            session.status = "review"
            session.progress_phase = "review"
            session.progress_message = (
                f"{len(drafts)} προτάσεις από το ΓΕΜΗ — έλεγξε & έγκρινε!")
            session.progress_updated_at = datetime.now(timezone.utc)
            session.finalized_at = datetime.now(timezone.utc)
            await _save_session(session)
            logger.info("gemi session {}: {} drafts για ΑΦΜ {}",
                        session.id, len(drafts), afm)
        except Exception as exc:  # noqa: BLE001
            logger.exception("GEMI session failed: {}", exc)
            session.status = "failed"
            session.error_message = f"GEMI failed: {exc}"
            session.progress_phase = "failed"
            session.progress_message = session.error_message
            await _save_session(session)

    asyncio.create_task(_runner())
    return session


async def create_chat_session(
    user_id: ObjectId, turns: list[ChatTurn],
) -> IngestionSession:
    now = datetime.now(timezone.utc)
    db = get_db()

    # ── ΣΥΝΕΧΙΣΗ ΣΥΝΕΝΤΕΥΞΗΣ ───────────────────────────────────────────────
    # Ο 2ος γύρος (turns με assistant = απαντήσεις στις clarifying ερωτήσεις)
    # ΠΡΟΣΑΡΤΑΤΑΙ στο ανοιχτό awaiting_answers session — ΔΕΝ δημιουργεί νέο.
    # Αλλιώς το corpus του 2ου γύρου χάνει τα προϊόντα του 1ου και ο
    # normalizer βγάζει 0 drafts (είχαμε πραγματικό session failure έτσι).
    if any(t.role == "assistant" for t in turns):
        prev_doc = await db.ingestion_sessions.find_one(
            {"user_id": user_id, "mode": "chat", "status": "awaiting_answers",
             "deleted_at": None},
            sort=[("created_at", -1)],
        )
        if prev_doc:
            session = IngestionSession(**{k: v for k, v in prev_doc.items() if k != "_id"})
            session.id = prev_doc["_id"]
            session.chat_transcript = list(session.chat_transcript or []) + [
                {"role": t.role, "content": t.content} for t in turns
            ]
            session.raw_text = build_chat_corpus([
                ChatTurn(role=str(t.get("role")), content=str(t.get("content")))
                for t in session.chat_transcript
            ])
            session.raw_text_chars = len(session.raw_text)
            session.status = "extracting"
            session.progress_phase = "extracting"
            session.progress_message = "Σύνθεση περιγραφής προϊόντων…"
            session.clarifying_questions = []
            session.error_message = None
            session.finalized_at = None
            session.progress_updated_at = now
            await _save_session(session)
            return session

    session = IngestionSession(
        user_id=user_id,
        mode="chat",
        status="extracting",
        progress_phase="extracting",
        progress_message="Σύνθεση περιγραφής προϊόντων…",
        progress_updated_at=now,
    )
    session.chat_transcript = [{"role": t.role, "content": t.content} for t in turns]
    text = build_chat_corpus(turns)
    session.raw_text_chars = len(text)
    session.raw_text = text
    if not text.strip():
        session.error_message = "Empty chat input"
        session.status = "failed"
        session.progress_phase = "failed"
        session.progress_message = session.error_message
        await _save_session(session)
        return session

    await _save_session(session)

    # ── Διαλογική συνέντευξη: ΜΟΝΟ στον πρώτο γύρο (χωρίς απαντήσεις ακόμα).
    # Ο agent ρωτάει 2-3 πράγματα με CPV context και περιμένει. Ο 2ος γύρος
    # (turns με assistant) πάει κατευθείαν στο normalize.
    if (
        get_settings().ingestion_interview_enabled
        and not [t for t in turns if t.role == "assistant"]
        and text.strip()
    ):
        questions = await _interview_questions(text)
        if questions:
            session.clarifying_questions = questions
            session.status = "awaiting_answers"
            session.progress_phase = "clarifying"
            session.progress_message = (
                "Λίγες γρήγορες ερωτήσεις για να βγει ο κατάλογος ακριβώς "
                "όπως πουλάς — απάντησε ελεύθερα."
            )
            session.progress_updated_at = datetime.now(timezone.utc)
            await _save_session(session)
            return session

    return session


async def run_chat_session(session: IngestionSession) -> IngestionSession:
    text = session.raw_text or ""
    if not text and session.chat_transcript:
        turns = [ChatTurn(role=str(turn.get("role", "user")), content=str(turn.get("content", "")))
                 for turn in session.chat_transcript]
        text = build_chat_corpus(turns)
        session.raw_text = text
        session.raw_text_chars = len(text)

    session.status = "extracting"
    session.progress_phase = "extracting"
    session.progress_message = "Σύνθεση περιγραφής προϊόντων…"
    session.progress_updated_at = datetime.now(timezone.utc)
    await _save_session(session)

    if not text.strip():
        session.error_message = "Empty chat input"
        session.status = "failed"
        session.progress_phase = "failed"
        session.progress_message = session.error_message
        session.progress_updated_at = datetime.now(timezone.utc)
        await _save_session(session)
        return session

    try:
        await _normalize_and_enrich(session, text, source="chat")
    except Exception as exc:  # noqa: BLE001
        logger.exception("Chat ingestion session failed for {}: {}", session.id, exc)
        session.error_message = f"Chat ingestion failed: {exc}"
        session.status = "failed"
        session.progress_phase = "failed"
        session.progress_message = session.error_message
        session.progress_updated_at = datetime.now(timezone.utc)
    await _save_session(session)
    return session


async def _interview_questions(text: str) -> list[str]:
    """2-3 clarifying ερωτήσεις από τον agent — με CPV context από το λεξικό.

    Fail-open: αν το LLM δεν απαντήσει ή σφάλει, επιστρέφει [] και το
    κανονικό normalize τρέχει μόνο του (ο παλιός δρόμος δεν χάνεται).
    """
    from backend.core.ai.llm_client import NO_THINKING, get_llm_client
    from backend.core.ingestion.cpv_suggester import _mongo_shortlist_for_query, _safe_parse_json

    max_q = max(1, int(get_settings().ingestion_interview_max_questions))

    cpv_hints: list[str] = []
    try:
        cands = await _mongo_shortlist_for_query(text[:300])
        for c in cands[:4]:
            code = c.get("code") or ""
            label = c.get("description_el") or ""
            if code:
                cpv_hints.append(f"{code} — {label}")
    except Exception:  # noqa: BLE001
        pass
    hint_block = "\n".join(cpv_hints) if cpv_hints else "(καμία αντιστοίχιση ακόμα)"

    prompt = (
        "Είσαι ο ψηφιακός βοηθός πωλητή του TenderSense για δημόσιες προμήθειες. "
        "Ο χρήστης μόλις περιέγραψε την επιχείρησή του:\n"
        f"«{text[:800]}»\n\n"
        "Πιθανές οικογένειες CPV που ταιριάζουν (από το λεξικό μας):\n"
        f"{hint_block}\n\n"
        f"Ζήτα {max_q} ΣΥΝΤΟΜΕΣ, συγκεκριμένες ερωτήσεις (μία πρόταση η καθεμία, "
        "χωρίς ευγένειες) που θα ξεκαθαρίσουν ΑΚΡΙΒΩΣ τι πουλάει, ώστε να "
        "γραφτούν οι παροχές του με σωστά CPV. Όχι γενικότητες — π.χ. "
        "«νοικιάζεις ή πουλάς;», «εμπορικά ή κατοικίες;», «περιλαμβάνονται "
        "εγκαταστάσεις και συντήρηση;». Απάντησε ΜΟΝΟ JSON: "
        '{"questions": ["...", "..."]}'
    )
    try:
        client = get_llm_client()
        resp = await asyncio.wait_for(
            client.chat.completions.create(
                model=get_settings().llm_model_chat,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.3,
                max_tokens=400,
                extra_body=NO_THINKING,
            ),
            timeout=25.0,  # hard cap — το onboarding ΔΕΝ περιμένει ποτέ
        )
        data = _safe_parse_json(resp.choices[0].message.content or "{}")
        questions = [str(q).strip() for q in (data.get("questions") or []) if str(q).strip()]
        return questions[:max_q]
    except asyncio.TimeoutError:
        logger.warning("interview questions timed out (fail-open) — προχωράμε χωρίς συνέντευξη")
        return []
    except Exception as exc:  # noqa: BLE001
        logger.warning("interview questions failed (fail-open): {}", exc)
        return []


# ─────────────────────── Common pipeline ───────────────────────

async def _normalize_and_enrich(
    session: IngestionSession,
    text: str,
    source: IngestionSource,
) -> None:
    settings = get_settings()
    session.status = "normalizing"
    session.progress_phase = "embedding"
    session.progress_message = "Προετοιμασία και embedding καταλόγου…"
    session.progress_pages_done = 0
    session.progress_pages_total = 0
    await _save_session(session)

    chunks = build_catalog_text_chunks(text)
    session.source_chunk_count = len(chunks)
    session.progress_pages_total = len(chunks)
    session.progress_message = f"Embedding {len(chunks)} τμημάτων καταλόγου…"
    session.progress_updated_at = datetime.now(timezone.utc)
    await _save_session(session)
    try:
        session.source_embedding_count = index_ingestion_chunks(
            session_id=str(session.id),
            user_id=str(session.user_id),
            chunks=chunks,
            source=source,
        )
    except Exception as exc:
        logger.exception("Catalog source chunk embedding failed for session {}: {}", session.id, exc)
        session.error_message = f"Catalog source embedding failed: {exc}"
        session.status = "failed"
        session.progress_phase = "failed"
        session.progress_message = session.error_message
        await _save_session(session)
        return

    session.progress_phase = "normalizing"
    session.progress_message = "Εξαγωγή προϊόντων με AI…"
    session.progress_pages_done = 0
    session.progress_pages_total = len(chunks)
    session.progress_updated_at = datetime.now(timezone.utc)
    await _save_session(session)

    # ── ΠΡΩΤΑ: Canonicalizer — ΜΙΑ κλήση με ΟΛΟ το κείμενο ──
    # Ο LLM βλέπει ολόκληρο το έγγραφο (και τους ξεχωριστούς πίνακες) και
    # κάνει τη σύνθεση μόνος του. Fallback: chunked normalizer + joins.
    canonical_drafts: list[ProductDraft] | None = None
    if len(text) <= CANONICAL_MAX_CHARS:
        try:
            canonical = await canonicalize_catalog(text, model=settings.llm_model_chat)
            if canonical.drafts:
                canonical_drafts = canonical.drafts
                session.llm_calls.extend(canonical.llm_calls)
                session.total_cost_eur += canonical.total_cost_eur
                logger.info(
                    "canonicalizer: {} προϊόντα από μία κλήση ({} chars)",
                    len(canonical_drafts), len(text),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "canonicalizer failed ({}) — πέφτουμε στον chunked normalizer", exc
            )

    if canonical_drafts is not None:
        drafts_after_normalize = canonical_drafts
    else:
        async def _norm_progress(done: int, total: int) -> None:
            session.progress_phase = "normalizing"
            session.progress_pages_done = done
            session.progress_pages_total = total
            session.progress_message = f"AI batch {done}/{total}"
            session.progress_updated_at = datetime.now(timezone.utc)
            await get_db().ingestion_sessions.update_one(
                {"_id": session.id},
                {"$set": {
                    "progress_pages_done": done,
                    "progress_pages_total": total,
                    "progress_phase": session.progress_phase,
                    "progress_message": session.progress_message,
                    "progress_updated_at": session.progress_updated_at,
                }},
            )

        norm = await normalize_text_to_products(
            text,
            model=settings.llm_model_chat,
            progress_cb=_norm_progress,
            precomputed_chunks=chunks,
        )
        session.llm_calls.extend(norm.llm_calls)
        session.total_cost_eur += norm.total_cost_eur
        drafts_after_normalize = norm.drafts

        if norm.failed_chunks:
            session.error_message = (
                "Η AI εξαγωγή δεν ολοκλήρωσε όλα τα τμήματα του καταλόγου "
                f"(chunks: {', '.join(str(i) for i in norm.failed_chunks)}). "
                "Δεν αποθηκεύτηκε μερικός κατάλογος. Δοκίμασε ξανά ή ανέβασε μικρότερο PDF."
            )
            session.status = "failed"
            session.progress_phase = "failed"
            session.progress_message = session.error_message
            await _save_session(session)
            return

    if not drafts_after_normalize:
        if session.mode == "website":
            session.error_message = (
                "Δεν βρέθηκαν προϊόντα σε αυτές τις σελίδες — μοιάζουν με εταιρικό "
                "site χωρίς κατάλογο προϊόντων. Αν πουλάς ΥΠΗΡΕΣΙΕΣ, πήγαινε στον "
                "Τρόπο Γ (Συνομιλία) και περιέγραψέ τες σε μια πρόταση — π.χ. "
                "«Παρέχουμε υπηρεσίες τεχνικού συμβούλου σε ευρωπαϊκά έργα»."
            )
        else:
            session.error_message = (
                "Δεν βρέθηκαν προϊόντα στο κείμενο. Δοκίμασε ξανά με άλλο αρχείο, "
                "ή αν πουλάς υπηρεσίες χρησιμοποίησε τον Τρόπο Γ (Συνομιλία)."
            )
        session.status = "failed"
        session.progress_phase = "failed"
        session.progress_message = session.error_message
        session.progress_updated_at = datetime.now(timezone.utc)
        await _save_session(session)
        return

    session.progress_phase = "synonyms"
    session.progress_message = f"Παραγωγή συνωνύμων για {len(drafts_after_normalize)} προϊόντα…"
    session.progress_updated_at = datetime.now(timezone.utc)
    await _save_session(session)
    syn = await generate_synonyms(drafts_after_normalize, model=settings.llm_model_chat)
    session.llm_calls.extend(syn.llm_calls)
    session.total_cost_eur += syn.total_cost_eur

    # Join σε επίπεδο εγγράφου (ντετερμινιστική επιβεβαίωση) + κατηγορία PDF.
    # ΑΝΤΙ-ΠΑΡΑΙΣΘΗΣΗ: το CPV του LLM κρατιέται ΜΟΝΟ αν επιβεβαιώνεται από το
    # κείμενο (γραμμή SKU+CPV). Ό,τι δεν επιβεβαιώνεται πετιέται — θα μπει
    # inferred από το κλειστό λεξικό παρακάτω.
    _extract_cpv_from_document(text, syn.enriched)
    _confirm_or_drop_llm_cpv(text, syn.enriched)
    _recover_original_categories(text, syn.enriched)

    session.progress_phase = "cpv"
    session.progress_message = "Αντιστοίχιση CPV κωδικών (επίσημο λεξικό)…"
    session.progress_updated_at = datetime.now(timezone.utc)
    await _save_session(session)
    structured_catalog = all(draft.confidence >= 0.9 for draft in syn.enriched)
    cpv = await suggest_cpv(
        syn.enriched,
        model=settings.llm_model_chat,
        llm_rerank=not structured_catalog,
        use_jina_rerank=not structured_catalog,
    )
    session.llm_calls.extend(cpv.llm_calls)
    session.total_cost_eur += cpv.total_cost_eur

    # Τελικό validation + προέλευση: ό,τι κωδικός δεν είναι 8ψήφιος με
    # check digit ΔΕΝ αποθηκεύεται ποτέ (προστασία από σκουπίδια).
    for draft in cpv.enriched:
        draft.ai_generated_cpv = sanitize_cpv_codes(draft.ai_generated_cpv)
        if draft.ai_generated_cpv and not draft.cpv_source:
            draft.cpv_source = "inferred"

    # ── Benchmark αγοράς ανά παροχή (SERVICE FOCUS) ────────────────────
    # Ο πάροχος υπηρεσιών βγαίνει από το onboarding με pricing intelligence:
    # «Φύλαξη → μέση ανάθεση €165.392 (n=4.786)». Μόνο με n≥5 — αλλιώς σιωπή.
    from backend.core.bi.award_pricing import average_awards_by_thematic

    bench_cache: dict[str, dict[str, Any] | None] = {}
    for draft in cpv.enriched:
        if not draft.ai_generated_cpv:
            continue
        family = draft.ai_generated_cpv[0][:4]
        if family not in bench_cache:
            res = await average_awards_by_thematic(prefix=family)
            items = res.get("items") or []
            bench_cache[family] = items[0] if items else None
        bm = bench_cache[family]
        if bm and int(bm.get("n_contracts") or 0) >= 5:
            draft.benchmark = {
                "avg_eur": bm.get("avg_eur"),
                "n_contracts": bm.get("n_contracts"),
                "label": bm.get("label"),
                "note": "μέση αξία ανάθεσης στην αγορά (ΚΗΜΔΗΣ)",
            }

    session.drafts = cpv.enriched
    session.status = "review"
    session.progress_phase = "done"
    session.progress_message = f"Έτοιμο: {len(cpv.enriched)} προϊόντα"
    session.progress_updated_at = datetime.now(timezone.utc)
    await _save_session(session)


# ─────────────────────── Approval ───────────────────────

_CPV_CODE_RE = re.compile(r"\b\d{8}(?:-\d)?\b")


def _extract_cpv_from_document(text: str, drafts: list[ProductDraft]) -> None:
    """Join CPV από ξεχωριστό πίνακα στο ίδιο έγγραφο, με κλειδί το SKU.

    Ο πίνακας CPV των καταλόγων έχει ΜΙΑ γραμμή ανά προϊόν:
        «MF-GLV-7501 Χειρουργικά αναλώσιμα 33141420-0 — Χειρουργικά γάντια»
    Οπότε το σωστό pairing είναι ΑΝΑ ΓΡΑΜΜΗ (όχι παράθυρο γύρω από τον
    κωδικό — σε μικρά έγγραφα το παράθυρο πιάνει τα διπλανά SKU και μολύνει
    τους κωδικούς). Fallback (σπασμένο SKU σε πολλές γραμμές): flat κείμενο
    με μικρό παράθυρο, ΜΟΝΟ για όσα SKU έμειναν κενά.
    """
    if not drafts or not text:
        return
    skus = {d.sku.upper(): d for d in drafts if d.sku}

    # 1) Line-based: SKU + CPV στην ίδια γραμμή
    for line in text.splitlines():
        upper = line.upper()
        found_sku: str | None = None
        for sku in skus:
            if re.search(rf"(?<![A-Z0-9-]){re.escape(sku)}(?![A-Z0-9-])", upper):
                found_sku = sku
                break
        if not found_sku:
            continue
        codes = _CPV_CODE_RE.findall(line)
        if not codes:
            continue
        draft = skus[found_sku]
        draft.ai_generated_cpv = sanitize_cpv_codes([codes[0]])
        if draft.ai_generated_cpv:
            draft.cpv_source = "document"

    # 2) Flat fallback: SKU σπασμένα σε γραμμές (PDF πίνακες) — μικρό παράθυρο
    flat = re.sub(r"\s+", "", text)
    if len(flat) < len(text) * 0.6:  # όντως υπάρχουν σπασίματα
        for sku, draft in skus.items():
            if draft.ai_generated_cpv:
                continue
            pos = flat.find(sku)
            if pos < 0:
                continue
            window = flat[max(0, pos - 80): pos + len(sku) + 80]
            codes = _CPV_CODE_RE.findall(window)
            if codes:
                draft.ai_generated_cpv = sanitize_cpv_codes([codes[0]])
                if draft.ai_generated_cpv:
                    draft.cpv_source = "document"


def _confirm_or_drop_llm_cpv(text: str, drafts: list[ProductDraft]) -> None:
    """ΑΝΤΙ-ΠΑΡΑΙΣΘΗΣΗ: CPV που έδωσε το LLM κρατιέται ΜΟΝΟ αν
    επιβεβαιώνεται ΡΗΤΑ στο κείμενο (ίδια γραμμή με το SKU). Αλλιώς
    πετιέται — θα μπει inferred από το κλειστό λεξικό."""
    if not drafts or not text:
        return
    by_sku = {d.sku.upper(): d for d in drafts if d.sku}
    confirmed: dict[str, set[str]] = {}
    for line in text.splitlines():
        upper = line.upper()
        found_sku: str | None = None
        for sku in by_sku:
            if re.search(rf"(?<![A-Z0-9-]){re.escape(sku)}(?![A-Z0-9-])", upper):
                found_sku = sku
                break
        if not found_sku:
            continue
        codes = set(sanitize_cpv_codes(_CPV_CODE_RE.findall(line)))
        if codes:
            confirmed.setdefault(found_sku, set()).update(codes)
    for sku, draft in by_sku.items():
        if not draft.ai_generated_cpv:
            continue
        allowed = confirmed.get(sku, set())
        kept = [c for c in draft.ai_generated_cpv if c in allowed]
        draft.ai_generated_cpv = sanitize_cpv_codes(kept)
        if not draft.ai_generated_cpv:
            draft.cpv_source = ""


def _recover_original_categories(text: str, drafts: list[ProductDraft]) -> None:
    """Ανάκτηση της κατηγορίας ΟΠΩΣ ΓΡΑΦΤΗΚΕ στο έγγραφο.

    Στον πίνακα «Αντιστοίχιση κωδικών CPV» η γραμμή έχει τη μορφή:
        «MF-DRS-0709 Επιδεσμικό υλικό 33141110-4 — Επίδεσμοι»
    δηλαδή η κατηγορία του PDF βρίσκεται ΑΝΑΜΕΣΑ στο SKU και τον κωδικό —
    αν διαφέρει από την κανονικοποιημένη, φυλάσσεται στο category_original
    (ο πελάτης βλέπει τη δική του λέξη, όχι σιωπηλή αλλαγή).
    """
    if not drafts or not text:
        return
    skus = {d.sku.upper(): d for d in drafts if d.sku}
    for line in text.splitlines():
        upper = line.upper()
        found_sku: str | None = None
        for sku in skus:
            if re.search(rf"(?<![A-Z0-9-]){re.escape(sku)}(?![A-Z0-9-])", upper):
                found_sku = sku
                break
        if not found_sku:
            continue
        m = re.search(
            rf"{re.escape(found_sku)}\s+(.+?)\s+{_CPV_CODE_RE.pattern}",
            line,
            re.IGNORECASE,
        )
        if m:
            cat = " ".join(m.group(1).split()).strip()
            if 2 <= len(cat) <= 80 and not cat.startswith(("-", "—")):
                skus[found_sku].category_original = cat[:120]

async def approve_session(
    session_id: str,
    user_id: ObjectId,
    approved_skus: Iterable[str],
    edits: dict[str, ProductDraft] | None = None,
) -> tuple[IngestionSession, list[CatalogProduct]]:
    session = await get_session(session_id, user_id)
    if not session:
        raise LookupError("Session not found")
    if session.status not in ("review", "approved"):
        raise ValueError(f"Cannot approve session with status={session.status}")

    edits = edits or {}
    approved_set = {s for s in approved_skus}
    drafts_by_sku = {d.sku: d for d in session.drafts}

    products_to_save: list[CatalogProduct] = []
    now = datetime.now(timezone.utc)

    for sku in approved_set:
        base = edits.get(sku) or drafts_by_sku.get(sku)
        if not base:
            continue
        product = CatalogProduct(
            user_id=user_id,
            sku=base.sku,
            name=base.name,
            category=base.category,
            category_original=base.category_original or base.category,
            manufacturer=base.manufacturer,
            description=base.description,
            technical_specs=base.technical_specs,
            kind=base.kind,
            ai_generated_synonyms=base.ai_generated_synonyms,
            ai_generated_cpv=sanitize_cpv_codes(base.ai_generated_cpv),
            ai_generated_keywords=base.ai_generated_keywords,
            packaging=base.packaging,
            pricing=Pricing(list_price=base.price_eur) if base.price_eur else Pricing(),
            ai_generation_metadata=AIGenerationMetadata(
                source=_source_from_mode(session.mode),
                source_ref=_source_ref(session),
                extraction_session_id=str(session.id),
                model=session.llm_calls[-1].model if session.llm_calls else None,
                generated_at=now,
                user_approved=True,
                user_approved_at=now,
                user_edits=[f"approved_via_session={session.id}"] + (
                    ["edited"] if sku in edits else []
                ),
                cpv_source=base.cpv_source,
            ),
        )
        product.effective_synonyms = product.compute_effective_synonyms()
        products_to_save.append(product)

    db = get_db()
    saved: list[CatalogProduct] = []
    restored_product_ids: list[ObjectId] = []
    for p in products_to_save:
        try:
            existing_doc = await db.catalogs.find_one({"user_id": p.user_id, "sku": p.sku})
            restore_soft_deleted = False
            if existing_doc:
                existing = CatalogProduct.model_validate(existing_doc)
                restore_soft_deleted = existing.deleted_at is not None
                p.id = existing.id
                p.created_at = existing.created_at
                p.name = p.name or existing.name
                p.category = p.category or existing.category
                p.manufacturer = p.manufacturer or existing.manufacturer
                p.description = p.description or existing.description
                p.technical_specs = p.technical_specs or existing.technical_specs
                p.ai_generated_synonyms = p.ai_generated_synonyms or existing.ai_generated_synonyms
                p.ai_generated_cpv = p.ai_generated_cpv or existing.ai_generated_cpv
                p.ai_generated_keywords = p.ai_generated_keywords or existing.ai_generated_keywords
                p.pricing = existing.pricing
                p.knowledge_summary = existing.knowledge_summary
                p.knowledge_attributes = existing.knowledge_attributes
                p.knowledge_document_ids = existing.knowledge_document_ids
                p.knowledge_evidence_count = existing.knowledge_evidence_count
                p.knowledge_completeness = existing.knowledge_completeness
                p.knowledge_updated_at = existing.knowledge_updated_at
                p.user_added_synonyms = existing.user_added_synonyms
                p.user_excluded_synonyms = existing.user_excluded_synonyms
                p.embedding_id = existing.embedding_id
                p.active = True if restore_soft_deleted else existing.active
                p.effective_synonyms = p.compute_effective_synonyms()

            data = p.to_mongo()
            # Mongo δεν επιτρέπει το ίδιο path να εμφανίζεται και σε $set και σε $setOnInsert.
            # Το `created_at` πρέπει να μπει ΜΟΝΟ σε $setOnInsert (δεν αλλάζει στα updates),
            # ενώ το `_id` δεν πρέπει ποτέ να μπαίνει σε $set/upsert query body.
            created_at = data.pop("created_at", p.created_at)
            data.pop("_id", None)
            update_doc: dict = {"$set": data, "$setOnInsert": {"created_at": created_at}}
            if restore_soft_deleted:
                update_doc["$unset"] = {"deleted_at": ""}
            await db.catalogs.update_one(
                {"user_id": p.user_id, "sku": p.sku},
                update_doc,
                upsert=True,
            )
            doc = await db.catalogs.find_one({"user_id": p.user_id, "sku": p.sku})
            if doc:
                saved_product = CatalogProduct(**doc)
                saved.append(saved_product)
                if restore_soft_deleted and saved_product.id is not None:
                    restored_product_ids.append(saved_product.id)
        except Exception as exc:  # noqa: BLE001
            # ΕΝΑ προϊόν που αποτυγχάνει δεν πρέπει να ρίχνει 500 και να
            # χάνει τα υπόλοιπα — σώζουμε όσα πέρασαν και το σημειώνουμε.
            logger.exception("approve: product {} failed to save — continuing: {}", p.sku, exc)

    if restored_product_ids:
        await match_repo.restore_products(user_id, restored_product_ids)

    # Index in Chroma
    if saved:
        try:
            await index_products(str(user_id), saved)
            for p in saved:
                await db.catalogs.update_one(
                    {"_id": p.id}, {"$set": {"embedding_id": p.embedding_id}}
                )
        except Exception as e:
            logger.exception("Chroma indexing failed: {}", e)

    session.user_approved_count = len(saved)
    session.user_rejected_count = max(0, len(session.drafts) - len(approved_set))
    session.user_edited_count = sum(1 for s in approved_set if s in edits)
    session.status = "approved"
    session.finalized_at = now
    await _save_session(session)

    if saved:
        # Οι βαριές δουλειές (domain profile με LLM + source scan + rematch)
        # τρέχουν ΣΤΟ BACKGROUND — το /approve πρέπει να απαντάει άμεσα
        # (αλλιώς το κουμπί «Αποθήκευση…» κολλάει έως και λεπτά στο UI).
        # ΣΕΙΡΑ ΣΗΜΑΣΙΑΣ: το γρήγορο ντετερμινιστικό domain detection τρέχει
        # ΠΡΩΤΑ (δευτερόλεπτα) ώστε το rematch να έχει roots άμεσα — το
        # LLM domain policy (4-6 λεπτά) τρέχει ΤΕΛΕΥΤΑΙΟ και ανεξάρτητα.
        async def _post_approve_tasks() -> None:
            detection = None
            # 0) Orphan cleanup: matches με SKU που δεν υπάρχει πλέον στον
            # ενεργό κατάλογο (π.χ. μετά από διαγραφή/αντικατάσταση catalog).
            # Χωρίς αυτό, το UI δείχνει matches «φαντάσματα» με παλιά SKU.
            try:
                active_skus = [d["sku"] async for d in db["catalogs"].find(
                    {"user_id": user_id, "deleted_at": None}, {"sku": 1})]
                res = await db["matches"].delete_many({
                    "user_id": user_id,
                    "product_sku": {"$nin": active_skus},
                })
                if res.deleted_count:
                    logger.info(
                        "ingestion: orphan matches cleanup user={} deleted={}",
                        user_id, res.deleted_count)
            except Exception as exc:  # noqa: BLE001
                logger.exception(
                    "ingestion: orphan matches cleanup failed user={}: {}",
                    user_id, exc)
            try:
                from backend.core.matching.catalog_cpv import (
                    catalog_cpv_backfill,
                )

                cpv_stats = await catalog_cpv_backfill(user_id, ai_limit=20)
                logger.info(
                    "ingestion: post-approve cpv backfill user={} filled={} "
                    "(ai={})", user_id, cpv_stats.get("filled"),
                    cpv_stats.get("ai_filled"))
            except Exception as exc:  # noqa: BLE001
                logger.exception(
                    "ingestion: post-approve cpv backfill failed user={}: {}",
                    user_id, exc)
            try:
                detection = await detect_catalog_domain(user_id, generate_policy=False)
                logger.info(
                    "ingestion: domain profile recomputed user={} primary={} cpv_roots={}",
                    user_id,
                    detection.profile.primary_label,
                    detection.profile.cpv_roots,
                )
                trigger_catalog_source_scan(
                    user_id,
                    reason=f"ingestion_approved:{session.mode}",
                    include_sources=False,  # εθνικά crawls = ΜΟΝΟ scheduler
                    include_rematch=True,
                    rematch_skus=[p.sku for p in saved if p.sku],
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("ingestion: post-approve domain/rematch failed for user {}: {}", user_id, exc)
            finally:
                try:
                    if detection and detection.profile.product_count:
                        from backend.core.ai.domain_policy import ensure_catalog_domain_policy
                        profile_after = await ensure_catalog_domain_policy(
                            user_id=user_id,
                            profile=detection.profile,
                            force=True,
                        )
                        # Όταν το policy φτάσει, τα matches που γράφτηκαν
                        # «unscoped» πρέπει να ξανασκοραριστούν με το πλήρες
                        # domain scope — ένα ακόμα rematch (idempotent).
                        if profile_after and profile_after.domain_policy:
                            trigger_catalog_source_scan(
                                user_id,
                                reason="domain_policy_arrived",
                                include_sources=False,
                                include_rematch=True,
                                rematch_skus=[p.sku for p in saved if p.sku],
                            )
                except Exception as exc:  # noqa: BLE001
                    logger.exception("ingestion: post-approve domain policy failed for user {}: {}", user_id, exc)

        asyncio.create_task(_post_approve_tasks())

    return session, saved


def _source_from_mode(mode: str) -> IngestionSource:
    return {"pdf": "pdf_upload", "website": "website", "chat": "chat"}.get(mode, "manual")  # type: ignore[return-value]


def _source_ref(session: IngestionSession) -> str | None:
    if session.mode == "pdf" and session.uploaded_files:
        return ", ".join(f.filename for f in session.uploaded_files)
    if session.mode == "website":
        return session.source_url
    return None
