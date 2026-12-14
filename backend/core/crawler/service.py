"""Crawler orchestration — runs source-specific crawlers, persists results,
and indexes them into Chroma."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.crawler.isupplies import (
    IsuppliesAuthority,
    fetch_detail,
    list_tenders as isupplies_list,
    merge_detail_into_tender,
)
from backend.core.crawler.isupplies_discovery import discover_isupplies
from backend.core.crawler.diavgeia import crawl_diavgeia as diavgeia_crawl
from backend.core.crawler.eshdis import crawl_eshdis_window as eshdis_crawl
from backend.core.crawler.kimdis import crawl_kimdis_notices
from backend.core.embeddings.tender_indexer import index_tenders
from backend.core.matching.service import match_tenders
from backend.db.repositories import authority_repo, crawler_run_repo, kimdis_repo, tender_repo
from backend.models.tender import Tender


_EXPECTED_CRAWL_ERRORS = (
    httpx.TimeoutException,
    httpx.NetworkError,
    httpx.RemoteProtocolError,
)


def _authority_to_isupplies(doc: dict[str, Any]) -> IsuppliesAuthority | None:
    cfg = doc.get("isupplies") or {}
    sub = cfg.get("subdomain")
    if not sub or not cfg.get("enabled", False):
        return None
    return IsuppliesAuthority(
        subdomain=sub,
        official_name=doc.get("official_name", sub),
        authority_id=str(doc["_id"]) if doc.get("_id") else None,
    )


def _run_safe_stats(stats: dict[str, Any]) -> dict[str, Any]:
    """Στατιστικά για το crawler_run ledger — ΜΟΝΟ BSON-serializable πεδία.

    Το bulk_upsert_tenders επιστρέφει ``changed_tenders`` με Pydantic
    αντικείμενα Tender — αν μπουν στο finish_run, η Mongo πετάει
    «cannot encode object» και ΣΚΑΕΙ ΟΛΟΣ ο crawl γύρος.
    """
    return {k: v for k, v in stats.items() if k != "changed_tenders"}


async def crawl_isupplies_authority(
    authority_doc: dict[str, Any],
    *,
    listing_kind: str = "active",
    max_pages: int | None = None,
) -> dict[str, Any]:
    """Crawl one iSupplies subdomain end-to-end and persist results."""
    auth = _authority_to_isupplies(authority_doc)
    if auth is None:
        return {
            "skipped": True,
            "reason": "no isupplies subdomain or disabled",
            "authority": authority_doc.get("official_name"),
        }
    try:
        tenders = await isupplies_list(
            auth, listing_kind=listing_kind, max_pages=max_pages
        )
    except _EXPECTED_CRAWL_ERRORS as e:
        logger.warning(
            "iSupplies crawl skipped [{}:{}] after retries: {}: {}",
            auth.subdomain,
            listing_kind,
            type(e).__name__,
            e,
        )
        await authority_repo.update_isupplies_status(
            ObjectId(authority_doc["_id"]), bump_failure=True
        )
        return {"error": str(e), "authority": auth.official_name}
    except Exception as e:
        logger.exception(
            "iSupplies crawl failed unexpectedly for {}: {}", auth.subdomain, e
        )
        await authority_repo.update_isupplies_status(
            ObjectId(authority_doc["_id"]), bump_failure=True
        )
        return {"error": str(e), "authority": auth.official_name}

    if not tenders:
        await authority_repo.update_isupplies_status(
            ObjectId(authority_doc["_id"]), last_scrape=True, reset_failures=True
        )
        return {
            "authority": auth.official_name,
            "discovered": 0,
            "indexed": 0,
        }

    stats = await tender_repo.bulk_upsert_tenders(tenders)
    changed_tenders = stats.get("changed_tenders") or []
    # 🧵 SYNC CPU (E5 embeddings!) σε THREAD — μη παγώνει το event loop!
    # (Το 6ωρο «κόλλημα» 12/10: sync index_tenders σε μεγάλο batch!)
    indexed = (await asyncio.to_thread(index_tenders, changed_tenders)
               if changed_tenders else 0)
    # ΧΩΡΙΣ inline enrichment: το crawl μένει γρήγορο (listing+match).
    # Το enrichment γίνεται από το enrich_details job σε batches — αλλιώς
    # κάθε authority με πολλά tenders κρατούσε λεπτά και ο κύκλος των 39
    # δεν ολοκληρωνόταν ποτέ (stale 42h!).
    # ΑΣΥΓΧΡΟΝΟ MATCHING: το crawl ΔΕΝ κάνει inline Chroma+rerank+AI gate
    # (115s/authority → ο κύκλος των 39 δεν ολοκληρωνόταν). Γράφουμε τα
    # changed tenders στην ουρά και το match_drain job τα επεξεργάζεται
    # ανεξάρτητα.
    from backend.core.crawler.pending_queue import enqueue_tenders
    from backend.db.mongo import get_db

    if changed_tenders:
        await enqueue_tenders(changed_tenders, op="match")
    await authority_repo.update_isupplies_status(
        ObjectId(authority_doc["_id"]), last_scrape=True, reset_failures=True
    )
    return {
        "authority": auth.official_name,
        "discovered": len(tenders),
        "indexed": indexed,
        "matches_persisted": 0,  # γίνεται async από το match_drain
        **_run_safe_stats(stats),
    }


def _select_authority_batch(
    docs: list[dict[str, Any]], start: int, budget: int,
) -> tuple[list[dict[str, Any]], int]:
    """Κυλιόμενη επιλογή authorities με wrap-around — κάθε run ένα budget,
    το επόμενο συνεχίζει από εκεί που έμεινε (ποτέ 30' starvation)."""
    if not docs:
        return [], 0
    start = start % len(docs)
    if budget >= len(docs):
        return list(docs), 0
    ring = docs + docs
    batch = ring[start:start + budget]
    return batch, (start + len(batch)) % len(docs)


async def crawl_all_isupplies(
    *, listing_kind: str = "active", max_pages: int | None = None, trigger: str = "manual"
) -> list[dict[str, Any]]:
    """Budgeted crawl across authorities with iSupplies enabled.

    Scheduler runs επεξεργάζονται έως ``crawler_isupplies_authorities_per_run``
    authorities (cursor στο sync state, wrap-around) — αλλιώς ένα run έτρωγε
    30' και έσκαγε στο timeout κάθε φορά. Τα manual runs κάνουν πλήρη σάρωση.
    """
    run_id = await crawler_run_repo.start_run(
        source="isupplies",
        trigger=trigger,
        params={"listing_kind": listing_kind, "max_pages": max_pages},
    )
    settings = get_settings()
    try:
        docs = await authority_repo.list_authorities(
            active_only=True, has_isupplies=True, limit=500
        )
        discovery_stats: dict[str, Any] | None = None
        if not docs:
            logger.info(
                "crawl_all_isupplies: no iSupplies authorities enabled; running seed discovery first"
            )
            discovery_stats = await discover_isupplies(persist=True)
            docs = await authority_repo.list_authorities(
                active_only=True, has_isupplies=True, limit=500
            )
            if not docs:
                logger.warning("crawl_all_isupplies: discovery found no enabled iSupplies authorities")
                await crawler_run_repo.finish_run(
                    run_id,
                    stats={
                        "discovered": 0,
                        "indexed": 0,
                        "matches_persisted": 0,
                        "authorities": 0,
                        "listing_kind": listing_kind,
                        "bootstrap_discovery": discovery_stats,
                    },
                )
                return []

        docs.sort(key=lambda d: str(d.get("_id")))
        state = await kimdis_repo.get_sync_state("isupplies", listing_kind) or {}
        if trigger == "manual":
            batch, next_index = list(docs), 0
            sem = asyncio.Semaphore(settings.crawler_max_concurrent)

            async def _bounded(doc: dict[str, Any]) -> dict[str, Any]:
                async with sem:
                    return await crawl_isupplies_authority(
                        doc, listing_kind=listing_kind, max_pages=max_pages
                    )

            results = await asyncio.gather(*[_bounded(d) for d in batch])
        else:
            # BOUNDED PARALLEL με deadline budget: 2 authorities ταυτόχρονα
            # (ο server κόβει σε περισσότερα) + progressive checkpoint ανά
            # authority. Έτσι ο κύκλος των 39 ολοκληρώνεται σε ~2 runs αντί 7.
            start = int(state.get("next_index") or 0) % max(1, len(docs))
            batch, _ = _select_authority_batch(
                docs, start,
                max(1, int(settings.crawler_isupplies_authorities_per_run)),
            )
            results = []
            deadline = time.monotonic() + max(
                60, int(settings.crawler_isupplies_run_budget_sec))
            concurrency = max(1, int(getattr(
                settings, "crawler_isupplies_concurrency", 2)))
            sem = asyncio.Semaphore(concurrency)
            done = 0
            lock = asyncio.Lock()

            async def _bounded_deadline(doc: dict[str, Any]) -> dict | None:
                nonlocal done
                async with sem:
                    if done and time.monotonic() >= deadline:
                        return None
                    r = await crawl_isupplies_authority(
                        doc, listing_kind=listing_kind, max_pages=max_pages
                    )
                    async with lock:
                        done += 1
                        # 💾 PROGRESSIVE CHECKPOINT: αν το run κοπεί
                        # (deploy/restart), ο cursor προχωρά ήδη.
                        if trigger != "manual":
                            try:
                                await kimdis_repo.set_sync_state(
                                    "isupplies", listing_kind,
                                    {"next_index": (start + done)
                                     % max(1, len(docs)),
                                     "last_run": datetime.now(
                                         timezone.utc).isoformat(),
                                     "authorities_total": len(docs)})
                            except Exception:  # noqa: BLE001
                                pass
                    return r

            outcomes = await asyncio.gather(
                *[_bounded_deadline(d) for d in batch])
            results = [r for r in outcomes if r is not None]
            processed = len(results)
            batch = batch[:processed]
            next_index = (start + processed) % max(1, len(docs))
        total_discovered = sum(int(r.get("discovered", 0)) for r in results)
        total_indexed = sum(int(r.get("indexed", 0)) for r in results)
        total_matches = sum(int(r.get("matches_persisted", 0)) for r in results)
        errors = sum(1 for r in results if r.get("error"))
        await crawler_run_repo.finish_run(
            run_id,
            stats={
                "discovered": total_discovered,
                "indexed": total_indexed,
                "matches_persisted": total_matches,
                "authorities": len(batch),
                "authorities_total": len(docs),
                "next_index": next_index,
                "errors": errors,
                "listing_kind": listing_kind,
                "bootstrap_discovery": discovery_stats,
            },
        )
        if trigger != "manual":
            await kimdis_repo.set_sync_state("isupplies", listing_kind, {
                "next_index": next_index,
                "last_run": datetime.now(timezone.utc).isoformat(),
                "authorities_total": len(docs),
                "last_run_authorities": len(batch),
            })
        logger.info(
            "iSupplies sweep [{}] over {}/{} authorities → {} tenders (next_index={})",
            listing_kind, len(batch), len(docs), total_discovered, next_index,
        )
        return results
    except Exception as exc:
        await crawler_run_repo.finish_run(run_id, error=f"{type(exc).__name__}: {exc}")
        raise


# ── Detail enrichment ───────────────────────────────────────────────────────
async def enrich_pending_details(*, batch_size: int = 25) -> dict[str, int]:
    """Fetch detail pages for tenders we have only seen on the listing."""
    older_than = datetime.now(timezone.utc) - timedelta(days=7)
    candidates = await tender_repo.find_stale_undetailed(
        limit=batch_size, older_than=older_than
    )
    if not candidates:
        return {"checked": 0, "updated": 0}

    # Build the work list — only iSupplies tenders carrying a competition id.
    work: list[tuple[dict, IsuppliesAuthority, str]] = []
    for doc in candidates:
        if doc.get("source") != "isupplies":
            continue
        sub = doc.get("authority_subdomain")
        if not sub:
            continue
        # competition id is stored in extra_metadata.competition_id
        cid = (doc.get("extra_metadata") or {}).get("competition_id")
        if not cid:
            continue
        auth = IsuppliesAuthority(
            subdomain=sub,
            official_name=doc.get("authority_name", sub),
            authority_id=str(doc.get("authority_id")) if doc.get("authority_id") else None,
        )
        work.append((doc, auth, str(cid)))

    if not work:
        return {"checked": len(candidates), "updated": 0}

    # Detail fetches are network-bound (~2s each) — run them in parallel.
    concurrency = max(1, int(get_settings().enrichment_detail_concurrency))
    sem = asyncio.Semaphore(concurrency)

    async def _fetch(
        doc: dict, auth: IsuppliesAuthority, cid: str
    ) -> tuple[dict, dict | None]:
        async with sem:
            try:
                return doc, await fetch_detail(auth, cid)
            except Exception as e:
                logger.warning("detail fetch failed [{}/{}]: {}", auth.subdomain, cid, e)
                await tender_repo.increment_failure(doc["source"], doc["source_id"])
                return doc, None

    fetched = await asyncio.gather(*(_fetch(doc, auth, cid) for doc, auth, cid in work))

    # Apply DB writes / indexing / re-match serially — Chroma writes are not
    # safe to run concurrently, and the gain there is negligible vs the fetch.
    updated = 0
    for doc, detail in fetched:
        if not detail:
            continue
        await tender_repo.apply_detail_update(doc["source"], doc["source_id"], detail)
        # Re-index with fresh fields
        merged = Tender.model_validate(
            {**doc, **{k: v for k, v in detail.items() if k != "extra_metadata"}}
        )
        merged = merge_detail_into_tender(merged, detail)
        merged.id = doc.get("_id")
        # 🧵 SYNC CPU σε thread — μη παγώνει το loop!
        await asyncio.to_thread(index_tenders, [merged])
        # Re-run matcher with the freshly enriched description
        await match_tenders([merged])
        updated += 1
    return {"checked": len(candidates), "updated": updated}


# ── Budgeted index/match (progressive, ποτέ 30' runs) ───────────────────────
async def _index_and_match_changed(
    changed_tenders: list[Tender], *, drain_sec: float | None = None,
    enqueue_match: bool = True,
) -> dict[str, Any]:
    """Τα changed tenders μπαίνουν σε ουρά και επεξεργάζονται με budget.

    Φάση 1 (crawl): inline drain με ΜΙΚΡΟ budget (crawler_inline_drain_sec) —
    το crawl κλείνει πάντα γρήγορα. Φάση 2: ο ``pending_drain`` scheduler job
    ξεφορτώνει την υπόλοιπη ουρά με checkpoint ανά slice, restart-safe.
    Επιστρέφει {indexed, matches_persisted, pending_remaining}."""
    from backend.core.crawler.pending_queue import drain_pending, enqueue_tenders

    if changed_tenders and enqueue_match:
        await enqueue_tenders(changed_tenders, op="match")
    # Dedicated matcher worker owns the drain. If the crawler drains here too,
    # it claims rows and competes with the matcher, leaving the queue stuck.
    if getattr(get_settings(), "matcher_worker_enabled", False):
        from backend.core.crawler.pending_queue import pending_count
        return {
            "indexed": 0,
            "matches_persisted": 0,
            "pending_remaining": await pending_count(),
        }
    sec = (drain_sec if drain_sec is not None
           else get_settings().crawler_inline_drain_sec)
    drained = await drain_pending(deadline_sec=sec, lease_key="crawler_pending")
    return {
        "indexed": drained["indexed"],
        "matches_persisted": drained["matches_persisted"],
        "pending_remaining": drained["remaining"],
    }


# ── Diavgeia (national transparency programme) ──────────────────────────────
async def crawl_diavgeia_window(
    *,
    days: int = 1,
    fetch_details: bool = True,
    detail_concurrency: int = 8,
    max_details: int | None = None,
    trigger: str = "manual",
) -> dict[str, Any]:
    """Crawl every procurement notice published in Διαύγεια over the last
    ``days`` days and persist + index them.

    This is the *national* feed: it covers every contracting authority bound
    by Law 3861/2010 (essentially the whole Greek public sector ~5,400
    organisations) and uses the ΑΔΑ as a stable, universal identifier.
    """
    run_id = await crawler_run_repo.start_run(
        source="diavgeia",
        trigger=trigger,
        params={
            "days": days,
            "fetch_details": fetch_details,
            "detail_concurrency": detail_concurrency,
        },
    )
    settings = get_settings()
    try:
        tenders = await diavgeia_crawl(
            days=days,
            fetch_details=fetch_details,
            detail_concurrency=detail_concurrency,
            max_details=(max_details if max_details is not None
                         else settings.crawler_diavgeia_detail_budget),
        )
        if not tenders:
            logger.info("Diavgeia sweep: 0 tenders")
            pipe = {"indexed": 0, "matches_persisted": 0, "pending_remaining": 0}
            result = {"discovered": 0, **pipe, "days": days}
            await crawler_run_repo.finish_run(run_id, stats=result)
            return result

        stats = await tender_repo.bulk_upsert_tenders(tenders)
        changed_tenders = stats.get("changed_tenders") or []
        # Diavgeia is the transparency/ADA ledger of administrative decisions.
        # Its role is graph/evidence/contract lifecycle, not catalog matching.
        # Keep every act in Mongo; never enqueue it as a CPV tender.
        pipe = {"indexed": 0, "matches_persisted": 0, "pending_remaining": 0}
        result = {
            "discovered": len(tenders),
            "graph_only": len(changed_tenders),
            "days": days,
            **_run_safe_stats(stats),
            **pipe,
        }
        await crawler_run_repo.finish_run(run_id, stats=result)
        logger.info(
            "Diavgeia sweep: discovered={} indexed={} matches={}",
            len(tenders), pipe["indexed"], pipe["matches_persisted"],
        )
        return result
    except Exception as exc:
        await crawler_run_repo.finish_run(run_id, error=f"{type(exc).__name__}: {exc}")
        raise


# ── KIMDIS / ESIDIS public procurement registry ────────────────────────────
async def crawl_kimdis_window(
    *,
    days: int = 1,
    max_records: int | None = None,
    max_pages: int | None = None,
    fetch_details: bool = False,
    trigger: str = "manual",
) -> dict[str, Any]:
    """Crawl public KIMDIS notices and persist + index them."""
    settings = get_settings()
    max_records = max_records or settings.crawler_kimdis_max_records
    max_pages = max_pages or max(1, (max_records + 49) // 50)
    run_id = await crawler_run_repo.start_run(
        source="kimdis",
        trigger=trigger,
        params={
            "days": days,
            "max_records": max_records,
            "max_pages": max_pages,
            "fetch_details": fetch_details,
        },
    )
    try:
        tenders = await crawl_kimdis_notices(
            days=days,
            max_records=max_records,
            max_pages=max_pages,
            fetch_details=fetch_details,
            detail_limit=max_records if fetch_details else 0,
        )
        if not tenders:
            logger.info("KIMDIS sweep: 0 tenders")
            pipe = await _index_and_match_changed([])
            result = {"discovered": 0, **pipe, "days": days}
            await crawler_run_repo.finish_run(run_id, stats=result)
            return result

        stats = await tender_repo.bulk_upsert_tenders(tenders)
        changed_tenders = stats.get("changed_tenders") or []
        pipe = await _index_and_match_changed(changed_tenders)
        result = {
            "discovered": len(tenders),
            "days": days,
            **_run_safe_stats(stats),
            **pipe,
        }
        await crawler_run_repo.finish_run(run_id, stats=result)
        logger.info(
            "KIMDIS sweep: discovered={} indexed={} matches={}",
            len(tenders), pipe["indexed"], pipe["matches_persisted"],
        )
        return result
    except Exception as exc:
        await crawler_run_repo.finish_run(run_id, error=f"{type(exc).__name__}: {exc}")
        raise


async def crawl_eshdis_window(
    *,
    days: int = 1,
    max_records: int | None = None,
    trigger: str = "manual",
) -> dict[str, Any]:
    """Crawl public ESIDIS electronic tenders derived from KIMDIS details."""
    settings = get_settings()
    max_records = max_records or settings.crawler_eshdis_max_records
    run_id = await crawler_run_repo.start_run(
        source="eshdis",
        trigger=trigger,
        params={"days": days, "max_records": max_records},
    )
    try:
        tenders = await eshdis_crawl(days=days, max_records=max_records)
        if not tenders:
            logger.info("ESIDIS sweep: 0 public electronic tenders")
            pipe = await _index_and_match_changed([])
            result = {"discovered": 0, **pipe, "days": days}
            await crawler_run_repo.finish_run(run_id, stats=result)
            return result

        stats = await tender_repo.bulk_upsert_tenders(tenders)
        changed_tenders = stats.get("changed_tenders") or []
        pipe = await _index_and_match_changed(changed_tenders)
        result = {
            "discovered": len(tenders),
            "days": days,
            **_run_safe_stats(stats),
            **pipe,
        }
        await crawler_run_repo.finish_run(run_id, stats=result)
        logger.info(
            "ESIDIS sweep: discovered={} indexed={} matches={}",
            len(tenders), pipe["indexed"], pipe["matches_persisted"],
        )
        return result
    except Exception as exc:
        await crawler_run_repo.finish_run(run_id, error=f"{type(exc).__name__}: {exc}")
        raise
