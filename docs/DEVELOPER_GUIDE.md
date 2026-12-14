# TenderSense — Developer Handbook

> **Read this first after a long break.** This is the working map of the codebase:
> how the system is wired, where each capability lives, which invariants must not be
> broken, and which traps are already known.
>
> Verified against the working tree on **2026-10-29**. Counts are measured, not copied
> from old docs: **520 backend Python files · 59 API router files · 584 route
> declarations · scheduler + collector jobs · 299 test modules / 1,987 passing tests ·
> 66 root HTML pages + nested pages · 48 JS files**.
>
> Companion documents:
> - `docs/ARCHITECTURE_MAP.md` — short architecture overview (some counts are historical).
> - `docs/PROJECT_MEMORY.md` — chronological decisions, incidents, live verification.
> - `docs/OPEN_ITEMS.md` — backlog, blockers, commercial context.
> - `USER_GUIDE.md` — customer-facing manual (served at `/guide` and `/guide.md`).
> - `docs/security/` — isolation, threat model, hardening, external security pack.
>
> **Rule of precedence:** runtime code + tests > this handbook > older memory/docs.
> If you find a contradiction, verify in code and update this file.

**Commercial context:** this is a **live production platform**, not a mock. A
“demo” in sales language means a **real trial account** with real customer data,
real matching and real Intel sources; it is created for a prospective paying
customer, expires, and is then converted to a paid plan. Do not seed fake hits,
fake companies or fake KPIs to make a demo look better.


## Contents

1. [Product in one page](#1-product-in-one-page)
2. [Repository map](#2-repository-map)
3. [Runtime topology](#3-runtime-topology)
4. [Local development](#4-local-development)
5. [Startup and request lifecycle](#5-startup-and-request-lifecycle)
6. [Auth, tenancy, plans and keys](#6-auth-tenancy-plans-and-keys)
7. [Data layer](#7-data-layer)
8. [Backend module map](#8-backend-module-map)
9. [API router map](#9-api-router-map)
10. [Core feature flows](#10-core-feature-flows)
11. [Scheduler and jobs](#11-scheduler-and-jobs)
12. [Frontend architecture](#12-frontend-architecture)
13. [Recent 96-hour work](#13-recent-96-hour-work-1922-oct-2026)
14. [Known gaps and traps](#14-known-gaps-and-traps)
15. [Developer playbooks](#15-developer-playbooks)
16. [Documentation index](#16-documentation-index)

---

## 1. Product in one page

TenderSense is a Greek B2G commercial-intelligence platform. It is a **layered
monolith**: one FastAPI app, multiple worker processes, MongoDB as source of truth,
Qdrant for vectors, a local AI sidecar for embeddings/rerank/NER, and a configured
LLM provider for reasoning. Do not hard-code provider or model names in docs or UI.

Surfaces and personas:

| Surface | Persona | Entry |
|---|---|---|
| TenderSense supplier OS | supplier / bid team | `/today`, `/matches`, `/opportunities`, `/tenders`, `/command`, `/company-bi`, `/bid-rooms`, `/contract-rooms` |
| Authority Command Center | public authority | `/authority` |
| FundSense | supplier, institution, funder | `/fundsense` |
| InvestSense / RiskSense | advisory / investment firm | `{org}.tendersense.gr/investsense` (advisor edition) |
| Admin | platform operator | `/admin`, `/admin/impersonation` |
| Public API / MCP | developer / AI agent | `/api/v1/*`, `/mcp`, `/.well-known/*` |

Commercial rules:

- Billing plans are **Starter / Pro / Business / Enterprise** in
  `backend/core/billing/plans.py`. **Enterprise+** is a commercial label, not a
  separate billing key. Enterprise pricing is “on request”.
- `public_authority` bypasses supplier plan tiers by design.
- `fundsense_beta` / institution / Business+ opens FundSense.
- Advisor organizations (`organizations.edition == "advisor"`) open InvestSense only
  through their domain; membership is required.
- No auto-submission of offers. Drafts, prices, actions and decisions are proposals
  until a human acts.

---

## 2. Repository map

```text
backend/
  main.py                  FastAPI app, lifespan, middleware, page routes
  config.py                Pydantic settings (env-driven)
  deps.py                  auth, license, org, feature, role, section, API-key guards
  security.py              bcrypt + JWT + token-version helpers
  middleware.py            security headers, no-cache, rate limit
  tenancy.py               Host -> organization resolver
  observability.py         Sentry init (no-op without DSN)
  logging_setup.py
  api/                     thin HTTP routers (55 files)
  core/                    domain engines (crawler, matching, AI, agents, Invest, Fund, ...)
  db/                      Mongo/Qdrant shims, indexes, repositories
  models/                  Pydantic/BSON models
  utils/
frontend/
  *.html                   explicit server routes; no SPA catch-all
  static/js/               shared + page scripts (manual ?v= cache-busting)
  static/                  CSS, vendor libs, images
tests/                     255 unit-level modules; no real DB/network by default
scripts/                   operations, setup, deploy, backfills, workers
deploy/                    systemd units, nginx, install/deploy scripts
docs/                      architecture, memory, open items, security, legal
```

Measured file counts:

- `backend/`: 520 `.py` files; `backend/api/`: 59 router files.
- `frontend/`: 66 root `.html`, plus nested pages; 48 JS files.
- `tests/`: 299 test modules; **1,987 passing** at last full run.
- `scripts/`: 142 entries (ops/backfills/workers).
- Scheduler: APScheduler jobs + collector lanes; verify the live registry before
  publishing an exact count.

---

## 3. Runtime topology

**Measured host (2026-10-22):** 1 physical node, Intel Xeon W-2295, **18 cores /
36 threads**, **251 GiB RAM**, **1.7 TB NVMe**, **one NIC**. This is ample
capacity; the risk is **availability**, not throughput. Web (8300/8302),
scheduler (8301), heavy worker, local AI (8310), Mongo, Qdrant and the graph
workers all share this node. A hardware/OS failure is a full-platform SPOF.
See `docs/INFRASTRUCTURE_REALITY.md` for the written HA migration plan.

| Component | Process / port | Responsibility |
|---|---|---|
| Web A | `tendersense.service`, gunicorn 3 workers, `127.0.0.1:8300` | UI/API; `CRAWLER_ENABLED=false` |
| Web B | `tendersense-2.service`, 6 workers, `127.0.0.1:8302` | second API pool; no scheduler |
| Scheduler | `tendersense-scheduler.service`, 1 uvicorn worker, `127.0.0.1:8301` | full app + APScheduler; `CRAWLER_ENABLED=true` |
| Collector worker | `tendersense-collector.service` | heavy graph/backfill/discovery/FundSense/InvestSense jobs, one at a time |
| Matcher worker | `tendersense-matcher.service` | crawler/match queue drain, separate from scheduler |
| Heavy worker | `tendersense-heavy.service` | rematch queue, separate LLM semaphore |
| Local AI | `tendersense-ai.service`, `127.0.0.1:8310` | rerank / embed / NER; CPU only |
| NER/relations/canonicalization | `ts-ner-extract`, `ts-relations-extract`, `ts-canonicalize` | graph enrichment workers |
| Mongo | `ts-mongo`, production `127.0.0.1:27019` | source of truth |
| Qdrant | `ts-qdrant`, production `6335/6336` | vector collections |
| nginx | 80/443 | TLS, org vhosts, catch-all reject, proxy to 8300 |

**Critical topology rules**

1. The scheduler must run in **one** process only. Web units deliberately set
   `CRAWLER_ENABLED=false`; do not start APScheduler in every worker.
2. `tendersense-scheduler` is the process that owns jobs. `/api/crawler/status`
   called against a web worker can legitimately say `running: false`; query the
   scheduler process (8301) or inspect the service.
3. `tendersense-heavy` is separate because rematch is LLM-heavy and must not block
   web requests. It resets stale `running` jobs to `pending` on boot.
4. `/api/health` is served by web; the watchdog checks 8300. Health returns HTTP 200
   even when `status="degraded"` — parse the JSON body.
5. Org vhosts are generated by `scripts/provision_org.py`; `TRUSTED_HOSTS` must
   include the new host/wildcard or requests may be rejected.

Production ports may differ from local defaults. Always read `.env.production` on
the server, not the code defaults.

---

## 4. Local development

Prerequisites: Python **3.11+** (CI/server use 3.12), MongoDB 7, Qdrant, Tesseract
with Greek data for OCR, Playwright Chromium for JS-rendered ingestion.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .[dev]
python -m playwright install chromium
Copy-Item .env.example .env   # then replace placeholders; template is stale, see below
docker compose up -d mongo
uvicorn backend.main:app --reload --port 8000
```

Required settings to boot: `APP_SECRET_KEY` (>=16 chars, not a placeholder) and
`LLM_API_KEY`. `get_settings()` is cached; tests that import `backend.main` need a
`.env` or env vars.

Optional local services:

- Qdrant: no service in `docker-compose.yml`; set `QDRANT_URL` explicitly.
- Local AI: `python scripts/run_local_ai.py` (127.0.0.1:8310).
- Standalone frontend dev proxy: `frontend_server.py` on 5173 (not the production
  server; it has an incomplete route table).

**Environment templates:**

- Both templates now use **local multilingual embeddings**, 720-minute JWT,
  30-minute Diavgeia and deterministic support; legacy embedding-provider flags
  are explicitly disabled.
- Production Mongo/Qdrant ports differ from code defaults; verify `.env.production`
  on the host, not the template.
- `RATE_LIMIT_AUTHENTICATED_PER_MIN`, `LLM_PAUSED` and `LLM_DAILY_BUDGET_EUR` are
  still worth checking during a deploy.
- Legacy embedding provider is rollback-only; production uses the configured
  self-hosted multilingual embedding and reranking stack. Refer to runtime
  configuration, not model names in this handbook.

Dependency caveat: `sentence-transformers`, `torch`, `transformers`, `gliner` are
imported lazily and are **not** in `pyproject.toml`; local AI uses separate venvs in
production. A plain `pip install -e .[dev]` is not enough for local embeddings/NER.

Frontend caveat: `frontend/static/js/alpine.min.js` is referenced by many pages and
is present in the working tree (44,659 bytes, copied from production), but is still
**untracked until committed**. Commit it so fresh checkouts do not 404 the framework.

---

## 5. Startup and request lifecycle

`backend/main.py` creates FastAPI with `/api/docs`, `/api/redoc`,
`/api/openapi.json` and a lifespan that:

1. loads settings and initialises Sentry (no-op without `SENTRY_DSN`);
2. pings Mongo and ensures indexes — **failures are logged but do not abort boot**;
3. marks stale crawler runs, rematch jobs and agent leases as interrupted/expired;
4. starts APScheduler if `CRAWLER_ENABLED`;
5. resumes stuck ingestion/knowledge sessions;
6. on shutdown closes scheduler, HTTP clients and Mongo.

Middleware order (outermost first after Starlette wraps it):

```text
no_cache_html
  -> RateLimitMiddleware
    -> SecurityHeadersMiddleware
      -> [TrustedHostMiddleware when configured]
        -> CORSMiddleware
          -> _noindex_app_pages
            -> ExceptionMiddleware
              -> router
```

- `no_cache_html` sets `Cache-Control: no-store` and
  `Vary: Authorization, Cookie` on **every `/api/` response**, and no-cache on HTML
  and `/static/`. This is deliberate: prevents cross-account cache leaks.
- Rate limiting prefers shared Mongo counters (`rate_limits`) and falls back to
  in-memory per process when Mongo fails. Anonymous 120/min/IP; authenticated
  600/min/token; login 5/min/IP plus failed-email lockout.
- Security headers include CSP with `unsafe-inline`/`unsafe-eval` (Alpine/GTM);
  this is a known residual.
- Generic exception handler: full trace server-side; generic Greek 500 in production.

**Page routing is explicit.** `main.py` registers every HTML page. There is no SPA
catch-all. Add a route when adding a page. `/` is host-aware: org host serves
`login.html`, platform host serves `landing.html`. `/chat` 307-redirects to
`/command`; advisor `/today` redirects to `/morning`.

Health:

- `/api/health` is public and returns 200 even when degraded.
- Degraded if Mongo/Qdrant unhealthy, critical/stale jobs, or pending queue > 5000.
- `/api/health/full` is admin-only.
- The scheduler status is not part of `overall` because web workers do not own it.

---

## 6. Auth, tenancy, plans and keys

### Passwords and JWTs

`backend/security.py`:

- bcrypt cost 12; input truncated to 72 UTF-8 bytes.
- JWT HS256, payload `sub`, `iat`, `exp`, `tv` (token version).
- `decode_token` raises `ValueError` on any JWT error.
- Config default TTL **720 minutes (12 h)**. Environment may override; do not assume
  a single TTL across deployments.

`deps.get_current_user`:

- validates ObjectId subject, optional impersonation claims, token version against
  `users.token_version`, and lazy license expiry;
- supports audited impersonation (`imp`, `imp_id`); re-validates the audit record and
  admin status on every request;
- adds runtime `impersonated_by`.

`POST /api/auth/logout` increments `token_version` unless impersonating, invalidating
**all** existing JWTs for the user. Password reset and change do the same. There is no
per-device session table or denylist.

### Guards

| Guard | Semantics |
|---|---|
| `require_active_license` | admin bypass; otherwise active + unexpired license, else 402 |
| `require_admin` | `is_admin`, else 403 |
| `require_supplier` | blocks `public_authority` |
| `require_authority` | exactly `public_authority` |
| `require_feature(key)` | plan feature; 402 `upgrade_required` |
| `require_section(section)` | business role section; 403 `role_forbidden` |
| `require_bi_report(report)` | BI entitlement |
| `require_fundsense_beta` | admin / beta / institution / Business+ |
| `require_org` | active org + membership; **no admin bypass** |
| `require_investsense` | active advisor org + membership; **no admin bypass** |
| `require_obsidian_vault` | feature/admin/institution; export handlers then require admin |

Role/plan gotchas:

- `has_feature` bypasses plans for admins **and public authorities**.
- `require_section` resolves the role for the current Host organization and
  **denies non-members of that org**; it does not fall back to another tenant's
  role. There is no admin bypass by design. A member with no role still gets all
  sections (off-by-default).
- `role_for_user(user_id, org_id=...)` is now org-scoped. Platform pages without
  an org keep the legacy first-membership behavior; tenant pages must pass the
  resolved org.
- No role/unknown role → all sections (off-by-default access).

### Tenancy

`backend/core/tenancy.py` resolves Host → active org with a 60s TTL cache and
fail-open on errors. `current_org` only resolves; `require_org`/`require_investsense`
enforce membership. `TRUSTED_HOSTS=*` in production means the app does not block Host
spoofing; data access still requires membership, but public org context/branding can
be selected by Host.

Data scoping:

- Legacy supplier collections are **user-scoped** (`user_id`): catalogs, matches,
  drafts, watchlist, chat/ingestion sessions, reports (reports may be shared/global).
- InvestSense collections are **org-scoped** (`org_id`) by construction.
- Global datasets: tenders, authorities, market graph, KIMDIS, sanctions, events.
- Repositories do not inject tenant filters; every query must add them.

### Plans and features

`backend/core/billing/plans.py` is the source of truth.

| Plan | Features | AI actions | API calls | Bid rooms | Graph nodes |
|---|---|---|---:|---:|---:|
| starter | none | 100 | 0 | 5 | 0 |
| pro | compliance, telegram, agent_events, exports | 400 | 0 | 25 | 100 |
| business | pro + market_intelligence, project_graph, scout, company_bi, api_access, fundsense_bridge | 2000 | 20k | ∞ | ∞ |
| enterprise | business + custom_onboarding, webhooks, capital_allocation, obsidian_vault | ∞ | 100k | ∞ | ∞ |

Unknown plan falls back to starter. Enterprise price is `None`; self-service quote
must raise.

### API keys

Two systems share `api_keys`:

- legacy user keys (`core/agent/api_keys.py`), scopes `read:events`,
  `read:projects`, `write:feedback`, max 10/user;
- org keys (`core/investsense/api_keys.py`), SHA-256, 5,000 starter credits,
  `org_api_credits`, atomic spend.

`deps.api_key_dependency` tries legacy then org keys. Legacy usage counters are
incremented before the limit check (rejected calls still count). Org keys do not run
plan scope checks in that dependency. MCP `tools/list` and `tools/call` both spend a
credit; `initialize`/`ping` are free. Treat `v1_external_feedback` user ownership as
a review item.

### Impersonation

`core/admin_impersonation.py`: admin-only, target cannot be admin, reason 10–500
chars, 15-minute JWT, audited `admin_impersonations`, revocable, every request
re-validated. Password change is blocked while impersonating. Logout during
impersonation does not revoke the target’s account.

---

## 7. Data layer

Mongo:

- Motor client, `tz_aware`, pool 30, 5s selection timeout.
- `ensure_indexes()` is idempotent, runs at startup, create/drop only; not a migration
  framework.
- Runtime examples: `tenders(source, source_id)` unique, `matches(tender_id, product_id)`
  unique, `users.email` unique, `org_members(org_id, user_id)` unique, TTL on
  `rate_limits`, `job_leases`, `auth_rate`, `invest_cache`.

Qdrant shim (`backend/db/chroma.py`):

- Collections: `catalog_products`, `catalog_source_chunks`, `tenders`,
  `tender_pdf_chunks`, `cpv_codes`, `pre_tender_docs`, FundSense collection.
- Chroma string IDs → UUID5; original ID in payload.
- Query score → distance `1-score`; collection auto-created on first upsert.
- **Fail-soft:** Qdrant errors return empty/0, not exceptions. An outage looks like
  “no vectors/no matches”.
- Qdrant client is synchronous; some call sites use `asyncio.to_thread`, others do
  not — blocking risk.

Main collections by domain:

- Procurement: `tenders`, `contracting_authorities`, `kimdis_*`, `tender_awards`,
  `tender_participants`, `projects`, `crawler_runs`, `crawler_pending_tenders`.
- Catalog/matching: `catalogs`, `catalog_profiles`, `matches`,
  `match_feedback_events`, `drafts`, `bid_outcomes`, `supplier_economics`,
  `deadline_reminders`, `usage_counters`, `engagement_events`, `chat_sessions`.
- Auth/ops: `users`, `organizations`, `org_members`, `licenses`, `license_keys`,
  `purchase_requests`, `password_resets`, `rate_limits`, `job_leases`,
  `admin_impersonations`, `api_keys`, `org_api_credits`, `onprem_installs`.
- Agent OS: `events` (global append-only ledger; docs may call it `event_ledger`),
  `typed_actions`, `predictions`, `agent_events`, `webhooks`, `modules`,
  `agent_reports`, `future_twins`, `twin_relevance`, `relevance_verdicts`,
  `scout_state`, `scout_users`.
- Market/graph: `market_companies`, `market_edges`, `market_graph_edges`,
  `market_entities`, `entity_canonical`, `entity_registry`, `b2g_ontology`,
  `market_quotes`, `market_price_bars`, `market_explanations`,
  `market_early_warnings`, `market_move_predictions`.
- Invest: `invest_advisory_clients`, `invest_mandates`, `invest_signals`,
  `invest_financials`, `invest_financials_meta`, `invest_memory`,
  `invest_portfolio_items`, `invest_portfolio_alerts`, `group_entities`,
  `invest_cache`, `invest_companies`, `model_registry`.
- Fund: `fs_opportunities`, `fs_funded_projects`, `fs_project_twins`,
  `fs_proposals`, `fs_institutions`, `fs_semantic`.
- Intel/dark: `dark_signals_raw`, `dark_whisper_syntheses`,
  `dark_whispers_dormant`, `intel_keyword_sets`, `intel_watch_hits`.
- Knowledge/inbox: `product_knowledge_documents`, `ingestion_sessions`,
  `inbox_documents`, `company_profiles`.

ObjectIds are serialized by `models/base.py:PyObjectId`. JSON clients receive
24-hex strings; Mongo queries need `ObjectId`. Mixed string/ObjectId comparisons are
a recurring bug source (graph v5 incident).

---

## 8. Backend module map

### API layer (`backend/api/`)

55 routers mounted in `main.py`; each is thin. Full table in §9.

### Core layer — where to look

| Area | Key files / entrypoints |
|---|---|
| Crawling | `core/crawler/service.py`, `isupplies.py`, `diavgeia.py`, `kimdis*.py`, `eshdis.py`, `ted_crawler.py`, `funding_calls.py`, `deliberations.py`, `identifiers.py`, `pending_queue.py`, `lifecycle.py`, `scheduler.py` |
| Catalog ingestion | `core/ingestion/service.py`, `pdf_extractor.py`, `web_scraper.py`, `chat_extractor.py`, `normalizer.py`, `canonicalizer.py`, `synonym_generator.py`, `cpv_suggester.py`, `gemi_autopilot.py` |
| Matching | `core/matching/engine.py`, `service.py`, `domain_firewall.py`, `local_reranker.py`, `pending_queue.py`, `rematch_queue.py`, `quick_match.py`, `verify_pending.py`, `evidence.py` |
| Shared AI | `core/ai/llm_client.py`, `match_gate.py`, `relevance_gate.py`, `domain_*.py`, `verdict_store.py`, `tender_summary.py`, `draft_synthesizer.py` |
| Per-tender agents | `core/agents/*` (analyzer, price, compliance, package, bid/no-bid, competitors, deep research, proposal drafter, auto_runner) |
| Kalchas / Agent OS | `core/agent/service.py`, `tools.py` (~85 tool specs), `context.py`, `event_ledger.py`, `typed_actions.py`, `future_twin/*`, `project_graph.py`, `proactive.py`, `win_plan.py`, `win_simulator.py` |
| InvestSense | `core/investsense/*` (88 files): clients/mandates, companies, financials, risk, portfolio, group, trade, placement, meaning, dark web, sources, licensing, roles |
| FundSense | `core/fundsense/*` (35 files): catalog, discover, eligibility, compiler, projects, twins, consortium, institutions, outcomes, sectors, sources |
| Market/graph | `core/market/*`, `core/market_graph/*`, `core/semantic/*`, `core/scout/*` |
| Company BI | `core/company_bi/*`, `core/bi/*` |
| Documents/OCR | `core/documents/pdf_extractor.py`, `ocr.py`, `tender_fulltext.py`, `project_docs.py`, `pre_tender_index.py` |
| Knowledge | `core/knowledge/panoptis.py`, `qa.py`, `core/product_knowledge/*` |
| Intel | `core/investsense/intel_watch.py`, `darkweb*.py`, `dark_triage.py`, `darkwhisper.py` |
| Ops/jobs | `core/jobs/runtime.py`, `leases.py`, `core/rate_limit.py`, `core/tenancy.py`, `core/observability` |
| Models/DB | `backend/models/*`, `backend/db/repositories/*`, `backend/db/indexes.py` |

For function-level entrypoints, search the API route or the scheduler job; each
feature has one thin API and one core service.

---

## 9. API router map

All routers are mounted in `backend/main.py`. Guard legend: `A` current user,
`L` active license, `S` supplier, `AU` authority, `ADM` admin, `ORG` org membership,
`INV` InvestSense membership, `F:x` feature, `SEC:x` section, `BI:x` BI report,
`FS` FundSense, `V` vault.

| Router file | Prefix | Purpose / notable endpoints | Guards |
|---|---|---|---|
| `actions.py` | `/api/actions` | typed action inbox, approve/reject | A |
| `admin.py` | `/api/admin`; `/api/onprem` | users, licenses, keys, purchases, impersonation, ops health, matcher quality, dedup | ADM; onprem heartbeat HMAC |
| `admin_organizations.py` | `/api/admin` | org CRUD, domains, members, edition, provision | ADM |
| `agent_events.py` | `/api/agent` | events, win plans, twins, radar, review queue, actions, supplier profile/economics | F:agent_events + A/S |
| `agents.py` | `/api/agents` | per-tender analyze/pricing/draft/compliance/package/bid/competitors/deep research | A |
| `analytics.py` | `/api/analytics` | pipeline, trend, top authorities | A |
| `api_access.py` | `/api` | org API keys/credits | ORG |
| `api_v1.py` | `/api/v1`, `/mcp` | public data API + MCP; X-API-Key; 1 credit per data call | key |
| `auth.py` | `/api/auth` | register/login/logout/me/redeem/trial/packages/purchase/reset/change-password | public/A |
| `authorities.py` | `/api/authorities` | public authority list/get | public |
| `authority.py` | `/api/authority` | authority overview/profile/backfill/twin/export/benchmarks | AU |
| `awards.py` | `/api/awards` | funding calls, TED render, award search/decision/by-org | A/public |
| `bi.py` | `/api/bi` | 11 BI reports + narrators | SEC:Intelligence + BI |
| `bid_rooms.py` | `/api/bid-rooms` | rooms/templates/autofill/versions/team/tasks/transition | S |
| `billing.py` | `/api/billing` | plan | A |
| `calendar_export.py` | `/api/calendar` | deadlines `.ics` | A |
| `capabilities.py` | `/api/capabilities` | capabilities/qualification/partners/catalog mapping | S |
| `catalogs.py` | `/api/catalogs` | list/profile/recompute/roots/bulk/update/delete/CPV/restore | A |
| `chat.py` | `/api/chat` | SSE stream, context, tools, sessions | A |
| `cockpit.py` | `/api/cockpit` | cockpit snapshot | A |
| `company.py` | `/api/company*` | company card/discovery/lookup/autocatalog/save | L |
| `company_bi.py` | `/api/company-bi` | funnel/portfolio/optimizer/backtest/consultant/intel | SEC:Intelligence + F |
| `contract_rooms.py` | `/api/contract-rooms` | obligations/payments/guarantees/transition | SEC:Workspaces + S |
| `crawler.py` | `/api/crawler` | status; admin triggers/cancel | A/ADM |
| `data_quality.py` | `/api/data-quality` | report | A |
| `drafts.py` | `/api/drafts` | list/generate/get/update/delete | S |
| `drawer.py` | `/api/drawer` | universal entity drawer + decide | L |
| `early_signals.py` | `/api/early-signals` | early signals | L |
| `export_vault.py` | `/api/export` | vault/notes/verify; handlers admin-only | V then ADM |
| `exports.py` | `/api/exports` | matches/tenders export | F:exports |
| `fundsense.py` | `/api/fundsense` | 33 funding endpoints: bridge, opportunities, twin, eligibility, catalog, semantic, assistant, call rules, outcomes, joint, institution, dashboard, alerts, sectors, partners, projects, proposals | SEC:Χρηματοδότηση + FS |
| `graph.py` | `/api/graph` | graph/replay/review queue/related tenders; unified edges/entity/path/quality/brief/model/preview/outcomes | F:project_graph + SEC:Intelligence |
| `health.py` | `/api/health` | health; full admin | public/ADM |
| `inbox.py` | `/api/inbox` | upload/list/get/delete procurement docs | L |
| `ingestion.py` | `/api/ingestion` | PDF/website/chat/GEMI sessions, preview/approve/delete | A |
| `intel.py` | `/api/intel` | market/targeting/anomalies/darkroom/tender intel | SEC:Intelligence |
| `intel_watch.py` | `/api/intel/watch` | sets, profile draft, flags, hits, run | A |
| `investsense.py` | `/api/investsense` | 114 routes: clients/mandates/companies/signals/financials/risk/portfolio/group/trade/placement/decisions/ontology/lineage/meaning/watchtower/cyber/telegram | INV |
| `knowledge.py` | `/api/knowledge` | Panoptis upload/search/ask; product knowledge docs/link/reprocess/stats | SEC:Company Knowledge |
| `margin.py` | `/api/margin` | invoices/projects/timesheet/changes/price watch/summary | A |
| `matches.py` | `/api/matches` | list/stats/rematch/get/intelligence/feedback/outcome | S |
| `morning.py` | `/api/morning` | briefing + meaning | A |
| `nav.py` | `/api/nav` | badges | A |
| `opportunities.py` | `/api/opportunities` | refresh/status/cancel/list | S |
| `playbook.py` | `/api/playbook` | battlecard, proposal QA, post-mortem | A |
| `portfolio_sentinel.py` | `/api/portfolio` | shock, sentinel feed, monitor | A |
| `public.py` | `/api/public` | coverage/stats/model governance/data quality/status/accuracy/org context | public |
| `semantic.py` | `/api/semantic` | summary/entity/search | F:market_intelligence + SEC:Intelligence |
| `settings.py` | `/api/settings` | notifications, bid floor, economics, match settings, test/run | A |
| `simulate.py` | `/api/simulate` | history/Monte Carlo/bid/pipeline | A |
| `target_radar.py` | `/api/target-radar` | company search/target radar | A |
| `tenders.py` | `/api/tenders` | list/get public; summary A | public/A |
| `today.py` | `/api/today` | daily briefing/scout explain | A |
| `v1.py` | `/api/v1` | public OS API: events/projects/webhooks/modules/keys; module actions | L + F / ORG / key |
| `watchlist.py` | `/api/watchlist` | items/feed/read | A |

Known routing issues:

- `GET /api/investsense/portfolio` is declared twice (`investsense.py:960` and
  `:1327`); FastAPI uses the first, the second handler is unreachable.
- Include-level guards apply even to routes without their own dependency.
- Guards run before body validation: wrong role → 403, not 422.

---

## 10. Core feature flows

### 10.1 Crawl → index → match

```text
crawlers (iSupplies/Diavgeia/KIMDIS/ESHDIS/TED/funding/...)
  -> tender_repo.bulk_upsert_tenders (changed-only)
  -> crawler_pending_tenders / identifiers / pre-tender docs
  -> pending drain (every 2') -> Qdrant vector index
  -> match_tenders (tender-driven) / rematch_user (product-driven)
  -> engine score + AI gate -> matches (persist threshold)
  -> notifications / today / matches UI
```

`tender_repo` merges non-destructively; identifiers create the KIMDIS chain; pending
queues are bounded; matching is deterministic-first with AI adjudication.

### 10.2 Catalog onboarding

PDF/website/chat/GEMI → extraction (pdfplumber/pypdf/OCR or HTTP/Playwright) →
normalizer/canonicalizer → synonyms → CPV → approval → `catalogs` → Qdrant index →
catalog scan → rematch queue → matches. Every product keeps AI generation metadata
and human approval.

### 10.3 Per-tender agents / Playbook

`api/agents.py` + `core/agents/*` write `agent_reports` keyed by tender/kind/user.
Tender detail tabs add:

- **Proposal QA** (`api/playbook.py`): 12 deterministic checks over the user's Draft
  Package; score/blockers/warnings; no LLM.
- **Post-mortem**: read-only over match/outcome/feedback; lessons by CPV/authority.
- **Battlecard**: public contract prices, competitors, schemes, winning patterns.
- **Win Plan**: standard actions, owners, due dates, readiness projection; price
  target uses Battlecard only if already computed.

These are **tender-detail tabs**, not InvestSense tabs. Do not look for them under
`investsense.html`.

### 10.4 Kalchas / Agent OS

- `api/chat.py` streams SSE from `core/agent/service.py`; tools live in
  `core/agent/tools.py` (~85 specs).
- `core/agent/context.py` resolves surface/path/entity; `/api/chat/context` returns
  the badge context.
- Surfaces: `tendersense`, `investsense` (Invest/Risk), `company_bi`, `fundsense`,
  `authority`, admin. The drawer can override the entity via `ts_last_entity`.
- `core/agent/proactive.py` runs from scheduler every 30 min; creates max 5 items,
  2h cooldown, welcome top-3 once, marks seen.
- Event ledger is `events`, append-only hash chain; typed actions are proposals.

### 10.5 InvestSense / RiskSense

Org-scoped advisor OS. Tabs: Signals, Weekly, Map, Companies, Portfolio, Group,
Deal Radar, Sentinel, Intel Watch, XAA, Surety, Trade Credit, Deal Rooms, Clients,
Mandates, FDI, API, Governance.

- `core/investsense/service.py` documents the org-scoping rule.
- Group Entities (`group.py`) are org-scoped; totals are **Greek parent + subs only**,
  not accounting consolidation; foreign/participation/merged are excluded from totals.
- Portfolio (`portfolio_companies.py`) is separate from Group: Greek companies with
  graph data; foreign entities stay in Group. Deep link `#portfolio` must call
  `loadPortfolio` in init.
- Intel Watch is a profile layer over `dark_signals_raw`; no default profile; hits
  are OSINT, “pros dierevnisi”, no p_win/EV change.
- Space Hellas is the live advisor/reference tenant; see `PROJECT_MEMORY` for IDs and
  amounts. Do not hardcode tenant data in code or the public guide.

### 10.6 FundSense

`api/fundsense.py` + `core/fundsense/*`; 6h source ingestion; discover/eligibility/
twins/compiler v2/outcomes. `?lang=el|en` on all calls; institution segment. The
compiler now has AI sections/evidence map/placeholders; keep the “PROCHEIRO” rule.

### 10.7 Dark Room / Intel Room

- `dark_signals_raw` is the isolated dirty pool; never mix with verified data.
- Dark Room (`/darkroom`, tab dark) shows raw stats/signals/syntheses for operators;
  tenant mode shows only Intelligence Reports.
- Intel Room (`/darkroom?tab=intel`, InvestSense tab, Company BI section) is
  org-scoped: profiles → hits with matched terms/credibility/source/LLM verdict.
- Scheduler `intel_watch` runs **every 30 minutes** (not 15). `darkweb_cycle` runs
  every **3 hours**. `isupplies_active` is the 15-minute job.
- Profile limits: 40 keywords, 12 entities, 10 exclusions; lookback 14 days; 3,000
  signals/scan; min length 3 for keywords (so bare `5G` is dropped; use `δίκτυα 5G`).
- **Competition evidence:** `/api/intel/competition` aggregates mapped
  `tender_participants` groups (count/winners/names/ADA); the Intel Room card
  is read-only and shows only groups with >=2 participants. Tender drawers use
  the same facts via `participation_facts`. Never infer missing participants.

### 10.8 Market graph / Company BI / Authority

- `core/market_graph/build.py` daily; ranks decay/PageRank; GEMI owners; tender graph.
- Company BI reads user matches/economics/outcomes and KIMDIS; 11 BI reports are
  materialized.
- Authority Command Center is read-only + graph corrections; no supplier plan tiers.

### 10.9 Bid/Contract Rooms

Bid Rooms: workflow, team, tasks, versions, templates, autofill. Contract Rooms:
obligations/payments/guarantees/transition. Both are supplier-scoped.

Participation extraction (`core/company_bi/participation_job.py`) feeds
`tender_participants` from public award/contract documents. Keep JSON output
`max_tokens` generous (4k) ? 1.2k truncated long quotes and failed 70% of a
batch. Scheduler runs every 3h with a budget of 60.

### 10.10 Unified cross-graph / evidence layer

- `graph_edges` is an **additive federation** over procurement, market, tender,
  project, semantic, ownership and intel graphs. Source graphs are unchanged.
- Core: `backend/core/graph/` (`schema`, `adapters`, `builder`, `query`,
  `brief`, `match_evidence`, `model`, `preview`, `outcomes`, `rolling`,
  `verify`). Read APIs: `/api/graph/unified/{edges,entity,path,quality,brief,
  model,preview,outcomes}`.
- UI surfaces: `/graph` Unified panel; Matches **Graph evidence** modal;
  Opportunities evidence on the first 25 rows; Radar/Risk/Intel paths only when
  a relation exists.
- **Group Brief** is public-contract evidence only, not turnover or private
  activity. Always show the observed period. Top-authority concentration is a
  **risk** finding, not a strength. Never compare raw group totals as size.
- **Model/preview guardrail:** artifact status is `validated_experimental`,
  `production_ready=false`, production predictions disabled; Research Preview
  is rank-only, allowlist-gated and not an automated decision. Segment
  validation on 2026H1 found **659/717 segment gates failing** (high-prevalence
  authorities/CPV divisions); aggregate Brier alone is not enough. Outcome
  readiness is below the promotion threshold.
- **Kalchas:** read-only `unified_graph` tool (`quality|entity|path|brief|
  model|outcomes|preview`) and system-manifest/changelog entries. No graph
  writes or automated decisions.
- **Shadow predictions:** successful Research Preview calls log the top-10
  candidates to `graph_prediction_ledger` (company/authority/model/rank/day,
  org-scoped). The daily `graph_outcomes` job resolves them after grace/horizon
  against future `AWARDED_CONTRACT_TO` edges. Ledger readiness is separate
  from user feedback; both are exposed by `/unified/outcomes/readiness`.
- **Weekly model health:** Monday 06:00 `graph_model_health` persists a report
  in `graph_model_health_reports`; admin-only
  `GET /api/graph/unified/model/health` returns the latest snapshot with active
  model, candidate, readiness, segment failures and promotion blockers.
- **Bid-outcome integrity:** `bid_outcome_repo.REAL_OUTCOMES_FILTER` excludes
  `demo: true` from counts/benchmarks/post-mortems. Audit (29/10): 253 total,
  252 demo, 1 real; no win/bid model until real outcomes accumulate.

---

## 11. Scheduler and jobs

`backend/core/crawler/scheduler.py` uses APScheduler, `Europe/Athens`,
`max_instances=1`, coalesce. Scheduler runs only in the 8301 process.

Current important schedules:

| Job | Interval / trigger | Notes |
|---|---|---|
| `isupplies_active`, `diavgeia_active`, `kimdis_active`, `eshdis_active` | 15 min | crawlers |
| `pending_drain` | 2 min | bounded index/match |
| `enrich_details` | 30 min | detail enrichment |
| `intel_watch` | **30 min** | all active Intel profiles |
| `graph_cycle` | **3 h** | CPU/IO-heavy graph enrichment |
| `darkweb_cycle` | **3 h** | signal collection |
| `euro2day`, `xa_announcements`, `financials_backfill` | 30 min/6h | feeds |
| `scout` | 2.5 h | pre-tender |
| `watchtower_refresh` | 2 h | world events |
| `market_prices` etc. | evening | XAA explained/early warnings |
| `kimdis_opendata` | 05:15 | cron + catch-up |
| `portfolio_snapshots` | 24 h | Company BI trend |
| `ml_retrain` | Sun 05:00 | discount model |

Heavy queue (`core/jobs/runtime.py`): lanes, priority (user-facing > syncs >
scheduler), coalescing, timeouts, DB leases. When
`COLLECTOR_WORKER_ENABLED=true`, the scheduler removes the heavy analytics jobs
and `scripts/run_collector_worker.py` owns them in `tendersense-collector`.
Scheduler catch-up is stale-aware: daily jobs such as `bi_compute` run after a
restart only if their last success is older than their interval. Do not add a job
that runs the same work in web workers.

Freshness audit command (run before a demo/release):

```bash
cd /var/www/tendersense
.venv/bin/python scripts/data_freshness_audit.py
```

Scheduler observability:

- A daemon heartbeat thread writes `storage/tendersense_scheduler_heartbeat`
  every 30s, independent of the event loop. A blocked CPU job therefore does not
  trigger a false watchdog restart; a dead process still leaves a stale file.
- Recurring jobs are staggered after boot to avoid a synchronized 15/30-minute
  burst.
- `/api/crawler/status` on the scheduler process (8301) returns jobs/next run.
- `/api/health` includes critical/stale job state but not scheduler ownership.
- Logs: `journalctl -u tendersense-scheduler`; APScheduler “executed successfully”.
- If a job finds no new hits, `intel_watch` may not log a `scheduler: intel watch`
  line; check hits/DB and job execution, not only custom logs.

---

## 12. Frontend architecture

### Pages

- **Public/marketing**: landing, os, revenue-os, authority-os, advisors, pricing,
  modules, docs, developers, evidence, data-coverage, data-quality, accuracy, status,
  model-governance, about, contact, terms, privacy, en, blog.
- **Auth/commerce**: login, forgot/reset, activate, buy, onboarding.
- **Supplier app**: app/catalog, today, watchlist, inbox, tenders, tender, matches,
  opportunities, radar, capabilities, knowledge, drafts/draft, bid/contract rooms,
  cockpit, overview, command, insights, company-bi, graph, projects, proposal,
  awards, darkroom, settings, guide, vault, developer.
- **Portals**: fundsense, investsense, authority, admin, admin-impersonation.

`main.py` has explicit routes; no SPA fallback. `/pricing` 307 to `/#pricing`.
Advisor `/today` → `/morning`; `/chat` → `/command`.

### Shared JS

- `api.js` — `tsApi` Bearer/no-store/402 upgrade modal/401 verification;
  `tsLogout` clears `ts_*`/sessionStorage/cache and calls `/api/auth/logout`;
  surface/path helpers. Most pages use it.
- `nav.js` — role-aware sidebar; premium advisor branch with
  **InvestSense/RiskSense**, **TenderSense**, **FundSense** accordions;
  TenderSense is grouped into **Pipeline / Workspaces / Intelligence /
  Company Knowledge** for Enterprise+; badges, palette, full menu, agent bell,
  mobile off-canvas. 24 pages load it.
- `chat.js` — SSE, context badge, sessions, tool renders.
- `drawer.js` — universal entity drawer, `ts_last_entity` handoff.
- `ui.js` — formatting; missing it breaks Alpine expressions on morning/investsense.
- `darkroom.js`, `company_bi_intel.js` — Intel Room UIs.
- `company_bi.js`, `insights.js`, `matches.js`, `opportunities.js`, `tender.js`,
  `command.js`, `fundsense.js`, `graph.js`, `kalchas_panel.js`,
  `kalchas_brief.js`, `investsense` inline Alpine. `matches.js` owns the
  per-match Graph evidence modal; `graph.js` owns the Unified panel/brief.

### Frontend invariants

- No bundler. Update every HTML `?v=` when changing shared JS. Current key
  versions: `nav.js?v=20261029-nav1`, `graph.js?v=20261028-graph4`,
  `matches.js?v=20261028-graph4`; verify the rest in the HTML before changing.
- `alpine.min.js` is present but untracked; commit it before a fresh checkout.
- Hash-tab pages (`investsense`, `darkroom`, `tender`) need explicit init/hashchange
  handling; `#portfolio` once failed because it was missing from the init list.
- Premium advisor sidebar has no search/full menu; accordions are closed by default;
  TenderSense uses the same family labels as Enterprise and “Group” is a tab, not
  a sidebar link.
- Several pages intentionally have no `nav.js` (authority, fundsense, investsense,
  darkroom, graph, bid/contract rooms, proposal, admin). Do not add duplicate nav
  without checking the page shell.
- Admin has its own `_fetch`; it does not use `tsApi`/server logout. The guide portal
  logout is also client-only; see known gaps.

---

## 13. Recent work (19–29 Oct 2026)

This is the change set a returning developer must know. Verify each in code before
changing.

### Unified graph / Enterprise+ sidebar (28–29 Oct 2026)

- Additive `graph_edges` federation + `/api/graph/unified/*`; `/graph` Unified
  panel, Group Brief, Research Preview and model-status badge.
- Matches Graph evidence button/modal; Opportunities evidence on first 25 rows;
  Radar/Risk/Intel paths where a relation exists.
- Group Brief shows public-contract period and treats top-authority concentration
  as risk, not strength.
- Enterprise+ TenderSense accordion grouped into Pipeline / Workspaces /
  Intelligence / Company Knowledge.
- Kalchas read-only `unified_graph` tool and live manifest/changelog entries.
- Model artifact remains `validated_experimental`, `production_ready=false`;
  production predictions disabled. Outcome readiness below promotion threshold.

### Security/session hardening

- **CSP report-only (22/10):** every response carries a report-only policy without
  `unsafe-eval`; `/api/public/csp-report` logs violations (204). Enforcing policy is
  unchanged until reports are reviewed.
- Server-side logout via `users.token_version`; reset/change revoke all sessions.
- JWT default **12h** (`720` min); no-store + `Vary` on all `/api/`; shared Mongo
  rate limits; 12h tokens; strict org/role guards.
- Audited 15-minute impersonation (`/admin/impersonation`, `core/admin_impersonation.py`);
  no admin bypass for `require_org`/`require_investsense`; agent reports user-scoped.
- Frontend clears all `ts_*`/sessionStorage; account-switch cache bug fixed.
- Tests: `test_auth_session_security.py`, `test_agent_report_isolation.py`,
  `test_tenant_isolation_strict.py`, `test_session_isolation.py`.
- **Critical code fixes (22/10):** org-scoped `role_for_user` + `require_section`;
  SSRF redirect validation; API-key quota check before increment; duplicate
  InvestSense portfolio route moved to `/portfolio/pursuits`; `/guide` logout now
  server-side. Full suite still green after these changes.
- **Operational fixes (22/10):** scheduler heartbeat + watchdog auto-restart;
  staged deploy upload/MD5 before live copy; Qdrant error tracking, health
  `last_error`, and matching fail-loud; event-ledger audit (public/global, no
  tenant fields); CSP report-only.
- **Isolation fixes (22/10):** morning AI cache is per-user; drawer dark-intel hits
  are current-org/member scoped; private ledger events are excluded from v1/graph
  APIs and webhooks; Intel `delete_set` verifies ownership before deleting hits;
  `functions/run` cannot override `user_id`; InvestSense API-key create/revoke/
  credits are owner/admin only; **Decision ontology/`ontology_object` now requires
  the current org**; **chat context/tools now use the Host org** (memory, decisions,
  mandate creation); **Authority project feedback/twin checks ownership**;
  **agent-report defaults to shared-only when `user_id` is omitted**; **v1 key
  create/revoke is owner/admin only**; **Decision writes are org- or user-scoped**;
  **decision lineage filters agent reports to the current user/shared**. Full suite
  **1773 passed**. **Org-specific webhooks:** org-scoped registrations now receive
  private payment/typed_action_proposal events for their own org_id; legacy
  user registrations remain public-only. No cross-tenant data path was found in the
  audited scope.


### Intel / Dark Room

- **Greek media source expansion (22/10):** 20 Greek/Google News feeds; a one-off
  ingest inserted 69+24+16 signals and produced **16 relevant Space Hellas hits**
  (H1 results, bond loan, defence/digital-integrator, archaeology/ticketing).
  Direct Capital/Economico feeds are unavailable, so Google News site feeds cover
  them. Future work: profile-driven live queries (no hardcoded customer query).

- `intel_watch.py`, `api/intel_watch.py`, `darkroom.html/js`,
  `company_bi_intel.js`, InvestSense Intel tab.
- Profile builder (free-text → LLM draft), sources/keywords/entities/exclusions,
  credibility slider, run/save/delete, org scoping, 30-min scheduler.
- Dark Room unified with Intel Room; tenant vs operator rendering.
- UI fixes: run disabled without profile; empty-state copy; Darkroom credibility
  NaN fixed by capturing `this.value`/`credNum` (the old listener closed over a
  reused `b` variable).

### Tender playbook

- Proposal QA (`api/playbook.py`, `tender.html` tab): 12 deterministic checks.
- Post-mortem: read-only outcome/feedback lessons.
- Battlecard: prices/competitors/schemes/winning patterns.
- Win Plan tab; Battlecard price target only when computed.

### Kalchas / context / proactive

- Surface-aware context (`core/agent/context.py`, `/api/chat/context`, SSE `context`,
  `chat.js` badge/selector); `ts_last_surface`/`ts_last_entity`.
- Proactive digest/welcome; scheduler fix `next_run_time=now`; greeting always;
  top-3 welcome once.
- Sidebar redesign: InvestSense/RiskSense accordion, TenderSense/FundSense below,
  prominent styling.

### Space Hellas Enterprise+ / group

- Org `spacehellas`, domain, one login, VAT, group entities; Group tab; portfolio
  seed; Kalchas portfolio 12; domain provisioning.
- Group totals are Greek parent+subs only; portfolio is Greek graph companies;
  foreign/participations/merged remain in Group.
- OCR company documents is **phase 2**, not implemented.

### Other live 19/10–22/10 features

- Company BI Intel Room; FundSense sectors/institution alerts/outcome analytics;
  compiler v2 + call rules; financials history; CPV-aware tender graph; Panoptis Q&A;
  Inbox; Bid Room v2; agent progress polling; accurate dashboard counts.
- See `docs/PROJECT_MEMORY.md` for the full chronological log and verification.

---

## 14. Known gaps and traps

1. **[FIXED 22/10] `alpine.min.js` is present** (44,659 bytes; copied from the
   production static tree) but still untracked until committed. Commit it so fresh
   checkouts include the framework file.
2. **[FIXED 22/10] Env template drift**: both examples now use local embeddings,
   720-minute JWT, 30-minute Diavgeia and deterministic support; Qdrant/local-AI
   URLs added. Read `config.py` for the authoritative defaults.
3. **[PARTIAL FIX 22/10] Deploy script**: uploads now go to a remote staging
   directory and all MD5s are verified before any live copy; static/docs/HTML/JS
   deploys no longer restart services; health wait is 40s. Still: rollback cannot
   delete files that did not exist before; health gate accepts degraded 200; no
   JS/pip/nginx checks.
4. **[PARTIAL FIX 22/10] /api/health still returns 200 when degraded; web watchdog remains 200-only, but the scheduler now writes a 60s heartbeat and the watchdog checks service liveness + heartbeat, restarting it with a 10-minute cooldown. Qdrant-specific fail-loud is still pending.**
5. **[FIXED 22/10] `role_for_user` is org-scoped**; `require_section` passes the
   Host org and denies non-members. Regression: `tests/test_role_guard.py`.
6. **[FIXED 22/10] `require_section` docstring/behavior aligned**: current-org
   role, no cross-tenant fallback, no admin bypass.
7. **[FIXED 22/10] Duplicate route removed**: the risk-adjusted view is now
   `GET /api/investsense/portfolio/pursuits`; the user portfolio keeps `/portfolio`.
8. **[PARTIAL FIX 22/10] Qdrant observability + matching fail-loud**: failures are
   logged at ERROR, `/api/health` returns `qdrant.last_error`, the watchdog includes
   it in the alert, and the two matching entrypoints raise instead of persisting an
   empty result set. Other read paths are still fail-soft; the synchronous client
   and a full circuit breaker remain.
9. **[FIXED 22/10] SSRF redirect validation**: every redirect hop is checked with
   `getaddrinfo`; private/loopback/link-local/reserved targets are blocked.
10. **[PARTIAL FIX 22/10] API-key usage** is checked before increment; rejected
    calls no longer consume quota. Org-key scope/plan checks and MCP tool-list
    credit policy still deserve a review.
11. **[PARTIAL FIX 22/10] Event ledger**: 20,541 events, no `org_id`/`user_id`.
    The ledger remains a global public procurement log, but `payment`,
    `typed_action_proposal`, `contract_payment`, `bid_transition` and
    `contract_transition` are now **private event types**: excluded from the v1/graph
    APIs and from webhook fan-out. `predictions`/`agent_events` are user-scoped.
    Org-specific webhooks are implemented for org hosts: private events require
    an org_id and are delivered only to registrations of that org.
12. **[FIXED 22/10] `/guide` logout** loads `api.js` and uses `tsLogout` (server-side
    token-version revocation); fallback still revokes via `/api/auth/logout`.
13. **[FIXED/PARTIAL 22/10] Intel source coverage**: `darkweb_gr_media_feeds` now
    includes Reporters United, Solomon, Euro2day (4 feeds), Insider, Newmoney,
    Naftemporiki, Banks.com.gr, Sofokleousin, Politic, Protothema, ERT, Google News
    site feeds (Capital/Economico/Insider/Newmoney/Naftemporiki) and an exact
    `"Space Hellas"` Google News query. A one-off ingest fetched 137 signals and
    produced 16 relevant Space Hellas hits (H1 results, bond loan, defence,
    archaeology/ticketing). Direct Capital/Economico RSS are 500/Cloudflare, hence
    Google News fallback. **Next:** per-org live query instead of a hardcoded
    customer query; source coverage still needs legal review.
14. **Bare short keywords** are dropped (`5G`, `AI`) or noisy (`SOC` matches social);
    use `δίκτυα 5G`, `Security Operations Center`.
15. **[PARTIAL FIX 22/10] CSP**: report-only header is live with `unsafe-eval`
    removed and a `report-uri` endpoint; enforcing CSP still allows
    `unsafe-inline`/`unsafe-eval`. Full nonce/Alpine-CSP build is pending.
16. **No central frontend build/manifest**; manual cache busting.
17. **Tests are unit-level**; no DB/network by default; frontend source-assertion
    tests can break on exact strings.
18. **CI has no env step** while settings require secrets; local imports need `.env`.
19. **Systemd repo units lack the hardening directives** claimed in docs; live
    server may use drop-ins.
20. **README is legacy** (old vector/provider structure); treat this handbook as current.

---

## 15. Developer playbooks

### Add a backend endpoint

1. Add Pydantic request/response models in `backend/models/`.
2. Add a thin router in `backend/api/`; include guards explicitly.
3. Mount it in `main.py` with include-level guards if the whole router shares them.
4. Put logic in `backend/core/<domain>/`; never query another tenant without
   `user_id`/`org_id`.
5. Add a unit test with fake Mongo/HTTP; run the full suite.
6. If it changes user-visible behavior, update `USER_GUIDE.md`; if architecture,
   update this handbook.

### Add a frontend page

1. Add `frontend/<page>.html` and explicit route in `main.py`.
2. Load `api.js`/`nav.js` if appropriate; follow existing shell.
3. Use `tsApi`; add `?v=` when changing shared JS.
4. Test 401/402, mobile nav, empty states, and host/org routing.
5. Run `node --check` on changed JS; update source-assertion tests if any.

### Add a collection/index

1. Define indexes in `backend/db/indexes.py`; idempotent and TTL where needed.
2. Repositories under `backend/db/repositories/`.
3. Scope queries explicitly (`user_id` or `org_id`); add isolation tests.
4. Backfill via a script; take a backup; do not use destructive `delete_many({})`.

### Add a scheduler job

1. Add `_job_*` in `scheduler.py`; use `_record_scheduler_run` where possible.
2. Use heavy runtime for long/LLM work; coalesce, max_instances=1, timeouts.
3. Never enable scheduler in web workers; use 8301.
4. Add catch-up/stagger if needed; verify next run via `/api/crawler/status` on 8301.

### Deploy

```powershell
python -m py_compile <changed.py>
node --check <changed.js>
python -m pytest tests -q --timeout=180
python scripts/deploy_remote.py <files>
```

`deploy_remote.py`: AST check → remote backup → scp → md5 → restart 6 services →
16s → is-active → health on 8300. It does not deploy pip/systemd/nginx changes.
Check `/api/health` JSON, scheduler logs and the specific feature. Do not use
`--no-restart` in production unless intentionally staging.

### Debugging order

1. Reproduce with a token and correct Host; check browser console/network.
2. `/api/health` body, scheduler status (8301), service logs.
3. DB counts for the exact `user_id`/`org_id`; check ObjectId/string mismatch.
4. Verify frontend `?v=` and script order.
5. Add a regression test; update memory/open items if behavior/ops changed.

---

## 16. Documentation index

| Document | Use |
|---|---|
| `docs/DEVELOPER_GUIDE.md` | this handbook; start here |
| `docs/ARCHITECTURE_MAP.md` | short architecture map (historical counts) |
| `docs/PROJECT_MEMORY.md` | chronological decisions/incidents/live verification |
| `docs/OPEN_ITEMS.md` | backlog/blockers/commercial context |
| `docs/security/ISOLATION_AUDIT.md` | tenant isolation guarantees |
| `docs/security/SECURITY_WHITEPAPER.md` | external security narrative |
| `docs/security/DATA_AI_ARCHITECTURE.md` | local AI/LLM data flow |
| `docs/SERVER_SPEC_HARDENING.md` | server topology/hardening (internal) |
| `docs/server_map.md` | live server map (internal) |
| `docs/DEMO_SCRIPT.md` | demo flow |
| `USER_GUIDE.md` | user manual; served at `/guide` |

When a change affects user-visible behavior, update **both** this handbook (if
architecture) and `USER_GUIDE.md` (if user-facing). When a change affects deployment
or security, update `OPEN_ITEMS`/security docs and add a regression test.

---

## 17. Technical closure audit (2026-10-23)

**Verdict: CONDITIONAL GO.** The current single-node deployment is production-ready
for controlled operation, and **100% of the in-scope technical checks below pass**.
It is **not** a claim of 100% enterprise HA; the residual risks are explicit and must
be accepted before an SLA/enterprise commitment.

### Evidence

| Check | Result |
|---|---|
| Full test suite | `1773 passed` (`python -m pytest -q`) |
| Services | `tendersense`, `tendersense-2`, `tendersense-scheduler`, `tendersense-heavy`, `tendersense-ai` active |
| Health | HTTP 200; Mongo 3–4 ms; Qdrant `ok`; **225,731** tender vectors; no stale/critical jobs |
| Scheduler | **57 + 15 jobs**; 60 s heartbeat; API 8301 responded 200 after hardening; no restart loop |
| Data | 227,710 tenders · 629,603 KIMDIS contracts · 19,072 awards · 5,655 matches · 9,261 invest signals · 46 intel hits · 223,387 graph edges |
| Latest data | tender 05:56 UTC, crawler run 05:57 UTC (audit snapshot 06:00 UTC) |
| Backups | Mongo dump 669 MB · 7/7 Qdrant snapshots · offsite restic `check` OK (23 snapshots / 3.98 GB) |
| Isolation/security | Cross-tenant regression suite green; 12 h JWT; server-side logout; SSRF guards; audited impersonation |
| Deploy | staged upload + MD5 verification; selective restart; health gate |

### Findings fixed in this audit

1. **Webhook SSRF:** registration accepted `http://127.0.0.1`/`.local` and delivery
   did not validate DNS. Now HTTPS only, literal private/loopback/link-local/reserved
   IPs rejected, and the resolved host is checked again immediately before every POST.
   Redirects are not followed.
2. **Scheduler restart loop:** `market_graph_refresh` (and other heavy long jobs) was
   boot-caught-up on every restart; a 5-minute heartbeat watchdog then killed the
   scheduler while it was busy, so the next boot repeated the job. 36 interrupted
   `market_graph_refresh` runs were visible in 24 h. Heavy/long jobs are now excluded
   from boot catch-up; the heartbeat stale threshold is 20 minutes with a 30-minute
   restart cooldown. The crawler/lane queue remains the freshness path.
3. **Isolation finalization:** Authority ownership, agent-report default scope, v1
   key-management owner checks, user/org Decision writes and decision-lineage report
   filtering are covered by tests (`1773 passed`).

### Residual risks (accepted for controlled single-node production)

1. **Single availability domain:** one host, one NVMe, one NIC, one Mongo/Qdrant.
   No HA claim. See `docs/INFRASTRUCTURE_REALITY.md` for the phased migration plan.
2. **Scheduler event-loop contention:** CPU/IO-heavy jobs can still make the scheduler
   status endpoint slow for short periods. The process heartbeat is now written by
   an independent daemon thread, jobs are staggered and `graph_cycle` is 3-hourly;
   the remaining fix is to move graph/ingest batches to dedicated workers. Monitor
   `journalctl -u tendersense-scheduler` and `/api/health` after deploys.
3. **CSP remains report-only:** `unsafe-inline`/`unsafe-eval` are not fully removed;
   nonce + Alpine-CSP build is required before enforcing mode.
4. **Org-specific webhooks are implemented:** org-scoped registrations receive
   private events only for their own `org_id`, with owner-only mutation, HMAC,
   SSRF guard, retries and delivery audit. Legacy user registrations remain
   public-only; private events without `org_id` never dispatch.
5. **Source/legal/external gates:** licensing for every feed, DPA/legal review,
   penetration test and customer SLA remain outside engineering acceptance.

### Repeat the audit

```powershell
python -m pytest -q
git diff --check
python scripts/deploy_remote.py --help
```

```bash
ssh hetzner "systemctl is-active tendersense tendersense-2 tendersense-scheduler tendersense-heavy tendersense-ai; curl -s http://127.0.0.1:8300/api/health; journalctl -u tendersense-scheduler -n 40 --no-pager"
```

Do not change the verdict to “100% production ready” in README, sales material or
customer documents while items 1–5 remain true. “In-scope checks pass; conditional
GO for single-node production” is the accurate statement.

---

*End of developer handbook. Keep it factual; if code and text disagree, code wins —
then fix the text.*
