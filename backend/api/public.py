"""Δημόσιο coverage endpoint — live αριθμοί ανά πηγή (Φάση GEO).

Η σελίδα /data-coverage είναι server-rendered πάνω σε αυτά τα νούμερα —
με cache λίγων λεπτών για να μην μετράμε σε κάθε crawl.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request, Response

from backend.db.mongo import get_db

router = APIRouter(prefix="/api/public", tags=["public"])
_csp_log = logging.getLogger("tendersense.csp")


@router.get("/sectors")
async def sectors() -> dict:
    """Sector playbooks: CPV defaults, onboarding questions, gate examples."""
    from dataclasses import asdict

    from backend.core.sectors.playbooks import all_playbooks

    return {"items": [asdict(p) for p in all_playbooks()]}


@router.post("/csp-report", include_in_schema=False)
async def csp_report(request: Request) -> Response:
    """Collect CSP report-only violations (public, no body echo in UI)."""
    try:
        raw = await request.body()
    except Exception:  # noqa: BLE001
        raw = b""
    _csp_log.warning("csp-report: %s", raw[:2000].decode("utf-8", "replace"))
    return Response(status_code=204)

_CACHE: dict[str, Any] = {"at": 0.0, "data": {}}
_CACHE_TTL = 300.0  # 5 λεπτά


async def get_coverage_stats() -> dict[str, Any]:
    now = time.monotonic()
    if _CACHE["data"] and now - _CACHE["at"] < _CACHE_TTL:
        return _CACHE["data"]

    db = get_db()
    counts = {
        "tenders": await db["tenders"].count_documents({}),
        "projects": await db["projects"].count_documents({}),
        "kimdis_payments": await db["kimdis_payments"].count_documents({}),
        "kimdis_contracts": await db["kimdis_contracts"].count_documents({}),
        "kimdis_notices": await db["kimdis_notices"].count_documents({}),
        "kimdis_auctions": await db["kimdis_auctions"].count_documents({}),
        "ted_notices": await db["ted_notices"].count_documents({}),
        "deliberations": await db["deliberations"].count_documents({}),
        "awards": await db["awards"].count_documents({}),
        "cpv_codes": await db["cpv_codes"].count_documents({}),
        "pre_tender_signals": await db["pre_tender_signals"].count_documents({}),
        "contract_expiries": await db["bi_contract_expiries"].count_documents({}),
        "contracting_authorities": await db["contracting_authorities"].count_documents({}),
        "event_ledger": await db["events"].count_documents({}),
        # FundSense (ιδιόκτητο corpus)
        "fs_opportunities": await db["fs_opportunities"].count_documents({}),
        "fs_opportunities_open": await db["fs_opportunities"].count_documents(
            {"call_status": "open"}),
        "fs_funded_projects": await db["fs_funded_projects"].count_documents({}),
        # Έξυπνος γράφος αγοράς + ΧΑΑ (για το landing — «δεν είναι SaaS»)
        "market_companies": await db["market_companies"].count_documents({}),
        "market_edges": await db["market_graph_edges"].count_documents({}),
        "market_quotes": await db["market_quotes"].count_documents({}),
    }
    agg = [r async for r in db["fs_funded_projects"].aggregate([
        {"$group": {"_id": None, "total": {"$sum": "$ec_contribution_eur"}}}])]
    counts["fs_funded_ec_eur"] = round(
        float((agg[0]["total"] if agg else 0) or 0), 2)
    last = await db["projects"].find_one({}, sort=[("last_seen", -1)])
    last_seen = None
    if last and isinstance(last.get("last_seen"), datetime):
        last_seen = last["last_seen"].isoformat()

    fundsense_sources = []
    async for run in db["fs_ingest_runs"].aggregate([
            {"$sort": {"started_at": -1}},
            {"$group": {"_id": "$source",
                        "status": {"$first": "$status"},
                        "finished_at": {"$first": "$finished_at"},
                        "stats": {"$first": "$stats"}}}]):
        finished = run.get("finished_at")
        age_hours = None
        if isinstance(finished, datetime):
            if finished.tzinfo is None:
                finished = finished.replace(tzinfo=timezone.utc)
            age_hours = round(
                (datetime.now(timezone.utc) - finished).total_seconds() / 3600,
                1)
        stats = run.get("stats") or {}
        fundsense_sources.append({
            "key": run.get("_id"),
            "status": run.get("status"),
            "last_run_at": finished.isoformat() if finished else None,
            "age_hours": age_hours,
            "items": int(stats.get("inserted", 0)) + int(
                stats.get("updated", 0)) + int(stats.get("unchanged", 0)),
        })
    fundsense_sources.sort(key=lambda row: str(row.get("key")))

    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "last_project_seen_at": last_seen,
        "counts": counts,
        "fundsense_freshness": fundsense_sources,
        "sources": [
            {
                "key": "kimdis",
                "label": "ΚΗΜΔΗΣ — Κεντρικό Ηλεκτρονικό Μητρώο Δημοσίων Συμβάσεων",
                "url": "https://www.eprocurement.gov.gr",
                "license": "Open Data, CC BY 4.0",
                "cycle": "πλήρης ημερήσιος κύκλος + διαφορικός έλεγχος",
                "what": "πληρωμές, συμβάσεις, προκηρύξεις, πλειστηριασμοί",
            },
            {
                "key": "diavgeia",
                "label": "ΔΙΑΥΓΕΙΑ — Πρόγραμμα Διαφάνειας",
                "url": "https://diavgeia.gov.gr",
                "license": "δημόσια διαθέσιμα δεδομένα (API οργανισμών)",
                "cycle": "ημερήσιος κύκλος ανά ΑΦΜ φορέα",
                "what": "αποφάσεις ανάληψης υποχρέωσης, τροποποιήσεις, κατακυρώσεις",
            },
            {
                "key": "eshdis",
                "label": "ΕΣΗΔΗΣ — Εθνικό Σύστημα Ηλεκτρονικών Δημοσίων Συμβάσεων",
                "url": "https://nepps.eprocurement.gov.gr",
                "license": "δημόσια διαθέσιμα δεδομένα",
                "cycle": "τακτικός κύκλος εντός της ημέρας",
                "what": "προκηρύξεις, διακηρύξεις, προθεσμίες",
            },
            {
                "key": "ted",
                "label": "TED — Tenders Electronic Daily (ΕΕ)",
                "url": "https://ted.europa.eu",
                "license": "ανοιχτά δεδομένα ΕΕ",
                "cycle": "ημερήσιος κύκλος",
                "what": "ευρωπαϊκές προκηρύξεις άνω των ορίων",
            },
        ],
        "definitions": {
            "identifier": "Ο μοναδικός κωδικός ταυτότητας ενός έργου — συνδέει όλες τις εμφανίσεις του ίδιου έργου (ΑΔΑΜ, ΑΔΑ, ΕΣΗΔΗΣ ID, ΤΙΤΛΟΣ) σε ΜΙΑ οντότητα του Project Graph.",
            "project": "Μία οντότητα του Project Graph: ένα έργο/αντικείμενο προμήθειας με ενωμένο ιστορικό (χρηματοδότηση → προκήρυξη → σύμβαση → πληρωμές) από πολλές πηγές.",
            "payment_record": "Μία καταχώριση πληρωμής του ΚΗΜΔΗΣ — όχι μία πληρωμή του δημοσίου: το ίδιο εντάλματος μπορεί να εμφανίζεται ανά ανάδοχο/αντικείμενο.",
            "contract": "Μία σύμβαση όπως καταχωρήθηκε στο ΚΗΜΔΗΣ (ΑΔΑΜ) — η τρέχουσα και οι τροποποιήσεις της.",
            "tender": "Μία προκήρυξη/διακήρυξη από ΕΣΗΔΗΣ/ΚΗΜΔΗΣ/TED/iSupplies — η πρώτη ύλη πριν τη σύνδεση σε έργα.",
        },
        "graph": {
            "refresh_minutes": 30,
            "note": "Ο Project Graph (η σύνδεση tenders→projects) ανανεώνεται κάθε 30 λεπτά· οι πηγές σε ημερήσιο πλήρη κύκλο.",
        },
        "limitations": [
            "Οι πληρωμές ΚΗΜΔΗΣ δεν είναι το σύνολο των δημόσιων δαπανών — καλύπτουν ό,τι καταχωρείται στο μητρώο.",
            "Η σύνδεση έργων (Project Graph) είναι στατιστική αντιστοίχιση· περιπτώσεις αμφιβολίας επισημαίνονται και ΔΕΝ δηλώνονται ως βέβαιες.",
            "Οι προβλέψεις (επαναπροκήρυξη, προϋπολογισμός) είναι εκτιμήσεις πάνω σε ιστορικά δεδομένα — πάντα με εύρος και όχι ως γεγονός.",
            "Πηγές που αλλάζουν δομή ή καθυστερούν μπορεί να δημιουργήσουν προσωρινά κενά — παρακολουθούνται και σημειώνονται.",
        ],
    }
    _CACHE["data"] = data
    _CACHE["at"] = now
    return data


@router.get("/data-coverage")
async def public_data_coverage():
    """Live κάλυψη δεδομένων — δημόσιο, για μηχανές και ανθρώπους."""
    return await get_coverage_stats()


@router.get("/stats")
async def public_stats():
    """Compact, live νούμερα για το landing (ίδια cache με το coverage).

    Μόνο μετρήσεις — κανένα δεδομένο χρήστη/πελάτη.
    """
    coverage = await get_coverage_stats()
    c = coverage["counts"]

    def _num(v: Any) -> Any:
        return v

    return {
        "generated_at": coverage["generated_at"],
        "items": [
            {"key": "tenders", "label": "Διαγωνισμοί (ΕΣΗΔΗΣ/ΚΗΜΔΗΣ/TED/iSupplies)",
             "value": _num(c.get("tenders", 0))},
            {"key": "contracts", "label": "Συμβάσεις ΚΗΜΔΗΣ",
             "value": _num(c.get("kimdis_contracts", 0))},
            {"key": "payments", "label": "Εγγραφές πληρωμών",
             "value": _num(c.get("kimdis_payments", 0))},
            {"key": "awards", "label": "Αποφάσεις Διαύγειας (αναθέσεις)",
             "value": _num(c.get("awards", 0))},
            {"key": "authorities", "label": "Φορείς με προφίλ",
             "value": _num(c.get("contracting_authorities", 0))},
            {"key": "projects", "label": "Έργα στο Project Graph",
             "value": _num(c.get("projects", 0))},
            {"key": "ledger", "label": "Καταγραφές audit ledger",
             "value": _num(c.get("event_ledger", 0))},
            {"key": "fs_opportunities", "label": "FundSense — ευκαιρίες χρηματοδότησης",
             "value": _num(c.get("fs_opportunities", 0))},
            {"key": "fs_funded", "label": "FundSense — χρηματοδοτημένα έργα ΕΕ",
             "value": _num(c.get("fs_funded_projects", 0))},
            {"key": "fs_funded_ec", "label": "Συνεισφορά ΕΕ (δείγμα, €)",
             "value": _num(c.get("fs_funded_ec_eur", 0))},
            {"key": "market_companies", "label": "Εταιρείες στον γράφο αγοράς",
             "value": _num(c.get("market_companies", 0))},
            {"key": "market_edges", "label": "Σχέσεις γράφου (αναθέσεις/κοινοπραξίες)",
             "value": _num(c.get("market_edges", 0))},
            {"key": "market_quotes", "label": "Εισηγμένες ΧΑΑ με τιμές",
             "value": _num(c.get("market_quotes", 0))},
        ],
        "sources_note": "ΚΗΜΔΗΣ · ΔΙΑΥΓΕΙΑ · ΕΣΗΔΗΣ · TED · EU Funding & Tenders · CORDIS · ΕΛΙΔΕΚ",
    }


@router.get("/model-governance")
async def public_model_governance() -> dict[str, Any]:
    """🧪 Model Governance — aggregate report (public, χωρίς org/company data)."""
    from datetime import datetime, timezone

    from backend.core.investsense import model_governance as mg

    db = get_db()
    preds = [p async for p in db["invest_risk_predictions"].find({})]
    report = mg.evaluate_predictions(preds, model_spec=mg.model_spec())
    report["generated_at"] = datetime.now(timezone.utc).isoformat()
    return report


@router.get("/data-quality")
async def public_data_quality() -> dict[str, Any]:
    """🧪 Data Quality — deterministic findings + coverage (public)."""
    from backend.core.data_quality.report import get_report

    return await get_report()


@router.get("/status")
async def public_status() -> dict[str, Any]:
    """📡 Public status — SLO πηγών + backlog (aggregate, χωρίς εσωτερικά)."""
    from backend.core.data_quality.report import _freshness
    from backend.db.mongo import get_db

    db = get_db()
    fresh = await _freshness(db)
    sources: list[dict[str, Any]] = []
    degraded = 0
    failed = 0
    for name in sorted(fresh):
        rec = fresh[name]
        status = rec.get("state") or "unknown"
        if status == "failed":
            failed += 1
        if status != "ok":
            degraded += 1
        sources.append({
            "source": name,
            "age_hours": rec.get("age_hours"),
            "status": status,
            "last_status": rec.get("last_status"),
            "last_success": rec.get("last_success"),
            "last_run_at": rec.get("last_run_at"),
            "last_error": rec.get("last_error"),
        })
    queue = db["crawler_pending_tenders"]

    async def _stage_stats(stage: str) -> tuple[int, int | None]:
        count = await queue.count_documents({"op": stage})
        row = await queue.find_one({"op": stage}, sort=[("added_at", 1)])
        age = None
        if row and row.get("added_at"):
            added_at = row["added_at"]
            if added_at.tzinfo is None:
                added_at = added_at.replace(tzinfo=timezone.utc)
            age = max(0, int(
                (datetime.now(timezone.utc) - added_at).total_seconds() // 60))
        return count, age

    index_backlog, index_oldest_age = await _stage_stats("index")
    match_backlog, match_oldest_age = await _stage_stats("match")
    backlog = index_backlog + match_backlog
    mongo_ok = True
    try:
        await db.command("ping")
    except Exception:  # noqa: BLE001
        mongo_ok = False
    # Index and match are different stages. A large index backlog must not
    # masquerade as a matching failure; matching has its own SLO.
    queue_degraded = (
        match_backlog > 5000
        or (match_oldest_age is not None and match_oldest_age > 1440)
    )
    queue_watch = bool(
        match_oldest_age is not None
        and match_oldest_age > 120
        and match_backlog >= 300)
    index_degraded = (
        index_backlog > 5000
        or (index_oldest_age is not None and index_oldest_age > 1440)
        or (index_oldest_age is not None and index_oldest_age > 120
            and index_backlog >= 300)
    )
    now = datetime.now(timezone.utc)
    return {
        "status": ("ok" if mongo_ok and degraded == 0 and not queue_degraded
                   else "degraded"),
        "mongo": mongo_ok,
        "sources": sources,
        "degraded_sources": degraded,
        "failed_sources": failed,
        "pending_backlog": backlog,
        "index_backlog": index_backlog,
        "match_backlog": match_backlog,
        "pending_oldest_age_minutes": max(
            [x for x in (index_oldest_age, match_oldest_age) if x is not None],
            default=None,
        ),
        "index_oldest_age_minutes": index_oldest_age,
        "match_oldest_age_minutes": match_oldest_age,
        "queue_status": ("degraded" if queue_degraded
                         else "watch" if queue_watch else "ok"),
        "index_queue_status": "degraded" if index_degraded else "ok",
        "generated_at": now.isoformat(),
        "as_of": now.isoformat(),
    }


@router.get("/accuracy")
async def public_accuracy() -> dict[str, Any]:
    """📏 Public accuracy — Brier, transitions, matching, coverage (aggregate)."""
    from backend.core.accuracy import build_accuracy

    return await build_accuracy(get_db())


@router.get("/org-context")
async def org_context(request: Request) -> dict[str, Any]:
    """Branding org για το τρέχον Host (public, χωρίς auth).

    Επιστρέφει ΜΟΝΟ slug/name/edition — ΠΟΤΕ domains/emails/notes.
    """
    from backend.core.tenancy import resolve_org_by_host

    org = await resolve_org_by_host(request.headers.get("host"))
    if org is None:
        return {"org": None}
    return {"org": {
        "slug": org.get("slug"),
        "name": org.get("name"),
        "edition": org.get("edition"),
    }}
