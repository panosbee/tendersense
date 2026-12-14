"""TenderSense — FastAPI application entrypoint."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.api import auth, authorities, awards, catalogs, chat, crawler as crawler_api, drafts, health, ingestion, knowledge, matches, opportunities, settings as settings_api, tenders
from backend.api import admin as admin_api
from backend.api import agents as agents_api
from backend.api import agent_events as agent_events_api
from backend.api import analytics as analytics_api
from backend.api import exports as exports_api
from backend.api import export_vault as export_vault_api
from backend.api import calendar_export as calendar_api
from backend.api import bi as bi_api
from backend.api import authority as authority_api
from backend.api import intel_watch as intel_watch_api
from backend.api import findings as findings_api
from backend.api import link_hypotheses as link_hypotheses_api
from backend.api import playbook as playbook_api
from backend.api import graph as graph_api
from backend.api import today as today_api
from backend.api import morning as morning_api
from backend.api import reports as reports_api
from backend.api import margin as margin_api
from backend.api import intel as intel_api
from backend.api import simulate as simulate_api
from backend.api import api_v1
from backend.api import actions as actions_api
from backend.api import semantic as semantic_api
from backend.api import v1 as v1_api
from backend.api import public as public_api
from backend.api import bid_rooms as bid_rooms_api
from backend.api import org as org_api
from backend.api import capabilities as capabilities_api
from backend.api import contract_rooms as contract_rooms_api
from backend.api import cockpit as cockpit_api
from backend.api import nav as nav_api
from backend.api import watchlist as watchlist_api
from backend.api import investsense as investsense_api
from backend.api import api_access as api_access_api
from backend.api import admin_organizations as admin_organizations_api
from backend.api import early_signals as early_signals_api
from backend.api import company as company_api
from backend.api import billing as billing_api
from backend.api import company_bi as company_bi_api
from backend.api import fundsense as fundsense_api
from backend.config import get_settings
from backend.deps import require_feature, require_section
from backend.core.crawler.http import close_all_clients
from backend.core.crawler.scheduler import shutdown_scheduler, start_scheduler
from backend.db.indexes import ensure_indexes
from backend.db.mongo import close_client, ping
from backend.logging_setup import setup_logging
from backend.middleware import (
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    log_security_bootstrap,
)

setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logger.info("Starting TenderSense (env={})", settings.app_env)
    from backend.observability import init_sentry

    logger.info("Sentry: {}", init_sentry())
    try:
        await ping()
        logger.info("MongoDB OK")
    except Exception as e:
        logger.error("MongoDB unreachable: {} — endpoints needing DB will fail", e)
    try:
        await ensure_indexes()
        logger.info("Indexes ensured")
    except Exception as e:
        logger.warning("Index creation skipped/failed: {}", e)
    try:
        from backend.core.bid_proposal.jobs import start_worker as start_proposal_worker
        await start_proposal_worker()
        logger.info("Proposal job worker started")
    except Exception as e:  # noqa: BLE001
        logger.warning("Proposal job worker failed to start: {}", e)
    try:
        from backend.core.crawler.scheduler import mark_stale_runs_interrupted
        await mark_stale_runs_interrupted()
    except Exception as e:
        logger.warning("Stale-run janitor skipped: {}", e)
    try:
        from datetime import datetime, timedelta, timezone

        from backend.db.mongo import get_db as _get_db

        db = _get_db()
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=6)
        res = await db["rematch_web_jobs"].update_many(
            {"status": "running", "updated_at": {"$lt": cutoff}},
            {"$set": {"status": "interrupted",
                      "error": "Η υπηρεσία επανεκκινήθηκε — πάτησε ξανά "
                               "Re-match."}})
        leases = await db["job_leases"].delete_many(
            {"namespace": "rematch_user",
             "expires_at": {"$lte": datetime.now(timezone.utc)}})
        if res.modified_count or leases.deleted_count:
            logger.info("rematch janitor: {} interrupted, {} leases",
                        res.modified_count, leases.deleted_count)
    except Exception as e:  # noqa: BLE001
        logger.warning("rematch janitor skipped: {}", e)
    try:
        from backend.db.mongo import get_db as _get_db

        # Στο startup όλα τα agent_run leases είναι orphaned (οι παλιοί
        # workers πέθαναν) — αλλιώς μένουν 30' και το UI δείχνει «running».
        agent_leases = await _get_db()["job_leases"].delete_many(
            {"namespace": "agent_run"})
        if agent_leases.deleted_count:
            logger.info("agent janitor: {} orphaned leases",
                        agent_leases.deleted_count)
    except Exception as e:  # noqa: BLE001
        logger.warning("agent janitor skipped: {}", e)
    if settings.crawler_enabled:
        try:
            start_scheduler()
        except Exception as e:
            logger.exception("Scheduler failed to start: {}", e)
    else:
        logger.info("Crawler scheduler disabled via settings")
    # Auto-resume any ingestion sessions that were interrupted by a server restart
    try:
        from backend.core.ingestion.service import resume_stuck_sessions
        n = await resume_stuck_sessions()
        if n:
            logger.info("Resumed {} interrupted ingestion session(s)", n)
    except Exception as e:
        logger.warning("Ingestion auto-resume skipped: {}", e)
    # Auto-resume any Knowledge Base documents that were interrupted by a restart
    try:
        from backend.core.product_knowledge.service import resume_stuck_knowledge_documents
        n = await resume_stuck_knowledge_documents(stale_minutes=2)
        if n:
            logger.info("Resumed {} interrupted knowledge document(s)", n)
    except Exception as e:
        logger.warning("Knowledge auto-resume skipped: {}", e)
    yield
    try:
        from backend.core.bid_proposal.jobs import stop_worker as stop_proposal_worker
        await stop_proposal_worker()
    except Exception as e:  # noqa: BLE001
        logger.warning("Proposal job worker stop failed: {}", e)
    shutdown_scheduler()
    await close_all_clients()
    await close_client()
    logger.info("Shutdown complete")


app = FastAPI(
    title="TenderSense",
    description="AI-driven invisible employee for Greek B2G tenders.",
    version="0.3.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

_settings = get_settings()

# App pages (auth-gated) → noindex: καθαρίζει το GSC «εντοπίστηκε, μη
# ευρετηριασμένη» χωρίς να αγγίζει τις δημόσιες marketing σελίδες.
_APP_NOINDEX = {
    "app", "authority", "awards", "bid_rooms", "buy", "capabilities",
    "chat", "command", "company-bi", "contract_rooms", "darkroom",
    "draft", "drafts", "fundsense", "graph", "investsense", "knowledge",
    "matches", "morning", "onboarding", "opportunities", "projects",
    "proposal", "radar", "tender", "tenders", "today", "cases", "vault",
    "watchlist", "settings", "account", "journal", "cockpit", "insights",
    "overview", "inbox", "developer", "login", "activate",
    "forgot-password", "reset-password",
}


@app.middleware("http")
async def _noindex_app_pages(request: Request, call_next):
    response = await call_next(request)
    head = request.url.path.strip("/").split("/")[0]
    if head in _APP_NOINDEX:
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response

# ── Middlewares ──
# CORS: όταν origins=="*", το allow_credentials πρέπει να είναι False
# (αλλιώς οι browsers απορρίπτουν το preflight). Στην production
# βάλε explicit origins στο .env (CORS_ORIGINS=https://app.foo.gr,...).
_cors_origins = _settings.cors_origin_list
_cors_credentials = _cors_origins != ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_cors_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

if _settings.trusted_host_list != ["*"]:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=_settings.trusted_host_list)

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RateLimitMiddleware)
log_security_bootstrap()


# HTML σελίδες ΚΑΙ static JS/CSS: πάντα φρέσκες — ο browser ΔΕΝ κρατάει
# cached markup/κώδικα (τα assets έχουν ?v= επιπλέον, αλλά αυτό
# εξαλείφει οριστικά το «νέο HTML με παλιό JS»).
@app.middleware("http")
async def no_cache_html(request: Request, call_next):
    response = await call_next(request)
    content_type = response.headers.get("content-type", "")
    path = request.url.path
    if path.startswith("/api/"):
        # 🔒 ΑΠΟΛΥΤΟ no-store στα API: ένα cached /api/auth/me ή reports
        # μπορούσε να σερβιριστεί σε ΑΛΛΟ χρήστη μετά από account switch
        # (το Authorization ΔΕΝ είναι cache key χωρίς Vary!). Αυτό ήταν
        # η αιτία «μπαίνω ως admin και με βάζει πάλι ως ideal».
        response.headers["Cache-Control"] = (
            "no-store, no-cache, must-revalidate, max-age=0")
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        _vary = response.headers.get("Vary")
        _need = "Authorization, Cookie"
        if not _vary:
            response.headers["Vary"] = _need
        elif "authorization" not in _vary.lower():
            response.headers["Vary"] = _vary + ", " + _need
    elif "text/html" in content_type or path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response


# ── Global exception handlers ──
# Κρατάμε το JSON schema "{detail: str}" παντού, ώστε ο frontend
# κώδικας (api.js) να εμφανίζει το μήνυμα στον χρήστη ενιαία.

@app.exception_handler(StarletteHTTPException)
async def _http_exc_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": jsonable_encoder(exc.detail)},
        headers=getattr(exc, "headers", None) or None,
    )


@app.exception_handler(RequestValidationError)
async def _validation_exc_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Συμπτυγμένο μήνυμα — μην εκθέσουμε ολόκληρο το pydantic payload στον τελικό χρήστη
    first_err = (exc.errors() or [{}])[0]
    loc = ".".join(str(p) for p in first_err.get("loc", []) if p not in ("body", "query"))
    msg = first_err.get("msg", "Μη έγκυρα δεδομένα")
    detail = f"{loc}: {msg}" if loc else msg
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content={"detail": detail})


@app.exception_handler(Exception)
async def _unhandled_exc_handler(request: Request, exc: Exception) -> JSONResponse:
    # Κρατάμε όλα τα stack traces server-side, στέλνουμε γενικό μήνυμα στον client.
    logger.exception("Unhandled error on {} {}: {}", request.method, request.url.path, exc)
    in_dev = _settings.app_env != "production"
    detail = f"{type(exc).__name__}: {exc}" if in_dev else "Εσωτερικό σφάλμα. Δοκίμασε ξανά σε λίγο."
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": detail},
    )

# Routers
from backend.api.drawer import router as drawer_router

app.include_router(drawer_router)
app.include_router(health.router)
app.include_router(margin_api.router)
app.include_router(intel_api.router,
                   dependencies=[Depends(require_section("Intelligence"))])
app.include_router(simulate_api.router)
app.include_router(api_v1.router)  # 🔌 v1 + MCP (X-API-Key auth!)
app.include_router(auth.router)
app.include_router(ingestion.router)
app.include_router(catalogs.router)
app.include_router(knowledge.router,
                   dependencies=[Depends(require_section("Company Knowledge"))])
app.include_router(tenders.router)
app.include_router(authorities.router)
app.include_router(crawler_api.router)
app.include_router(matches.router)
app.include_router(opportunities.router)
app.include_router(drafts.router)
app.include_router(chat.router)
app.include_router(awards.router)
app.include_router(settings_api.router)
app.include_router(admin_api.router)
app.include_router(admin_api._licensing_router)  # /api/onprem (heartbeat — public, license-signed)
app.include_router(agents_api.router)
app.include_router(agent_events_api.router,
                   dependencies=[Depends(require_feature("agent_events"))])
app.include_router(analytics_api.router)
app.include_router(exports_api.router,
                   dependencies=[Depends(require_feature("exports"))])
app.include_router(calendar_api.router)
# 📓 Obsidian Vault — ο «δεύτερος εγκέφαλος» (ΟΛΟΙ οι tenants — tenant-safe!)
app.include_router(export_vault_api.router)
app.include_router(bi_api.router,
                   dependencies=[Depends(require_section("Intelligence"))])
app.include_router(authority_api.router)
app.include_router(intel_watch_api.router)
app.include_router(findings_api.router,
                   dependencies=[Depends(require_section("Intelligence"))])
app.include_router(link_hypotheses_api.router,
                   dependencies=[Depends(require_section("Intelligence"))])
app.include_router(playbook_api.router)
app.include_router(graph_api.router,
                   dependencies=[Depends(require_feature("project_graph")),
                                 Depends(require_section("Intelligence"))])
app.include_router(today_api.router)
app.include_router(reports_api.router)
from backend.api import data_quality as data_quality_api
from backend.api import inbox as inbox_api

app.include_router(data_quality_api.router)
app.include_router(inbox_api.router)
from backend.api import target_radar as target_radar_api

app.include_router(target_radar_api.router)
from backend.api import portfolio_sentinel as portfolio_sentinel_api

app.include_router(portfolio_sentinel_api.router)
app.include_router(morning_api.router)
app.include_router(actions_api.router)
app.include_router(v1_api.router)
app.include_router(public_api.router)
app.include_router(bid_rooms_api.router)
app.include_router(org_api.router)
app.include_router(contract_rooms_api.router,
                   dependencies=[Depends(require_section("Workspaces"))])
app.include_router(cockpit_api.router)
app.include_router(capabilities_api.router)
app.include_router(semantic_api.router,
                   dependencies=[Depends(require_feature("market_intelligence")),
                                 Depends(require_section("Intelligence"))])
app.include_router(nav_api.router)
app.include_router(watchlist_api.router)
app.include_router(billing_api.router)
app.include_router(company_bi_api.router,
                   dependencies=[Depends(require_section("Intelligence"))])
app.include_router(fundsense_api.router,
                   dependencies=[Depends(require_section("Χρηματοδότηση"))])

# InvestSense (Phase 0) — org-scoped (Host → organization) + admin provisioning.
# Νέα paths μόνο· μηδέν επίπτωση στα υπάρχοντα endpoints.
app.include_router(investsense_api.router)
app.include_router(api_access_api.router)
app.include_router(admin_organizations_api.router)
app.include_router(early_signals_api.router)
app.include_router(company_api.router)

# ── Static frontend ──
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR / "static"), name="static")

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    async def index_page(request: Request):
        # Org host → login-first: ο πελάτης δεν βλέπει το marketing landing.
        # Πλατφόρμα (None) → landing, ακριβώς όπως σήμερα.
        from backend.core.tenancy import resolve_org_by_host

        org = await resolve_org_by_host(request.headers.get("host"))
        if org is not None:
            return FileResponse(FRONTEND_DIR / "login.html")
        return FileResponse(FRONTEND_DIR / "landing.html")

    @app.get("/overview", include_in_schema=False)
    async def overview_page():
        return FileResponse(FRONTEND_DIR / "overview.html")

    @app.get("/insights", include_in_schema=False)
    async def insights_page():
        return FileResponse(FRONTEND_DIR / "insights.html")

    @app.get("/guide", include_in_schema=False)
    async def guide_page():
        return FileResponse(FRONTEND_DIR / "guide.html")

    @app.get("/guide.md", include_in_schema=False)
    async def guide_md():
        root = Path(__file__).resolve().parent.parent
        return FileResponse(
            root / "USER_GUIDE.md",
            media_type="text/markdown; charset=utf-8",
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )

    # 🧪 Model Governance — δημόσια σελίδα + κατέβασμα αρχείων (institutional)
    @app.get("/unified-graph", include_in_schema=False)
    async def unified_graph_page():
        return FileResponse(FRONTEND_DIR / "unified-graph.html")

    @app.get("/model-governance", include_in_schema=False)
    async def model_governance_page():
        return FileResponse(FRONTEND_DIR / "model-governance.html")

    @app.get("/data-quality", include_in_schema=False)
    async def data_quality_page():
        return FileResponse(FRONTEND_DIR / "data-quality.html")

    @app.get("/accuracy", include_in_schema=False)
    async def accuracy_page():
        return FileResponse(FRONTEND_DIR / "accuracy.html")

    @app.get("/status", include_in_schema=False)
    async def status_page():
        return FileResponse(FRONTEND_DIR / "status.html")

    @app.get("/inbox", include_in_schema=False)
    async def inbox_page():
        return FileResponse(FRONTEND_DIR / "inbox.html")

    @app.get("/model-governance/model-card.md", include_in_schema=False)
    async def model_card_md():
        root = Path(__file__).resolve().parent.parent
        path = (root / "docs" / "model_governance"
                / "MODEL_CARD_BAYESIAN_RISK.md")
        return FileResponse(
            path, media_type="text/markdown",
            headers={"Content-Disposition":
                     'attachment; filename="tendersense-model-card.md"'})

    @app.get("/model-governance/governance.md", include_in_schema=False)
    async def governance_md():
        root = Path(__file__).resolve().parent.parent
        path = root / "docs" / "model_governance" / "GOVERNANCE.md"
        return FileResponse(
            path, media_type="text/markdown",
            headers={"Content-Disposition":
                     'attachment; filename="tendersense-governance.md"'})

    @app.get("/robots.txt", include_in_schema=False)
    async def robots_txt():
        return FileResponse(FRONTEND_DIR / "robots.txt", media_type="text/plain")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon_ico():
        return FileResponse(FRONTEND_DIR / "static" / "favicon.ico", media_type="image/x-icon")

    @app.get("/apple-touch-icon.png", include_in_schema=False)
    async def apple_touch_icon():
        return FileResponse(FRONTEND_DIR / "static" / "apple-touch-icon.png", media_type="image/png")

    @app.get("/sitemap.xml", include_in_schema=False)
    async def sitemap_xml():
        return FileResponse(FRONTEND_DIR / "sitemap.xml", media_type="application/xml")

    @app.get("/llms.txt", include_in_schema=False)
    async def llms_txt():
        return FileResponse(FRONTEND_DIR / "llms.txt", media_type="text/plain")

    @app.get("/llms-full.txt", include_in_schema=False)
    async def llms_full_txt():
        return FileResponse(FRONTEND_DIR / "llms-full.txt", media_type="text/plain")

    @app.get("/.well-known/security.txt", include_in_schema=False)
    async def security_txt():
        return FileResponse(FRONTEND_DIR / ".well-known" / "security.txt",
                            media_type="text/plain")

    @app.get("/google{verification_code}.html", include_in_schema=False)
    async def google_verification(verification_code: str):
        """Google Search Console verification file (αν υπάρχει)."""
        candidate = FRONTEND_DIR / f"google{verification_code}.html"
        if candidate.is_file():
            return FileResponse(candidate, media_type="text/html")
        return FileResponse(FRONTEND_DIR / "index.html")

    @app.get("/64b78e388b8ce4a490e4b8b5c84dddcd.txt", include_in_schema=False)
    async def indexnow_key():
        """IndexNow key file (Bing/Yandex — άμεση ειδοποίηση δεικτοδότησης)."""
        return FileResponse(FRONTEND_DIR / "64b78e388b8ce4a490e4b8b5c84dddcd.txt",
                            media_type="text/plain")

    @app.get("/about", include_in_schema=False)
    async def about_page():
        return FileResponse(FRONTEND_DIR / "about.html")

    @app.get("/terms", include_in_schema=False)
    async def terms_page():
        return FileResponse(FRONTEND_DIR / "terms.html")

    @app.get("/privacy", include_in_schema=False)
    async def privacy_page():
        return FileResponse(FRONTEND_DIR / "privacy.html")

    @app.get("/contact", include_in_schema=False)
    async def contact_page():
        return FileResponse(FRONTEND_DIR / "contact.html")

    @app.get("/pricing", include_in_schema=False)
    async def pricing_page():
        """Public τιμολόγηση — ζει στο landing section #pricing."""
        return RedirectResponse(url="/#access", status_code=307)

    @app.get("/pricing/teams", include_in_schema=False)
    async def pricing_teams_page():
        return RedirectResponse(url="/#access", status_code=307)

    @app.get("/company-bi", include_in_schema=False)
    async def company_bi_page():
        return FileResponse(FRONTEND_DIR / "company-bi.html")

    @app.get("/fundsense", include_in_schema=False)
    async def fundsense_page():
        """FundSense shell — η πρόσβαση ελέγχεται στα APIs (401→/login,
        402→μήνυμα beta), όπως σε όλες τις σελίδες της εφαρμογής."""
        return FileResponse(FRONTEND_DIR / "fundsense.html")

    @app.get("/login", include_in_schema=False)
    async def login_page():
        return FileResponse(FRONTEND_DIR / "login.html")

    @app.get("/forgot-password", include_in_schema=False)
    async def forgot_password_page():
        return FileResponse(FRONTEND_DIR / "forgot-password.html")

    @app.get("/reset-password", include_in_schema=False)
    async def reset_password_page():
        return FileResponse(FRONTEND_DIR / "reset-password.html")

    @app.get("/buy", include_in_schema=False)
    async def buy_page():
        return RedirectResponse(
            url="/contact?edition=enterprise", status_code=307)

    @app.get("/activate", include_in_schema=False)
    async def activate_page():
        return FileResponse(FRONTEND_DIR / "activate.html")

    @app.get("/admin", include_in_schema=False)
    async def admin_page():
        return FileResponse(FRONTEND_DIR / "admin.html")

    @app.get("/admin/quarantine", include_in_schema=False)
    async def admin_quarantine_page():
        return FileResponse(FRONTEND_DIR / "admin-quarantine.html")

    @app.get("/admin/graph-review", include_in_schema=False)
    async def admin_graph_review_page():
        return FileResponse(FRONTEND_DIR / "admin-graph-review.html")

    @app.get("/admin/impersonation", include_in_schema=False)
    async def admin_impersonation_page():
        return FileResponse(FRONTEND_DIR / "admin-impersonation.html")

    @app.get("/onboarding", include_in_schema=False)
    async def onboarding_page():
        return FileResponse(FRONTEND_DIR / "onboarding.html")

    @app.get("/app", include_in_schema=False)
    async def app_page():
        return FileResponse(FRONTEND_DIR / "app.html")

    @app.get("/knowledge", include_in_schema=False)
    async def knowledge_page():
        return FileResponse(FRONTEND_DIR / "knowledge.html")

    @app.get("/tenders", include_in_schema=False)
    async def tenders_page():
        return FileResponse(FRONTEND_DIR / "tenders.html")

    @app.get("/tenders/{tender_id}", include_in_schema=False)
    async def tender_detail_page(tender_id: str):
        return FileResponse(FRONTEND_DIR / "tender.html")

    @app.get("/matches", include_in_schema=False)
    async def matches_page():
        return FileResponse(FRONTEND_DIR / "matches.html")

    @app.get("/opportunities", include_in_schema=False)
    async def opportunities_page():
        return FileResponse(FRONTEND_DIR / "opportunities.html")

    @app.get("/drafts", include_in_schema=False)
    async def drafts_list_page():
        return FileResponse(FRONTEND_DIR / "drafts.html")

    @app.get("/drafts/{draft_id}", include_in_schema=False)
    async def draft_page(draft_id: str):
        return FileResponse(FRONTEND_DIR / "draft.html")

    @app.get("/chat", include_in_schema=False)
    async def chat_page(request: Request):
        # ΜΙΑ ΑΛΗΘΕΙΑ: ο Κάλχας ζει στο /command (το παλιό /chat = άδειο —
        # ο advisor έπεφτε εκεί και νόμιζε ότι δεν υπάρχει τίποτα!)
        _q = request.url.query
        return RedirectResponse("/command" + (("?" + _q) if _q else ""))

    @app.get("/command", include_in_schema=False)
    async def command_page():
        return FileResponse(FRONTEND_DIR / "command.html")

    @app.get("/radar", include_in_schema=False)
    async def radar_page():
        return FileResponse(FRONTEND_DIR / "radar.html")

    @app.get("/investsense", include_in_schema=False)
    async def investsense_page():
        return FileResponse(FRONTEND_DIR / "investsense.html")

    @app.get("/settings", include_in_schema=False)
    async def settings_page():
        return FileResponse(FRONTEND_DIR / "settings.html")

    @app.get("/awards", include_in_schema=False)
    async def awards_page():
        return FileResponse(FRONTEND_DIR / "awards.html")

    @app.get("/authority", include_in_schema=False)
    async def authority_page():
        return FileResponse(FRONTEND_DIR / "authority.html")

    @app.get("/graph", include_in_schema=False)
    async def graph_page():
        return FileResponse(FRONTEND_DIR / "graph_workspace.html")

    @app.get("/graph-workspace", include_in_schema=False)
    async def graph_workspace_page():
        return FileResponse(FRONTEND_DIR / "graph_workspace.html")

    @app.get("/graph-legacy", include_in_schema=False)
    async def graph_legacy_page():
        return FileResponse(FRONTEND_DIR / "graph.html")

    @app.get("/cases", include_in_schema=False)
    async def cases_page():
        return FileResponse(FRONTEND_DIR / "cases.html",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/today", include_in_schema=False)
    async def today_page(request: Request):
        # Advisor orgs → «Το Πρωί μου» (InvestSense briefing — όχι supplier ροή)
        from backend.core.tenancy import resolve_org_by_host

        org = await resolve_org_by_host(request.headers.get("host"))
        if org is not None and org.get("edition") == "advisor":
            return RedirectResponse(url="/morning", status_code=307)
        return FileResponse(FRONTEND_DIR / "today.html",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/morning", include_in_schema=False)
    async def morning_page():
        return FileResponse(FRONTEND_DIR / "morning.html",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/intel", include_in_schema=False)
    async def intel_page():
        return FileResponse(FRONTEND_DIR / "intel.html",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/watchlist", include_in_schema=False)
    async def watchlist_page():
        return FileResponse(FRONTEND_DIR / "watchlist.html")

    @app.get("/advisors", include_in_schema=False)
    async def advisors_page():
        return FileResponse(FRONTEND_DIR / "advisors.html")

    @app.get("/proposal/{tender_id}", include_in_schema=False)
    async def proposal_page():
        return FileResponse(FRONTEND_DIR / "proposal.html")

    @app.get("/bid-rooms", include_in_schema=False)
    async def bid_rooms_page():
        return FileResponse(FRONTEND_DIR / "bid_rooms.html")

    @app.get("/contract-rooms", include_in_schema=False)
    async def contract_rooms_page():
        return FileResponse(FRONTEND_DIR / "contract_rooms.html")

    @app.get("/cockpit", include_in_schema=False)
    async def cockpit_page():
        return FileResponse(FRONTEND_DIR / "cockpit.html")

    @app.get("/capabilities", include_in_schema=False)
    async def capabilities_page():
        return FileResponse(FRONTEND_DIR / "capabilities.html")

    # 📓 Ο «Κόσμος μου» — client-side redirect στο vault του χρήστη (slug!)
    @app.get("/vault", include_in_schema=False)
    async def vault_page():
        return FileResponse(FRONTEND_DIR / "vault.html")

    @app.get("/vault/{slug}", include_in_schema=False)
    @app.get("/vault/{slug}/", include_in_schema=False)
    async def vault_slug_page(slug: str):
        return FileResponse(FRONTEND_DIR / "vault.html")

    @app.get("/darkroom", include_in_schema=False)
    async def darkroom_page():
        return FileResponse(FRONTEND_DIR / "darkroom.html")

    @app.get("/projects", include_in_schema=False)
    async def projects_page():
        return FileResponse(FRONTEND_DIR / "projects.html")

    @app.get("/os", include_in_schema=False)
    async def os_page():
        return FileResponse(FRONTEND_DIR / "os.html")

    @app.get("/modules", include_in_schema=False)
    async def modules_page():
        return FileResponse(FRONTEND_DIR / "modules.html")

    @app.get("/docs", include_in_schema=False)
    async def docs_page():
        return FileResponse(FRONTEND_DIR / "docs.html")

    @app.get("/revenue-os", include_in_schema=False)
    async def revenue_os_page():
        return FileResponse(FRONTEND_DIR / "revenue-os.html")

    @app.get("/authority-os", include_in_schema=False)
    async def authority_os_page():
        return FileResponse(FRONTEND_DIR / "authority-os.html")

    @app.get("/developers", include_in_schema=False)
    async def developers_page():
        return FileResponse(FRONTEND_DIR / "developers.html")

    @app.get("/developer", include_in_schema=False)
    async def developer_page():
        """App-level developer hub — keys, webhooks, modules (μετά login)."""
        return FileResponse(FRONTEND_DIR / "developer.html")

    @app.get("/evidence", include_in_schema=False)
    async def evidence_page():
        return FileResponse(FRONTEND_DIR / "evidence.html")

    @app.get("/en/", include_in_schema=False)
    @app.get("/en", include_in_schema=False)
    async def en_page():
        return FileResponse(FRONTEND_DIR / "en" / "index.html")

    @app.get("/blog", include_in_schema=False)
    async def blog_index():
        """Server-rendered index of every article in frontend/blog."""
        import re
        from datetime import date
        from html import escape, unescape

        from fastapi.responses import HTMLResponse

        months = (
            "Ιανουαρίου", "Φεβρουαρίου", "Μαρτίου", "Απριλίου", "Μαΐου", "Ιουνίου",
            "Ιουλίου", "Αυγούστου", "Σεπτεμβρίου", "Οκτωβρίου", "Νοεμβρίου", "Δεκεμβρίου",
        )

        def meta(text: str, pattern: str, default: str = "") -> str:
            match = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
            return match.group(1).strip() if match else default

        def greek_date(value: str) -> str:
            try:
                parsed = date.fromisoformat(value[:10])
                return f"{parsed.day} {months[parsed.month - 1]} {parsed.year}"
            except (ValueError, IndexError):
                return value

        articles = []
        for path in (FRONTEND_DIR / "blog").glob("*.html"):
            if path.name.startswith("_"):
                continue
            text = path.read_text(encoding="utf-8")
            title = meta(text, r"<title>(.*?)</title>")
            title = re.sub(r"\s*\|\s*TenderSense\s*$", "", title, flags=re.IGNORECASE)
            articles.append({
                "slug": path.stem,
                "title": unescape(title),
                "description": unescape(meta(
                    text,
                    r"<meta[^>]+name=[\"']description[\"'][^>]+content=[\"']([^\"']*)[\"']",
                )),
                "kicker": unescape(meta(
                    text,
                    r'<p[^>]*class="[^"]*text-xs uppercase[^"]*"[^>]*>(.*?)</p>',
                    "Perspectives",
                )),
                "published": meta(text, r"article:published_time[\"']\s+content=[\"']([^\"']*)[\"']"),
                "order": meta(text, r"<meta[^>]+name=[\"']blog:order[\"'][^>]+content=[\"']([^\"']*)[\"']", "999"),
            })

        def sort_key(row: dict) -> tuple[str, int]:
            try:
                order = int(row["order"])
            except ValueError:
                order = 999
            return row["published"] or "1970-01-01", -order

        articles.sort(key=sort_key, reverse=True)

        cards = []
        for row in articles:
            cards.append(
                '<a class="group block rounded-2xl border border-slate-800 bg-slate-900/60 '
                'p-6 hover:border-emerald-500/60 hover:bg-slate-900 transition" '
                f'href="/blog/{escape(row["slug"])}">'
                f'<div class="text-[10px] uppercase tracking-[0.16em] text-emerald-400 font-bold">'
                f'{escape(row["kicker"])}</div>'
                f'<h2 class="text-xl font-bold text-white mt-3 leading-snug group-hover:text-emerald-300">'
                f'{escape(row["title"])}</h2>'
                f'<p class="text-sm text-slate-400 leading-relaxed mt-3">{escape(row["description"])}</p>'
                f'<div class="text-xs text-slate-500 mt-5">{escape(greek_date(row["published"]))} '
                '<span class="text-indigo-400 font-semibold ml-1">Διαβάστε →</span></div>'
                '</a>'
            )

        html = f"""<!doctype html>
<html lang="el">
<head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Άρθρα &amp; Perspectives | TenderSense</title>
    <link rel="icon" href="/static/favicon.ico?v=1">
    <link rel="stylesheet" href="/static/css/tailwind.css?v=1" />
    <link rel="stylesheet" href="/static/css/supplement.css?v=2" />
    <meta name="description" content="Άρθρα και perspectives για τη λήψη αποφάσεων, την κερδοφορία, το δημόσιο χρήμα, το AI και το TenderSense." />
    <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1" />
    <link rel="canonical" href="https://tendersense.gr/blog" />
    <meta property="og:type" content="website" />
    <meta property="og:title" content="Άρθρα &amp; Perspectives | TenderSense" />
    <meta property="og:description" content="Η γνώση πίσω από τις αποφάσεις: κερδοφορία, δημόσιο χρήμα, AI και Decision Intelligence." />
    <meta property="og:url" content="https://tendersense.gr/blog" />
    <meta property="og:image" content="https://tendersense.gr/static/og-image.png" />
</head>
<body class="bg-slate-950 text-slate-200 min-h-screen">
<main class="max-w-5xl mx-auto px-6 py-12">
    <nav class="text-sm mb-6"><a href="/" class="text-indigo-400 hover:underline">Αρχική</a> <span class="text-slate-600">/</span> <span class="text-slate-400">Άρθρα</span></nav>
    <p class="text-xs uppercase tracking-[0.16em] text-emerald-400 font-bold">Perspectives · {len(articles)} άρθρα</p>
    <h1 class="text-3xl md:text-5xl font-extrabold text-white leading-tight mt-3 mb-4">Η γνώση πίσω από τις αποφάσεις.</h1>
    <p class="text-slate-400 leading-relaxed max-w-2xl mb-10">Από την κερδοφορία και το Bid/No-Bid μέχρι το δημόσιο χρήμα και την υπεύθυνη AI. Κάθε κείμενο συνδέεται με τον τρόπο που σκέφτεται το TenderSense — χωρίς marketing υπερβολές.</p>
    <div class="grid gap-4 md:grid-cols-2">{''.join(cards)}</div>
    <div class="mt-12 border-t border-slate-800 pt-6 flex flex-wrap gap-3">
        <a href="/contact" class="inline-flex items-center rounded-lg bg-indigo-500 hover:bg-indigo-400 text-white text-sm font-bold px-4 py-2.5">Επικοινωνία →</a>
        <a href="/guide" class="inline-flex items-center rounded-lg border border-slate-700 text-slate-300 hover:text-white text-sm font-semibold px-4 py-2.5">Οδηγός</a>
        <a href="/" class="inline-flex items-center rounded-lg border border-slate-700 text-slate-300 hover:text-white text-sm font-semibold px-4 py-2.5">TenderSense</a>
    </div>
</main>
</body>
</html>"""
        return HTMLResponse(html)

    @app.get("/blog/{slug}", include_in_schema=False)
    async def blog_page(slug: str):
        from fastapi import HTTPException as _HTTP

        safe = "".join(c for c in slug if c.isalnum() or c in "-_")
        candidate = FRONTEND_DIR / "blog" / f"{safe}.html"
        if not candidate.is_file():
            raise _HTTP(status_code=404, detail="Άρθρο δεν βρέθηκε")
        return FileResponse(candidate)

    @app.get("/data-coverage", include_in_schema=False)
    async def data_coverage_page():
        """Server-rendered κάλυψη δεδομένων — live αριθμοί, crawlable."""
        from fastapi.responses import HTMLResponse

        from backend.api.public import get_coverage_stats

        html = (FRONTEND_DIR / "data-coverage.html").read_text(encoding="utf-8")
        stats = await get_coverage_stats()
        c = stats["counts"]
        fmt = lambda n: f"{n:,}".replace(",", ".")
        mapping = {
            "{{tenders}}": fmt(c["tenders"]),
            "{{projects}}": fmt(c["projects"]),
            "{{payments}}": fmt(c["kimdis_payments"]),
            "{{contracts}}": fmt(c["kimdis_contracts"]),
            "{{notices}}": fmt(c["kimdis_notices"]),
            "{{auctions}}": fmt(c["kimdis_auctions"]),
            "{{ted}}": fmt(c["ted_notices"]),
            "{{signals}}": fmt(c["pre_tender_signals"]),
            "{{expiries}}": fmt(c["contract_expiries"]),
            "{{authorities}}": fmt(c["contracting_authorities"]),
            "{{ledger}}": fmt(c["event_ledger"]),
            "{{generated_at}}": (stats.get("generated_at") or "")[:16].replace("T", " "),
            "{{last_seen}}": (stats.get("last_project_seen_at") or "?")[:16].replace("T", " "),
        }
        freshness_rows = "".join(
            "<li><b>" + str(row.get("key")) + "</b> — " + str(row.get("status"))
            + (" · " + f"{row['age_hours']}h από τον τελευταίο κύκλο"
               if row.get("age_hours") is not None else "")
            + (" · " + fmt(int(row["items"])) + " εγγραφές"
               if row.get("items") else "")
            + "</li>"
            for row in (stats.get("fundsense_freshness") or []))
        mapping["{{fundsense_freshness}}"] = (
            freshness_rows or "<li>Δεν υπάρχει ακόμη καταγραφή κύκλων.</li>")
        for k, v in mapping.items():
            html = html.replace(k, v)
        return HTMLResponse(content=html, status_code=200)
