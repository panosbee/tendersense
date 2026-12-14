"""ΚΗΜΔΗΣ Open Data sync — καθημερινό incremental + resumable backfill.

Page-level sync: κάθε σελίδα fetch→normalize→upsert γίνεται ανεξάρτητα,
και η πρόοδος αποθηκεύεται μέσω του on_progress callback. Αν η σύνδεση
πέσει στη σελίδα 137, το επόμενο run συνεχίζει από τη σελίδα 137 —
τίποτα δεν χάνεται και τίποτα δεν ξανακατεβαίνει.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from loguru import logger

from backend.config import get_settings
from backend.core.crawler import kimdis_opendata as api
from backend.db.mongo import get_db
from backend.db.repositories import kimdis_repo

_AUCTION_MAX_PAGES = 30  # τα auctions είναι αργά — μόνο πρόσφατα
_DEFAULT_MAX_PAGES = 2000


ProgressCb = Callable[[str, int, int, dict[str, Any]], Awaitable[None]]


async def sync_window(
    *,
    date_from: date,
    date_to: date,
    kinds: tuple[str, ...] = ("contract", "payment", "auction"),
    contract_type: str | None = None,
    start_page: int = 0,
    on_progress: ProgressCb | None = None,
) -> dict[str, Any]:
    """Fetch + normalize + upsert one date window, page by page (resumable)."""
    stats: dict[str, Any] = {
        "window_from": date_from.isoformat(),
        "window_to": date_to.isoformat(),
    }
    for kind in kinds:
        df, dt = api._date_window(date_from, date_to)
        body: dict[str, Any] = {"dateFrom": df, "dateTo": dt}
        if contract_type and kind in ("contract", "auction"):
            body["contractType"] = contract_type
        timeout = api._TIMEOUT_AUCTION if kind == "auction" else None
        max_pages = _AUCTION_MAX_PAGES if kind == "auction" else _DEFAULT_MAX_PAGES

        kind_stats: dict[str, Any] = {
            "fetched": 0, "inserted": 0, "updated": 0, "pages": 0,
        }
        page = start_page
        while page < max_pages:
            try:
                data = await api.search_kind(kind, body, page=page, timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                logger.exception(
                    "kimdis opendata {}/{} failed (window {}..{}): {}",
                    kind, page, df, dt, exc,
                )
                if page == 0:
                    stats[f"{kind}_error"] = str(exc)
                else:
                    kind_stats["last_failed_page"] = page
                    kind_stats["resume_page"] = page
                break
            content = data.get("content") or []
            if kind == "contract":
                docs = [api.normalize_contract(r) for r in content]
                res = await kimdis_repo.upsert_contracts(docs)
            elif kind == "payment":
                docs = [api.normalize_payment(r) for r in content]
                res = await kimdis_repo.upsert_payments(docs)
            else:
                docs = [api.normalize_auction(r) for r in content]
                res = await kimdis_repo.upsert_auctions(docs)
            kind_stats["fetched"] += len(content)
            kind_stats["inserted"] += res.get("inserted", 0)
            kind_stats["updated"] += res.get("updated", 0)
            kind_stats["pages"] += 1
            total_pages = int(data.get("totalPages") or 0)
            if on_progress:
                try:
                    await on_progress(kind, page, total_pages, kind_stats)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("kimdis sync progress callback failed: {}", exc)
            if page >= total_pages - 1:
                break
            page += 1
        stats[kind] = kind_stats
        logger.info(
            "kimdis opendata {} window {}..{}: fetched={} inserted={} updated={} pages={}",
            kind, df, dt,
            kind_stats["fetched"], kind_stats["inserted"],
            kind_stats["updated"], kind_stats["pages"],
        )
    return stats


async def sync_recent() -> dict[str, Any]:
    """Daily incremental sync (scheduler job)."""
    settings = get_settings()
    today = datetime.now(timezone.utc).date()
    date_from = today - timedelta(days=settings.kimdis_opendata_window_days)
    state = await kimdis_repo.get_sync_state("incremental", "daily")
    if state:
        last = state.get("last_window_to")
        if last:
            try:
                date_from = date.fromisoformat(last) - timedelta(days=1)
            except ValueError:
                pass
    stats = await sync_window(date_from=date_from, date_to=today)
    await kimdis_repo.set_sync_state("incremental", "daily", {
        "last_window_to": today.isoformat(),
        "last_stats": stats,
    })
    return stats


async def _notices_to_tenders(docs: list[dict[str, Any]]) -> int:
    """Μετατροπή ενεργών notices σε Tender docs — ΤΟ POOL ΤΟΥ MATCHER.

    Χωρίς αυτό το βήμα, οι 5.000+ ενεργοί διαγωνισμοί (ΕΣΗΔΗΣ κλπ) μένουν
    στη συλλογή kimdis_notices και το matching δεν τους βλέπει ΠΟΤΕ —
    τρέχει μόνο πάνω σε ό,τι φέρνουν οι άλλοι crawlers.
    """
    from backend.db.repositories.tender_repo import bulk_upsert_tenders
    from backend.models.tender import Tender, TenderItem

    def _val(x: Any) -> str | None:
        """Τα kv πεδία αποθηκεύονται άλλοτε σαν dict {key,value} και
        άλλοτε σαν λίστα [key, value] (Mongo αποθήκευση tuple)."""
        if isinstance(x, dict):
            return x.get("value")
        if isinstance(x, (list, tuple)) and len(x) >= 2:
            return x[1]
        return None

    now = datetime.now(timezone.utc)
    cancelled: list[str] = []
    tenders: list[Tender] = []
    for n in docs:
        adam = n.get("adam")
        if not adam:
            continue
        if n.get("cancelled") or n.get("is_amendment"):
            # Ακύρωση/τροποποίηση ΜΕΤΑ την αρχική εισαγωγή: το ήδη-υπάρχον
            # tender πρέπει να σημειωθεί cancelled — αλλιώς μένει «active»
            # phantom στο pool (λάθος deadlines/reminders/coverage).
            cancelled.append(adam)
            continue
        deadline = n.get("final_submission_date")
        if deadline is not None and deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        platform_value = _val(n.get("digital_platform")) or ""
        objects = n.get("objects") or []
        cpv_codes = sorted({c for o in objects for c in (o.get("cpvs") or [])})
        description = " ".join(
            (o.get("short_description") or "") for o in objects
        ).strip()[:4000]
        value = n.get("total_cost_without_vat") or n.get("budget")
        tenders.append(Tender(
            source="kimdis",
            source_id=adam,
            authority_name=n.get("organization_name") or "Άγνωστος φορέας",
            title=(n.get("title") or "").strip()[:300] or adam,
            description=description,
            cpv_codes=cpv_codes,
            items=[
                TenderItem(
                    description=(o.get("short_description") or "").strip()[:300],
                    quantity=o.get("quantity"),
                    unit=o.get("unit"),
                    cpv_codes=o.get("cpvs") or [],
                )
                for o in objects[:30]
            ],
            status="active" if (deadline is None or deadline >= now) else "completed",
            estimated_value_eur=float(value) if value else None,
            published_at=n.get("submission_date") or n.get("published_date"),
            deadline=deadline,
            url=n.get("bidding_website") or None,
            extra_metadata={
                "kimdis_adam": adam,
                "systemic_numbers": n.get("systemic_numbers") or [],
                "digital_platform": platform_value,
                "conducting_proceedings": _val(n.get("conducting_proceedings")),
                "type_of_procedure": _val(n.get("type_of_procedure")),
                "notice_type": _val(n.get("notice_type")),
                "contract_type": _val(n.get("contract_type")),
            },
        ))
    if not tenders and not cancelled:
        return 0
    db = get_db()
    if cancelled:
        # Mongo status update αρκεί: ο matcher skip-άρει cancelled/duplicate
        # tenders από το Mongo πριν το gate. (Το Qdrant payload μένει —
        # το update του wrapper κάνει overwrite, δεν το αγγίζουμε εδώ.)
        res = await db.tenders.update_many(
            {
                "source": "kimdis",
                "source_id": {"$in": cancelled},
                "status": {"$ne": "cancelled"},
            },
            {"$set": {"status": "cancelled", "updated_at": now}},
        )
        if res.modified_count:
            logger.info(
                "kimdis notices→tenders: marked {} tenders cancelled (ακυρώσεις/τροποποιήσεις)",
                res.modified_count,
            )
    if not tenders:
        return 0
    stats = await bulk_upsert_tenders(tenders)
    # ΧΩΡΙΣ indexing ο matcher ΔΕΝ τα βλέπει — αλλά το embedding χιλιάδων
    # notices μπλοκάρει το heavy lane. Μπαίνουν στην bounded ουρά (op=index)
    # και τα επεξεργάζονται τα επόμενα sweeps προοδευτικά.
    from backend.core.crawler.pending_queue import enqueue_tenders

    # Active KIMDIS notices are not just search documents: they are the
    # procurement pool the matcher must judge. Queue the full index+match path.
    queued = await enqueue_tenders(tenders, op="match")
    logger.info(
        "kimdis notices→tenders: synced={} queued_for_match={}",
        len(tenders), queued,
    )
    return stats.get("inserted", 0) + stats.get("updated", 0)


async def sync_active_notices() -> dict[str, Any]:
    """Ενεργές προκηρύξεις (deadline σήμερα → +1 έτος) — Η ΚΑΛΥΨΗ ΕΣΗΔΗΣ.

    Τρέχει κάθε 15 λεπτά. Το API ενημερώνεται ανά 24h — το συχνό τρέξιμο
    πιάνει τις αλλαγές (ματαιώσεις, παρατάσεις, νέες δημοσιεύσεις) μόλις
    εμφανιστούν, με upsert ανά ΑΔΑΜ (δεν διπλασιάζει ποτέ).
    """
    today = datetime.now(timezone.utc).date()
    final_to = today + timedelta(days=179)  # API όριο 180 ημερών στο finalDate
    raw_notices = await api.fetch_active_notices(
        final_date_from=today,
        final_date_to=final_to,
    )
    docs = [api.normalize_notice(r) for r in raw_notices]
    # Τροποποιητικές πράξεις ΔΕΝ είναι νέοι διαγωνισμοί — τις κρατάμε στο
    # DB (για αναφορά) αλλά με σημαία, το UI φιλτράρει.
    res = await kimdis_repo.upsert_notices(docs)
    # Οι ενεργοί διαγωνισμοί μπαίνουν και στο tender pool του matcher —
    # ΜΟΝΟ όσα άλλαξαν (inserted/updated), όχι ξανά και τα 5.000 κάθε 15'.
    changed_adams = set(res.get("changed_adams") or [])
    changed_docs = [d for d in docs if d.get("adam") in changed_adams]
    tenders_synced = await _notices_to_tenders(changed_docs)
    stats = {
        "fetched": len(docs),
        "inserted": res.get("inserted", 0),
        "updated": res.get("updated", 0),
        "tenders_synced": tenders_synced,
        "window": f"{today.isoformat()}..{final_to.isoformat()}",
    }
    await kimdis_repo.set_sync_state("incremental", "active_notices", {
        "last_run": datetime.now(timezone.utc).isoformat(),
        "last_stats": stats,
    })
    logger.info(
        "kimdis active notices: fetched={} inserted={} updated={}",
        stats["fetched"], stats["inserted"], stats["updated"],
    )
    return stats
