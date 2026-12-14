"""Scout — ο προληπτικός πράκτορας σάρωσης pre-tender πηγών ανά χρήστη.

Ο Scout ΔΕΝ διπλο-κάνει το matching των tenders: αυτό τρέχει inline στο
crawl (match_tenders) και έχει δικά του notifications/digest. Ο Scout
καλύπτει ό,τι έρχεται ΠΡΙΝ την προκήρυξη:

  signal (Διαύγεια σκοπιμότητα/ανάληψη/προγραμματική)
  funding (ΕΣΠΑ / Ελλάδα 2.0 προσκλήσεις)
  deliberation (διαβουλεύσεις ΕΣΗΔΗΣ)
  ted (TED notices πριν το ΕΣΗΔΗΣ)
  + twins (warm verdicts, χωρίς events)

Κύκλος:
1. Incremental νέα docs ανά corpus (watermark με ObjectId — type-safe).
2. Ανά ενεργό χρήστη-προμηθευτή:
   a. candidates = semantic recall από το pre_tender_docs (query: ο κατάλογός
      του) ∪ ντετερμινιστικά (CPV roots νέων docs ∩ scope χρήστη).
   b. relevance_gate: ντετερμινιστικό → AI επιβεβαίωση με κατάλογο+CPV,
      γράφει στο verdict store (cache για τις σελίδες).
   c. Τα σχετικά → agent event (🔭, dedup ανά item).
   d. Digest push (email/Telegram) με τα κορυφαία score ≥ threshold,
      respect quiet hours + cooldown ανά χρήστη.
3. Watermarks + στατιστικά.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.ai import verdict_store
from backend.core.ai.relevance_gate import gate_items_for_user, item_key as _gate_item_key
from backend.core.agent import agent_events
from backend.core.documents.pre_tender_index import CORPORA, semantic_pre_tender_candidates
from backend.db.mongo import get_db

STATE_COLLECTION = "scout_state"
USERS_COLLECTION = "scout_users"
SCOUT_CORPORA = ("signal", "funding", "deliberation", "ted")
EVENT_KIND = "scout_relevant"

# Canonical text fields ανά corpus — ΙΔΙΑ με τα radar sections, ώστε τα
# fingerprints στο verdict store να ταιριάζουν: ο Scout ζεσταίνει το cache
# που διαβάζει μετά το radar ΧΩΡΙΣ νέα AI κλήση.
CORPUS_TEXT_KEYS: dict[str, tuple[str, ...]] = {
    "signal": ("subject", "enriched_text", "organization"),
    "funding": ("subject", "enriched_text", "organization"),
    "deliberation": ("title", "authority"),
    "ted": ("title",),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _compact(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].strip()


async def _watermark(db, corpus: str) -> ObjectId:
    doc = await db[STATE_COLLECTION].find_one({"corpus": corpus})
    if doc and isinstance(doc.get("last_oid"), ObjectId):
        return doc["last_oid"]
    lookback = max(1, int(get_settings().scout_initial_lookback_days))
    return ObjectId.from_datetime(_now() - timedelta(days=lookback))


async def _save_watermark(db, corpus: str, last_oid: ObjectId) -> None:
    await db[STATE_COLLECTION].update_one(
        {"corpus": corpus},
        {"$set": {"corpus": corpus, "last_oid": last_oid, "updated_at": _now()}},
        upsert=True,
    )


async def _new_docs(
    db, corpus: str, limit: int, *, after_oid: ObjectId | None = None,
) -> list[dict[str, Any]]:
    spec = CORPORA[corpus]
    wm = after_oid if after_oid is not None else await _watermark(db, corpus)
    return await db[spec["mongo"]].find({"_id": {"$gt": wm}}).sort(
        "_id", 1).limit(limit).to_list(limit)


def _item_from_doc(corpus: str, doc: dict[str, Any]) -> dict[str, Any]:
    """Item για το relevance gate με τα ΙΔΙΑ πεδία-κλειδιά με το radar.

    Το id field (ada/guid/publication_number) μπαίνει ΑΥΤΟΥΣΙΟ ώστε
    ``item_key()`` να δίνει το ίδιο «ada:...»/«guid:...»/«publication_number:...»
    και στα δύο pipelines — ίδιο fingerprint, ίδιο verdict.
    """
    spec = CORPORA[corpus]
    source_id = str(doc.get(spec["id_field"]) or "")
    cpvs: list[str] = []
    if spec["cpv_field"]:
        cpvs = [str(c) for c in (doc.get(spec["cpv_field"]) or []) if c]
    item: dict[str, Any] = {
        spec["id_field"]: source_id,
        "corpus": corpus,
        "source_id": source_id,
        "title": _compact(doc.get(spec["title_field"]), 300),
        "cpv_codes": cpvs,
        "url": str(doc.get(spec["url_field"]) or "")[:500] or None,
        "date": str(doc.get(spec["date_field"]) or "")[:40],
    }
    # Τα canonical πεδία κειμένου που βλέπει το gate (για fingerprint/πλήρες prompt).
    for field in CORPUS_TEXT_KEYS.get(corpus, ()):
        item[field] = doc.get(field)
    return item


async def _catalog_query_texts(db, user_id: Any, n: int) -> list[str]:
    docs = await db["catalogs"].find(
        {"user_id": user_id, "active": True, "deleted_at": None},
        {"name": 1, "description": 1, "category": 1, "_id": 0},
    ).limit(max(1, n)).to_list(max(1, n))
    out: list[str] = []
    for d in docs:
        parts = [_compact(d.get("name"), 200), _compact(d.get("description"), 300)]
        text = " ".join(p for p in parts if p)
        if text:
            out.append(text)
    return out


async def _active_suppliers(db, limit: int) -> list[dict[str, Any]]:
    """Ενεργοί, licensed προμηθευτές ΠΟΥ ΕΧΟΥΝ κατάλογο (μόνο αυτοί έχουν κρίση)."""
    now = _now()
    q = {
        "active": True,
        # Missing role = supplier (ο Pydantic default) — παλιά docs (π.χ. seed
        # demo χρηστών) δεν έχουν καθόλου πεδίο role.
        "$and": [{"$or": [{"role": "supplier"}, {"role": {"$exists": False}}]}],
        "license_status": "active",
        "$or": [{"license_expires_at": None}, {"license_expires_at": {"$gt": now}}],
    }
    users = await db["users"].find(q).limit(limit).to_list(limit)
    if not users:
        return []
    with_catalog = set(await db["catalogs"].distinct(
        "user_id", {"user_id": {"$in": [u["_id"] for u in users]}, "deleted_at": None}))
    return [u for u in users if u["_id"] in with_catalog]


async def _user_last_push(db, user_id: Any) -> datetime | None:
    doc = await db[USERS_COLLECTION].find_one({"user_id": user_id})
    if doc and isinstance(doc.get("last_push_at"), datetime):
        return doc["last_push_at"]
    return None


async def _mark_user_push(db, user_id: Any) -> None:
    await db[USERS_COLLECTION].update_one(
        {"user_id": user_id},
        {"$set": {"user_id": user_id, "last_push_at": _now()}},
        upsert=True,
    )


def _digest_text(company: str, items: list[dict[str, Any]], base_url: str) -> tuple[str, str, str]:
    """(subject, html, text) για τον push — ντετερμινιστικό, χωρίς LLM."""
    n = len(items)
    subject = f"🔭 TenderSense Scout: {n} νέες σχετικές εξελίξεις πριν την προκήρυξη"
    lines_html: list[str] = []
    lines_text: list[str] = []
    for it in items:
        rel = it.get("relevance") or {}
        title = _compact(it.get("title"), 140)
        score = round(float(rel.get("score") or 0.0) * 100)
        reason = _compact(rel.get("reason"), 120)
        url = it.get("url") or base_url
        lines_html.append(
            f'<li><a href="{url}">{title}</a> — <b>{score}%</b> · {reason}</li>')
        lines_text.append(f"- {title} ({score}%) — {reason}\n  {url}")
    html = (
        f"<p>Γεια σας,</p><p>Ο Scout εντόπισε <b>{n}</b> νέες σχετικές εξελίξεις "
        f"(πριν βγει διαγωνισμός):</p><ul>{''.join(lines_html)}</ul>"
        f'<p><a href="{base_url}/radar">Άνοιγμα ραντάρ</a></p>')
    text = (f"Ο Scout εντόπισε {n} νέες σχετικές εξελίξεις:\n\n"
            + "\n".join(lines_text) + f"\n\nΡαντάρ: {base_url}/radar")
    return subject, html, text


async def _push_digest(db, user: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, int]:
    """Στέλνει digest (email/Telegram) με quiet hours + cooldown + min score."""
    settings = get_settings()
    from backend.core.notifications.service import _in_quiet_hours, _send_email, _send_telegram

    stats = {"telegram": 0, "email": 0}
    prefs = user.get("notification_prefs") or {}
    if not prefs.get("enabled", True) or not items:
        return stats
    min_score = max(float(prefs.get("min_score") or 0.0), settings.scout_notify_min_score)
    top = [i for i in items
           if float((i.get("relevance") or {}).get("score") or 0.0) >= min_score]
    top = top[: settings.scout_notify_max_items]
    if not top:
        return stats
    if _in_quiet_hours(int(prefs.get("quiet_hours_start", 22)),
                       int(prefs.get("quiet_hours_end", 8))):
        return stats
    last = await _user_last_push(db, user["_id"])
    if last is not None and (_now() - last) < timedelta(
            minutes=settings.scout_notify_cooldown_min):
        return stats

    base = settings.public_base_url.rstrip("/") or settings.notifications_app_base_url.rstrip("/")
    subject, html, text = _digest_text(user.get("company_name") or "", top, base)
    if prefs.get("telegram_enabled") and prefs.get("telegram_chat_id") and settings.telegram_bot_token:
        if await _send_telegram(settings.telegram_bot_token, prefs["telegram_chat_id"], text):
            stats["telegram"] = 1
    if prefs.get("email_enabled") and prefs.get("email_address"):
        if await _send_email(prefs["email_address"], subject, html, text):
            stats["email"] = 1
    if stats["telegram"] or stats["email"]:
        await _mark_user_push(db, user["_id"])
        for corpus in SCOUT_CORPORA:
            keys = [_gate_item_key(i) for i in top if i.get("corpus") == corpus]
            if keys:
                await verdict_store.mark_notified(user["_id"], corpus, keys)
    return stats


async def run_scout(
    *,
    user_email: str | None = None,
    corpora: list[str] | None = None,
    dry_run: bool = False,
    include_twins: bool = True,
) -> dict[str, Any]:
    """Ένας πλήρης κύκλος Scout. Idempotent (dedup events + verdict fingerprints)."""
    settings = get_settings()
    db = get_db()
    await agent_events.ensure_indexes()
    await verdict_store.ensure_indexes()

    corpora = [c for c in (corpora or list(SCOUT_CORPORA)) if c in CORPORA]
    stats: dict[str, Any] = {
        "corpora": {}, "users": 0, "candidates": 0, "relevant": 0,
        "events": 0, "pushes": {"telegram": 0, "email": 0}, "errors": 0,
        "dry_run": dry_run,
    }

    # 1. Incremental νέα docs ανά corpus — με drain: ένα backlog μεγαλύτερο
    # από το batch ΔΕΝ περιμένει πολλούς κύκλους (bounded batches/cycle).
    drain_batches = max(1, int(getattr(settings, "scout_drain_batches", 3)))
    new_docs: dict[str, list[dict[str, Any]]] = {}
    last_oids: dict[str, ObjectId] = {}
    for corpus in corpora:
        docs: list[dict[str, Any]] = []
        try:
            cursor_oid: ObjectId | None = None
            for _ in range(drain_batches):
                batch = await _new_docs(
                    db, corpus, settings.scout_max_docs_per_corpus, after_oid=cursor_oid)
                if not batch:
                    break
                docs.extend(batch)
                cursor_oid = batch[-1]["_id"]
                if len(batch) < settings.scout_max_docs_per_corpus:
                    break
        except Exception as exc:  # noqa: BLE001
            logger.warning("scout: {} watermark/read failed: {}", corpus, exc)
        new_docs[corpus] = docs
        if docs:
            last_oids[corpus] = docs[-1]["_id"]
        stats["corpora"][corpus] = {"new_docs": len(docs)}

    if not any(new_docs.values()) and not include_twins and not user_email:
        stats["note"] = "no new documents"
        return stats

    # 2. Χρήστες (ή ένας, για manual/δοκιμή)
    if user_email:
        u = await db["users"].find_one({"email": user_email.lower()})
        users = [u] if u else []
    else:
        users = await _active_suppliers(db, settings.scout_max_users)
    stats["users"] = len(users)

    # 3. Twins pool (warm verdicts — ΟΧΙ events)
    twins_pool: list[dict[str, Any]] = []
    if include_twins:
        try:
            from backend.core.agent.future_twin.service import list_twins

            td = await list_twins(status="ACTIVE", limit=200)
            twins_pool = td.get("items") or []
        except Exception as exc:  # noqa: BLE001
            logger.warning("scout: twins pool failed: {}", exc)

    for user in users:
        uid = user["_id"]
        try:
            from backend.core.ai.domain_scope import effective_scope

            scope = await effective_scope(uid)
            by_corpus: dict[str, dict[str, dict[str, Any]]] = {c: {} for c in corpora}

            # (a) semantic recall από το pre-tender RAG → resolve σε πλήρη Mongo
            # docs (ίδια πεδία με το radar → ίδιο fingerprint → warm cache).
            queries = await _catalog_query_texts(db, uid, settings.scout_query_items)
            if queries:
                try:
                    cands = semantic_pre_tender_candidates(
                        queries, k=18, cpv_roots=set(scope.roots) or None)
                    by_sem: dict[str, list[str]] = {}
                    sem_scores: dict[str, float] = {}
                    for cand in cands:
                        corpus = str(cand.get("corpus") or "")
                        sid = str(cand.get("source_id") or "")
                        if corpus in by_corpus and sid:
                            by_sem.setdefault(corpus, []).append(sid)
                            sem_scores[f"{corpus}:{sid}"] = float(cand.get("score") or 0.0)
                    for corpus, sids in by_sem.items():
                        spec = CORPORA[corpus]
                        docs = await db[spec["mongo"]].find(
                            {spec["id_field"]: {"$in": sids}}).to_list(len(sids))
                        for doc in docs:
                            item = _item_from_doc(corpus, doc)
                            item["_semantic_score"] = sem_scores.get(
                                f"{corpus}:{doc.get(spec['id_field'])}", 0.0)
                            by_corpus[corpus][_gate_item_key(item)] = item
                except Exception as exc:  # noqa: BLE001
                    logger.warning("scout: semantic recall failed user={}: {}", uid, exc)

            # (b) ντετερμινιστικά: νέα docs με CPV roots εντός scope
            for corpus, docs in new_docs.items():
                for doc in docs:
                    item = _item_from_doc(corpus, doc)
                    cpv_roots = {str(c)[:2] for c in item["cpv_codes"] if c}
                    det_hit = bool(cpv_roots & set(scope.roots)) if cpv_roots else False
                    if det_hit:
                        by_corpus[corpus][_gate_item_key(item)] = item

            # (c) gate ανά corpus + events
            user_candidates = 0
            user_relevant: list[dict[str, Any]] = []
            for corpus in corpora:
                items = list(by_corpus[corpus].values())[: settings.scout_max_candidates_per_user]
                if not items:
                    continue
                user_candidates += len(items)
                rel, _other = await gate_items_for_user(
                    uid, items, namespace=corpus,
                    text_keys=CORPUS_TEXT_KEYS.get(corpus, ("title",)),
                    cpv_key="cpv_codes",
                    max_ai=settings.scout_max_candidates_per_user,
                )
                for item in rel:
                    user_relevant.append(item)
                    if dry_run:
                        continue
                    url = item.get("url")
                    title = item.get("title") or _gate_item_key(item)
                    reason = (item.get("relevance") or {}).get("reason") or ""
                    if not url:
                        continue
                    created = await agent_events.create_event(
                        user_id=uid, kind=EVENT_KIND, level="context",
                        text=f"🔭 Νέα σχετική εξέλιξη πριν την προκήρυξη: {title}"
                             + (f" — {reason}" if reason else ""),
                        evidence=[{"type": "url", "ref": url}],
                        confidence=float((item.get("relevance") or {}).get("score") or 0.0),
                        dedup_key=_gate_item_key(item),
                    )
                    if created:
                        stats["events"] += 1
            stats["candidates"] += user_candidates
            stats["relevant"] += len(user_relevant)

            # (d) push digest
            if user_relevant and not dry_run and settings.scout_notify_enabled:
                push_stats = await _push_digest(db, user, user_relevant)
                stats["pushes"]["telegram"] += push_stats.get("telegram", 0)
                stats["pushes"]["email"] += push_stats.get("email", 0)

            # (e) twins warm (verdicts μόνο)
            if twins_pool and not dry_run:
                try:
                    from backend.core.agent.future_twin.relevance import filter_twins_for_user

                    await filter_twins_for_user(uid, twins_pool[:60], max_ai=24)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("scout: twins warm failed user={}: {}", uid, exc)
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            logger.warning("scout: user {} failed: {}", user.get("email"), exc)

    # 4. Watermarks (μετά την επιτυχή σάρωση — και χωρίς νέους χρήστες)
    if not dry_run:
        for corpus, oid in last_oids.items():
            await _save_watermark(db, corpus, oid)

    logger.info("scout: {}", stats)
    return stats
