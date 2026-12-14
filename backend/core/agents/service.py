"""Service layer για AI agents — ορχήστρωση από API endpoints / scheduler.

Κρατάει την ίδια σύμβαση με ``backend.core.ai.service``: το API επίπεδο δεν
χρειάζεται να ξέρει για repositories ή Pydantic μοντέλα.
"""
from __future__ import annotations

import asyncio
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.core.agents.tender_analyzer import analyze_tender, build_lightweight_tender_analysis
from backend.core.agents.price_intelligence import analyze_pricing
from backend.core.agents.proposal_drafter import draft_proposal
from backend.core.agents.compliance_matrix import build_compliance_matrix
from backend.core.agents.draft_package import build_draft_package
from backend.core.agents.bid_no_bid import build_bid_no_bid_decision
from backend.core.agents.competitor_intelligence import analyze_competitors
from backend.core.agents.deep_competitor_research import deep_research_competitors
from backend.db.mongo import get_db
from backend.db.repositories import agent_report_repo
from backend.models.catalog import CatalogProduct
from backend.models.tender import Tender

# In-flight guard: δύο ταυτόχρονα αιτήματα για το ΙΔΙΟ (tender, kind, user)
# έκαναν δύο πλήρη LLM runs (διπλό κόστος V4-Pro). Το lock σειρώνει το
# check-cache→run και το δεύτερο αίτημα παίρνει το cached report.
_AGENT_LOCKS: dict[str, asyncio.Lock] = {}


def _agent_lock(tender_id: ObjectId, kind: str, user_id: ObjectId | None) -> asyncio.Lock:
    key = f"{tender_id}:{kind}:{user_id or 'shared'}"
    return _AGENT_LOCKS.setdefault(key, asyncio.Lock())


async def _bid_inputs_unchanged(
    tender: Tender,
    user_id: ObjectId | None,
    cached: dict[str, Any],
) -> bool:
    """True αν τα source reports της cached Bid/No-Bid απόφασης ΔΕΝ άλλαξαν.

    Σκοτώνει το «force re-run χωρίς λόγο»: ένα force που βρίσκει ακριβώς τα
    ίδια source reports (id + updated_at + inputs_fingerprint) επιστρέφει
    την ίδια cached απόφαση — 0 LLM κόστος, 0 «ξαναρίξιμο» του score.
    """
    from backend.core.agents.bid_no_bid import _fingerprint

    analyzer = await _get_completed_report(tender.id, "tender_analyzer", user_id)
    if not analyzer:
        return False
    compliance = await agent_report_repo.get_report(
        tender.id, "compliance_matrix", user_id)
    if not compliance or compliance.get("status") != "completed":
        return False
    pricing = await _get_completed_report(
        tender.id, "price_intelligence", user_id)
    competitors = await _get_completed_report(
        tender.id, "competitor_intelligence", user_id)
    draft = await agent_report_repo.get_report(
        tender.id, "draft_package", user_id)
    if not draft or draft.get("status") != "completed":
        draft = None
    fp = _fingerprint(tender, [analyzer, compliance, pricing, competitors, draft])
    return fp == (cached.get("inputs_fingerprint") or "")


async def _run_exclusive_agent(
    *,
    tender_id: ObjectId,
    kind: str,
    user_id: ObjectId | None,
    force: bool,
    runner,
    allow_shared: bool = True,
) -> dict[str, Any]:
    """Lease-guarded wrapper — το ίδιο (kind, tender, user) δεν τρέχει
    ταυτόχρονα σε άλλη διεργασία (3 web workers). Αν κρατείται αλλού,
    επιστρέφουμε cached report ή status «running_elsewhere»."""
    from backend.core.jobs.leases import acquire_lease, make_owner, release_lease

    lease_key = f"{kind}:{tender_id}:{user_id or 'shared'}"
    owner = make_owner("agent")
    if not await acquire_lease("agent_run", lease_key, ttl_sec=1800, owner=owner):
        cached = await _get_completed_report(
            tender_id, kind, user_id, allow_shared=allow_shared)
        if cached:
            out = _serialize_report(cached)
            out["cached"] = True
            out["running_elsewhere"] = True
            return out
        logger.warning("agent {}[{}]: already running elsewhere (lease)", kind, tender_id)
        return {
            "status": "running",
            "kind": kind,
            "tender_id": str(tender_id),
            "user_id": str(user_id) if user_id else None,
            "running_elsewhere": True,
        }
    try:
        return await _run_exclusive_agent_inner(
            tender_id=tender_id, kind=kind, user_id=user_id,
            force=force, runner=runner, allow_shared=allow_shared,
        )
    finally:
        await release_lease("agent_run", lease_key, owner)


async def _run_exclusive_agent_inner(
    *,
    tender_id: ObjectId,
    kind: str,
    user_id: ObjectId | None,
    force: bool,
    runner,
    allow_shared: bool = True,
) -> dict[str, Any]:
    """Check-cache → run, serialized ανά (tender, kind, user)."""
    lock = _agent_lock(tender_id, kind, user_id)
    async with lock:
        if not force:
            cached = await _get_completed_report(
                tender_id, kind, user_id, allow_shared=allow_shared
            )
            if cached:
                logger.info(
                    "{} cache HIT for {} (user={})",
                    kind, tender_id, user_id,
                )
                cached["cached"] = True
                cached["shared_cache"] = cached.get("user_id") is None and user_id is not None
                return _serialize_report(cached)
        if force and kind == "bid_no_bid":
            cached = await _get_completed_report(
                tender_id, kind, user_id, allow_shared=allow_shared
            )
            if cached:
                try:
                    tender = await _load_tender(tender_id)
                    if await _bid_inputs_unchanged(tender, user_id, cached):
                        logger.info(
                            "bid_no_bid force SKIP for {} (user={}): inputs unchanged",
                            tender_id, user_id,
                        )
                        cached["cached"] = True
                        cached["unchanged"] = True
                        return _serialize_report(cached)
                except Exception as exc:  # noqa: BLE001 — guard must fail-open
                    logger.warning(
                        "bid_no_bid inputs guard failed for {}: {} — running anyway",
                        tender_id, exc,
                    )
        return await runner()


async def _load_tender(tender_id: str | ObjectId) -> Tender:
    db = get_db()
    if isinstance(tender_id, str):
        if not ObjectId.is_valid(tender_id):
            raise ValueError(f"Invalid tender id: {tender_id}")
        oid = ObjectId(tender_id)
    else:
        oid = tender_id
    doc = await db.tenders.find_one({"_id": oid})
    if not doc:
        raise LookupError(f"Tender {tender_id} not found")
    return Tender.model_validate(doc)


async def _load_user_catalog(user_id: ObjectId | None) -> list[CatalogProduct]:
    """Επιστρέφει τα ενεργά προϊόντα του χρήστη (μέγιστο 500 για να μη
    φουσκώσει το prompt)."""
    if user_id is None:
        return []
    db = get_db()
    cursor = (
        db.catalogs.find({"user_id": user_id, "active": True, "deleted_at": None})
        .sort("updated_at", -1)
        .limit(500)
    )
    return [CatalogProduct.model_validate(d) async for d in cursor]


def _serialize_report(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if isinstance(v, ObjectId):
            out[k] = str(v)
        else:
            out[k] = v
    if "_id" in out:
        out["id"] = out.pop("_id")
    return out


async def _get_completed_report(
    tender_id: ObjectId,
    kind: str,
    user_id: ObjectId | None,
    *,
    allow_shared: bool = True,
) -> dict[str, Any] | None:
    report = await agent_report_repo.get_report(tender_id, kind, user_id)
    if report and report.get("status") == "completed":
        return report
    if allow_shared and user_id is not None:
        shared = await agent_report_repo.get_report(tender_id, kind, None)
        if shared and shared.get("status") == "completed":
            return shared
    return None


_PREREQ_POLL_SEC = 3.0
_PREREQ_TIMEOUT_SEC = 600.0


async def _wait_for_completed_report(
    tender_id: ObjectId,
    kind: str,
    user_id: ObjectId | None,
    *,
    timeout_sec: float = _PREREQ_TIMEOUT_SEC,
) -> dict[str, Any] | None:
    """Περίμενε (poll) μέχρι να εμφανιστεί completed report."""
    import time

    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        rep = await _get_completed_report(tender_id, kind, user_id)
        if rep:
            return rep
        await asyncio.sleep(_PREREQ_POLL_SEC)
    return None


async def _ensure_prerequisite(
    tender_id: ObjectId,
    kind: str,
    user_id: ObjectId | None,
    factory,
    *,
    timeout_sec: float = _PREREQ_TIMEOUT_SEC,
) -> dict[str, Any]:
    """Lease-safe prerequisite (OOM guard).

    Cache → μία μόνο εκτέλεση (lease) → αναμονή αν τρέχει αλλού.
    ΠΟΤΕ δεν τρέχει δεύτερο παράλληλο analysis για το ίδιο tender:
    αυτό ήταν η αιτία των 4-5 ταυτόχρονων analyzers και του SIGKILL/OOM.
    """
    rep = await _get_completed_report(tender_id, kind, user_id)
    if rep:
        return rep
    result = await factory()
    status = (result or {}).get("status")
    if status == "completed":
        return result
    if status in ("running", "queued", "pending") or (result or {}).get(
            "running_elsewhere"):
        rep = await _wait_for_completed_report(
            tender_id, kind, user_id, timeout_sec=timeout_sec)
        if rep:
            return rep
        raise RuntimeError(
            f"Το βήμα «{kind}» τρέχει ήδη αλλά δεν ολοκληρώθηκε εντός "
            f"{int(timeout_sec)}s — δοκίμασε ξανά σε λίγο."
        )
    err = (result or {}).get("error") or f"Prerequisite {kind} failed (status={status})"
    raise RuntimeError(err)



async def get_or_create_tender_analysis(
    tender_id: str | ObjectId,
    *,
    user_id: ObjectId | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Επιστρέφει cached agent report ή τρέχει τον analyzer (V4-Pro) αν δεν υπάρχει."""
    tender = await _load_tender(tender_id)
    if tender.id is None:
        raise ValueError("Tender missing _id")

    async def _runner() -> dict[str, Any]:
        catalog = await _load_user_catalog(user_id)
        report = await analyze_tender(
            tender,
            catalog=catalog,
            user_id=user_id,
            persist=True,
        )
        if report.status != "completed":
            raise RuntimeError(report.error or "agent failed")
        fresh = await agent_report_repo.get_report(
            tender.id, "tender_analyzer", user_id
        )
        out = _serialize_report(fresh or {})
        out["cached"] = False
        return out

    return await _run_exclusive_agent(
        tender_id=tender.id,
        kind="tender_analyzer",
        user_id=user_id,
        force=force,
        runner=_runner,
    )


async def get_or_create_lightweight_tender_analysis(
    tender_id: str | ObjectId,
    *,
    user_id: ObjectId | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    tender = await _load_tender(tender_id)
    if tender.id is None:
        raise ValueError("Tender missing _id")

    report = await build_lightweight_tender_analysis(
        tender,
        user_id=user_id,
        persist=True,
        reason=reason,
    )
    fresh = await agent_report_repo.get_report(tender.id, "tender_analyzer", user_id)
    out = _serialize_report(fresh or report.to_mongo())
    out["cached"] = False
    out["lightweight"] = True
    return out


async def get_or_create_pricing_analysis(
    tender_id: str | ObjectId,
    *,
    user_id: ObjectId | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Επιστρέφει cached price intelligence ή τρέχει τον agent (V4-Pro)."""
    tender = await _load_tender(tender_id)
    if tender.id is None:
        raise ValueError("Tender missing _id")

    async def _runner() -> dict[str, Any]:
        if not tender.items:
            analyzer = await agent_report_repo.get_report(
                tender.id, "tender_analyzer", user_id
            ) or await agent_report_repo.get_report(tender.id, "tender_analyzer", None)
            if not analyzer or analyzer.get("status") != "completed":
                logger.info(
                    "Price intel prerequisite: ensuring analyzer for {}",
                    tender.source_id,
                )
                await _ensure_prerequisite(
                    tender.id, "tender_analyzer", user_id,
                    lambda: get_or_create_tender_analysis(
                        tender.id, user_id=user_id, force=False))

        report = await analyze_pricing(tender, user_id=user_id, persist=True)
        if report.status != "completed":
            if isinstance(report.error, str) and report.error.startswith("No items available"):
                raise ValueError(report.error)
            raise RuntimeError(report.error or "price intelligence agent failed")

        fresh = await agent_report_repo.get_report(
            tender.id, "price_intelligence", user_id
        )
        out = _serialize_report(fresh or {})
        out["cached"] = False
        return out

    return await _run_exclusive_agent(
        tender_id=tender.id,
        kind="price_intelligence",
        user_id=user_id,
        force=force,
        runner=_runner,
    )


async def get_or_create_proposal_draft(
    tender_id: str | ObjectId,
    *,
    user_id: ObjectId | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Επιστρέφει cached proposal draft ή τρέχει τον drafter (V4-Pro).

    Προαπαιτούμενα: τουλάχιστον ένα από analyzer/pricing reports ή
    catalog ώστε να υπάρχει context. Αν λείπουν, τα τρέχει αυτόματα.
    """
    tender = await _load_tender(tender_id)
    if tender.id is None:
        raise ValueError("Tender missing _id")

    async def _runner() -> dict[str, Any]:
        # Auto-fill prerequisites αν λείπουν
        analyzer = await agent_report_repo.get_report(
            tender.id, "tender_analyzer", user_id
        ) or await agent_report_repo.get_report(tender.id, "tender_analyzer", None)
        if not analyzer or analyzer.get("status") != "completed":
            logger.info(
                "Drafter prerequisite: ensuring analyzer for {}",
                tender.source_id,
            )
            await _ensure_prerequisite(
                tender.id, "tender_analyzer", user_id,
                lambda: get_or_create_tender_analysis(
                    tender.id, user_id=user_id, force=False))

        pricing = await agent_report_repo.get_report(
            tender.id, "price_intelligence", user_id
        ) or await agent_report_repo.get_report(tender.id, "price_intelligence", None)
        if not pricing or pricing.get("status") != "completed":
            logger.info(
                "Drafter prerequisite: ensuring price intel for {}",
                tender.source_id,
            )
            await _ensure_prerequisite(
                tender.id, "price_intelligence", user_id,
                lambda: get_or_create_pricing_analysis(
                    tender.id, user_id=user_id, force=False))

        report = await draft_proposal(tender, user_id=user_id, persist=True)
        if report.status != "completed":
            raise RuntimeError(report.error or "proposal drafter agent failed")

        fresh = await agent_report_repo.get_report(
            tender.id, "proposal_drafter", user_id
        )
        out = _serialize_report(fresh or {})
        out["cached"] = False
        return out

    return await _run_exclusive_agent(
        tender_id=tender.id,
        kind="proposal_drafter",
        user_id=user_id,
        force=force,
        runner=_runner,
        allow_shared=False,
    )


async def get_or_create_compliance_matrix(
    tender_id: str | ObjectId,
    *,
    user_id: ObjectId | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Επιστρέφει cached Auto Compliance Matrix ή το χτίζει από KB evidence."""
    tender = await _load_tender(tender_id)
    if tender.id is None:
        raise ValueError("Tender missing _id")

    if user_id is None:
        raise ValueError("Compliance Matrix requires an authenticated user catalog")

    async def _runner() -> dict[str, Any]:
        analyzer = await _get_completed_report(tender.id, "tender_analyzer", user_id)
        if not analyzer:
            logger.info(
                "Compliance prerequisite: ensuring analyzer for {}",
                tender.source_id,
            )
            await _ensure_prerequisite(
                tender.id, "tender_analyzer", user_id,
                lambda: get_or_create_tender_analysis(
                    tender.id, user_id=user_id, force=False))

        report = await build_compliance_matrix(tender, user_id=user_id, persist=True)
        if report.status == "skipped":
            logger.info(
                "Compliance matrix skipped for {} (no matches) — returning empty result",
                tender.source_id,
            )
            fresh = await agent_report_repo.get_report(
                tender.id, "compliance_matrix", user_id
            )
            out = _serialize_report(fresh or {})
            out["cached"] = False
            out["skipped"] = True
            return out
        if report.status != "completed":
            raise RuntimeError(report.error or "compliance matrix agent failed")

        fresh = await agent_report_repo.get_report(
            tender.id, "compliance_matrix", user_id
        )
        out = _serialize_report(fresh or {})
        out["cached"] = False
        return out

    return await _run_exclusive_agent(
        tender_id=tender.id,
        kind="compliance_matrix",
        user_id=user_id,
        force=force,
        runner=_runner,
        allow_shared=False,
    )


async def get_or_create_draft_package(
    tender_id: str | ObjectId,
    *,
    user_id: ObjectId | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Επιστρέφει cached evidence-backed Draft Package ή το χτίζει από Matrix."""
    tender = await _load_tender(tender_id)
    if tender.id is None:
        raise ValueError("Tender missing _id")
    if user_id is None:
        raise ValueError("Draft Package requires an authenticated user catalog")

    async def _runner() -> dict[str, Any]:
        analyzer = await _get_completed_report(tender.id, "tender_analyzer", user_id)
        if not analyzer:
            logger.info("Draft package prerequisite: ensuring analyzer for {}", tender.source_id)
            await _ensure_prerequisite(
                tender.id, "tender_analyzer", user_id,
                lambda: get_or_create_tender_analysis(
                    tender.id, user_id=user_id, force=False))

        compliance = await agent_report_repo.get_report(tender.id, "compliance_matrix", user_id)
        if not compliance or compliance.get("status") != "completed":
            logger.info("Draft package prerequisite: ensuring compliance matrix for {}", tender.source_id)
            await _ensure_prerequisite(
                tender.id, "compliance_matrix", user_id,
                lambda: get_or_create_compliance_matrix(
                    tender.id, user_id=user_id, force=False))

        report = await build_draft_package(tender, user_id=user_id, persist=True)
        if report.status != "completed":
            raise RuntimeError(report.error or "draft package agent failed")

        fresh = await agent_report_repo.get_report(tender.id, "draft_package", user_id)
        out = _serialize_report(fresh or {})
        out["cached"] = False
        return out

    return await _run_exclusive_agent(
        tender_id=tender.id,
        kind="draft_package",
        user_id=user_id,
        force=force,
        runner=_runner,
        allow_shared=False,
    )


async def get_or_create_bid_no_bid_decision(
    tender_id: str | ObjectId,
    *,
    user_id: ObjectId | None = None,
    force: bool = False,
    include_optional_agents: bool = True,
) -> dict[str, Any]:
    """Επιστρέφει cached Bid/No-Bid decision ή το χτίζει από τα source reports."""
    tender = await _load_tender(tender_id)
    if tender.id is None:
        raise ValueError("Tender missing _id")
    if user_id is None:
        raise ValueError("Bid/No-Bid requires an authenticated user catalog")

    async def _runner() -> dict[str, Any]:
        from backend.core.agents.progress import (
            finish_bid_progress,
            set_bid_progress,
        )

        await set_bid_progress(tender.id, user_id,
                               step="Εκκίνηση ανάλυσης", percent=5)
        analyzer = await _get_completed_report(tender.id, "tender_analyzer", user_id)
        if not analyzer:
            await set_bid_progress(tender.id, user_id,
                                   step="Ανάλυση διακήρυξης (Analyzer)", percent=10)
            logger.info("Bid/No-Bid prerequisite: ensuring analyzer for {}", tender.source_id)
            await _ensure_prerequisite(
                tender.id, "tender_analyzer", user_id,
                lambda: get_or_create_tender_analysis(
                    tender.id, user_id=user_id, force=False))

        compliance = await agent_report_repo.get_report(tender.id, "compliance_matrix", user_id)
        if not compliance or compliance.get("status") != "completed":
            await set_bid_progress(tender.id, user_id,
                                   step="Compliance Matrix", percent=35)
            logger.info("Bid/No-Bid prerequisite: ensuring compliance matrix for {}", tender.source_id)
            await _ensure_prerequisite(
                tender.id, "compliance_matrix", user_id,
                lambda: get_or_create_compliance_matrix(
                    tender.id, user_id=user_id, force=False))

        pricing = await _get_completed_report(tender.id, "price_intelligence", user_id)
        if not pricing:
            await set_bid_progress(tender.id, user_id,
                                   step="Pricing Intelligence", percent=55)
            logger.info("Bid/No-Bid prerequisite: ensuring pricing for {}", tender.source_id)
            try:
                await get_or_create_pricing_analysis(
                    tender.id, user_id=user_id, force=False)
            except Exception as exc:  # noqa: BLE001 — optional prerequisite
                logger.warning("Bid/No-Bid pricing prerequisite failed for {}: {}",
                               tender.source_id, exc)

        draft_package = await agent_report_repo.get_report(tender.id, "draft_package", user_id)
        if not draft_package or draft_package.get("status") != "completed":
            await set_bid_progress(tender.id, user_id,
                                   step="Draft Package", percent=75)
            logger.info("Bid/No-Bid prerequisite: ensuring draft package for {}", tender.source_id)
            try:
                await get_or_create_draft_package(
                    tender.id, user_id=user_id, force=False)
            except Exception as exc:  # noqa: BLE001 — optional prerequisite
                logger.warning("Bid/No-Bid draft package prerequisite failed for {}: {}",
                               tender.source_id, exc)

        competitors = await _get_completed_report(tender.id, "competitor_intelligence", user_id)
        if include_optional_agents and not competitors:
            logger.info("Bid/No-Bid prerequisite: ensuring competitor intel for {}", tender.source_id)
            try:
                await get_or_create_competitor_intel(
                    tender.id, user_id=user_id, force=False)
            except Exception as exc:  # noqa: BLE001 — optional prerequisite
                logger.warning("Bid/No-Bid competitor prerequisite failed for {}: {}",
                               tender.source_id, exc)

        await set_bid_progress(tender.id, user_id,
                               step="Bid/No-Bid decision", percent=90)
        report = await build_bid_no_bid_decision(tender, user_id=user_id, persist=True)
        if report.status != "completed":
            raise RuntimeError(report.error or "bid/no-bid decision agent failed")

        fresh = await agent_report_repo.get_report(tender.id, "bid_no_bid", user_id)
        out = _serialize_report(fresh or {})
        out["cached"] = False
        await finish_bid_progress(tender.id, user_id, step="Ολοκληρώθηκε")
        return out

    result = await _run_exclusive_agent(
        tender_id=tender.id,
        kind="bid_no_bid",
        user_id=user_id,
        force=force,
        runner=_runner,
        allow_shared=False,
    )
    # Cached/skip path: ολοκλήρωσε το progress ώστε το UI να μη μένει σε %.
    if isinstance(result, dict) and result.get("status") == "completed":
        try:
            from backend.core.agents.progress import finish_bid_progress

            await finish_bid_progress(tender.id, user_id,
                                      step="Ολοκληρώθηκε")
        except Exception:  # noqa: BLE001
            pass
    # 🧠 Decision Object auto-create (ADDITIVE — ΠΟΤΕ δεν σπάει τη ροή!)
    try:
        if isinstance(result, dict) and result.get("status") == "completed":
            from backend.core.investsense.decisions import \
                record_bid_decision
            from backend.db.repositories import organization_repo

            orgs = await organization_repo.list_orgs_for_user(user_id)
            org_id = orgs[0]["_id"] if orgs else None
            tender_meta = {"id": str(tender.id),
                           "title": getattr(tender, "title", "")}
            code = await record_bid_decision(
                get_db(), result, org_id=org_id, user_id=user_id,
                tender=tender_meta)
            if code:
                result["decision_code"] = code
    except Exception as exc:  # noqa: BLE001
        logger.warning("decision object skipped: {}", exc)
    return result


async def get_or_create_competitor_intel(
    tender_id: str | ObjectId,
    *,
    user_id: ObjectId | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Επιστρέφει cached competitor intel ή τρέχει τον agent (V4-Pro).

    Authority-scoped: αν δύο διαγωνισμοί ανήκουν στον ίδιο φορέα,
    αναπαραγάγουν παρόμοιο context — αλλά κρατάμε ξεχωριστό report ανά
    tender_id για ευκολία UI lookup.
    """
    tender = await _load_tender(tender_id)
    if tender.id is None:
        raise ValueError("Tender missing _id")

    async def _runner() -> dict[str, Any]:
        report = await analyze_competitors(tender, user_id=user_id, persist=True)
        if report.status != "completed":
            raise RuntimeError(report.error or "competitor intelligence agent failed")

        fresh = await agent_report_repo.get_report(
            tender.id, "competitor_intelligence", user_id
        )
        out = _serialize_report(fresh or {})
        out["cached"] = False
        return out

    return await _run_exclusive_agent(
        tender_id=tender.id,
        kind="competitor_intelligence",
        user_id=user_id,
        force=force,
        runner=_runner,
    )


async def get_or_create_deep_competitor_research(
    tender_id: str | ObjectId,
    *,
    user_id: ObjectId | None = None,
    user_company: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Επιστρέφει cached deep web research ή τρέχει τον DeepSearch agent.

    Σε αντίθεση με το ``competitor_intelligence`` που είναι authority-scoped
    και βασίζεται σε εσωτερικά awards, αυτός ο agent κάνει ζωντανή multi-hop
    αναζήτηση στο public web μέσω Jina DeepSearch (αργό αλλά πλούσιο).
    """
    tender = await _load_tender(tender_id)
    if tender.id is None:
        raise ValueError("Tender missing _id")

    async def _runner() -> dict[str, Any]:
        report = await deep_research_competitors(
            tender, user_id=user_id, user_company=user_company, persist=True,
        )
        if report.status != "completed":
            fresh = await agent_report_repo.get_report(
                tender.id, "deep_competitor_research", user_id
            )
            out = _serialize_report(fresh or report.to_mongo())
            out["cached"] = False
            return out

        fresh = await agent_report_repo.get_report(
            tender.id, "deep_competitor_research", user_id
        )
        out = _serialize_report(fresh or {})
        out["cached"] = False
        return out

    return await _run_exclusive_agent(
        tender_id=tender.id,
        kind="deep_competitor_research",
        user_id=user_id,
        force=force,
        runner=_runner,
    )


async def list_tender_reports(
    tender_id: str | ObjectId,
    *,
    user_id: ObjectId | str | None = None,
) -> list[dict[str, Any]]:
    if isinstance(tender_id, str):
        if not ObjectId.is_valid(tender_id):
            raise ValueError(f"Invalid tender id: {tender_id}")
        oid = ObjectId(tender_id)
    else:
        oid = tender_id
    docs = await agent_report_repo.list_reports_for_tender(
        oid, user_id=user_id)
    return [_serialize_report(d) for d in docs]
