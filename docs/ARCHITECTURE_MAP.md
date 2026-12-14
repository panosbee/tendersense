# ARCHITECTURE MAP — TenderSense OS

> **Ο ΧΑΡΤΗΣ ΤΟΥ ΕΡΓΟΥ.** Διαβάζεται μαζί με `docs/OPEN_ITEMS.md` (τι εκκρεμεί) και
> `docs/PROJECT_MEMORY.md` (ιστορικό/μαθήματα). Ενημερώνεται όταν αλλάζει η δομή.
> **Πλήρες, τρέχον handbook: [`docs/DEVELOPER_GUIDE.md`](DEVELOPER_GUIDE.md).**
> Επαληθευμένα counts **2026-10-22**: **456 backend files · 63 root + 6 nested frontend
> pages · 45 JS · 189 scripts · 256 test modules / 1.775 tests · 55 API routers ·
> 57 scheduler + 15 collector jobs · guide 49 κεφάλαια.**

---

## 1. ΦΙΛΟΣΟΦΙΑ — οι αμετάβλητοι κανόνες

0. **Production-ready under explicit conditions.** Ζητάμε ζωντανά χρήματα —
   σταθερότητα/σωστή συμπεριφορά = προϋπόθεση, όχι στόχος. Τα in-scope checks
   περνούν 100% (tests, md5 deploy, live verification, graceful degradation,
   ρητά μηνύματα), αλλά **δεν** δηλώνουμε enterprise HA σε single-node deployment.
   Πλήρες audit/όρια: `docs/DEVELOPER_GUIDE.md` §17.
1. **Deterministic-first, AI-adjudicated.** Πρώτα ντετερμινιστικά σήματα (CPV,
   keywords, embeddings, γεωγραφία, ποσά), μετά LLM για κρίση/απόχρωση. Το AI ΔΕΝ
   αναπληρώνει δεδομένα — κρίνει.
2. **Ατεκμηρίωτο ≠ missing.** Χωρίς τεκμήριο → `needs_review` με «τι λείπει» + πού
   ανεβαίνει. `missing` μόνο όταν η διακήρυξη το ζητά ρητά.
3. **Neutral floor.** Bid/No-Bid: unverified συμμόρφωση = 0.5, όχι 0.
4. **No invented numbers.** Κάθε αριθμός με πηγή + n (ή ρητό DEFAULT/άγνωστο).
5. **Human-in-the-loop.** Typed actions/win plans/δράσεις = ΠΡΟΤΑΣΕΙΣ· έγκριση
   άνθρωπος. Καμία αυτόματη υποβολή προσφοράς.
6. **Μία πηγή αλήθειας ανά έννοια.** DomainScope (manual > policy > detected) ·
   ai_generated_cpv · verdict_store · event_ledger.
7. **Κατάλογος = ταυτότητα.** Οι δηλώσεις του χρήστη ορίζουν το «σχετικό».
8. **Enterprise = δηλωμένο κατώφλι** (bid floor), όχι εικασία.
9. **Το κόστος δεν είναι ο περιορισμός — η ποιότητα είναι.**
10. **Fail-safe, όχι fail-silent.** Recovery jobs, alerts, idempotent migrations.
11. **ΚΗΜΔΗΣ = headline · Διαύγεια = δευτερεύουσα ΜΕ ΕΤΙΚΕΤΑ** (ποτέ δύο πηγές
    χωρίς ετικέτα στο ίδιο νούμερο).
12. **Κάθε health script χρειάζεται recovery** (όχι μόνο alert).
13. **Κάθε sync call σε async context = `asyncio.to_thread` + timeout.**

---

## 2. ΑΡΧΙΤΕΚΤΟΝΙΚΗ

**Layered monolith** (μία εφαρμογή, καθαρά layers):

```
frontend/ (63 root + 6 nested pages + static/js)
        │  fetch/JWT (ts_token)
backend/api/ (thin HTTP routers — 40+)
        │
backend/core/ (services · agents · gates · domains)
        │
backend/db/repositories/ (Mongo wrappers) · backend/db/chroma.py (Qdrant shim)
        │
MongoDB (ts-mongo:27019) · Qdrant (6335) · Local AI (127.0.0.1:8310)
```

- **FastAPI** `backend/main.py` (624 γρ.): routers, static frontend, security headers,
  rate limiting, TrustedHost, JWT. Auto OpenAPI `/api/openapi.json` + Swagger `/api/docs`.
- **MongoDB**: η ωμή αλήθεια. Collections ανά domain (βλ. §7).
- **Qdrant** μέσω wrapper: `catalog_products`, `tenders`, `tender_pdf_chunks`,
  `catalog_source_chunks`, `pre_tender_docs`, `cpv_codes`, `fundsense`.
- **Embeddings**: local `intfloat/multilingual-e5-large` (1024d) · reranker
  `BAAI/bge-reranker-v2-m3` (τοπικά, 18ms/pair) · **LLM**: DeepSeek (flash/reasoner)
  με global semaphore + `llm_paused` kill switch. Jina = legacy/off.
- **APScheduler in-process** (`core/crawler/scheduler.py`, 2135 γρ.): **57 + 15 jobs**,
  `max_instances=1`, coalesce, Europe/Athens. Heavy jobs μέσω
  `core/jobs/runtime.py` — priority queue (user-facing > syncs > scheduler) +
  **boot catch-up** (stagger, crawlers πρώτοι) + DB leases (`job_leases`).
- **Services**: `tendersense` (web, 3-6 workers, CRAWLER_ENABLED=false) ·
  `tendersense-2` (2ο web) · `tendersense-scheduler` (1 worker) ·
  `tendersense-heavy` (rematch worker) · `tendersense-ai` (τοπικά μοντέλα).
- **nginx**: vhost + org subdomains (wildcard TLS) + catch-all 444.

---

## 3. ΕΚΔΟΣΕΙΣ, ΡΟΛΟΙ & ΠΑΚΕΤΑ

### Χρήστες/ρόλοι
| Ρόλος | Τι είναι | Πού |
|---|---|---|
| `supplier` | Προμηθευτής (default) | `/app, /today, /matches, ...` |
| `public_authority` | Δημόσιος φορέας (bypass plan tiers) | `/authority` |
| `is_admin` | Διαχειριστής (bypass παντού) | `/admin` |
| `segment=institution` | Ίδρυμα/πανεπιστήμιο — **FundSense-only** | `/fundsense` |
| Advisory org (edition=advisor) | InvestSense/RiskSense — **μόνο μέσω subdomain** | `{org}.tendersense.gr/investsense` |
| Enterprise+++ | TenderSense+FundSense+**Invest/Risk** → **subdomain** (default MCP/API) | `{org}.tendersense.gr` |

Tenant roles (enterprise): owner/bid_manager/reviewer/observer ·
InvestSense roles: executive/commercial/bid/technical/analyst (server-side guards
`require_section` σε 8 routers).

### Πλάνα (`core/billing/plans.py` — ΜΙΑ πηγή αλήθειας)
| | Starter €150 | Pro €300 | Business €900 | Enterprise |
|---|---|---|---|---|
| Bid Rooms | 5 | 25 | ∞ | ∞ |
| AI actions/μήνα | 100 | 400 | 2.000 | ∞ |
| API calls/μήνα | 0 | 0 | 20k | 100k |
| graph_nodes | 0 | 100 | ∞ | ∞ |
| Compliance/Telegram/Events/Exports | — | ✓ | ✓ | ✓ |
| Market Intel/Graph/Scout/Company BI/API/FundSense bridge | — | — | ✓ | ✓ |
| Custom onboarding/Webhooks/Capital allocation/Obsidian | — | — | — | ✓ |

- **Enterprise = κατόπιν συνεννόησης** (ποτέ αριθμός).
- **FundSense**: Business/Enterprise + `fundsense_beta` pilot + institutions.
- **Ίδρυμα**: €3.900 / €7.900 / €14.900 το έτος (Small/Medium/Large).
- **Πώληση**: `/buy` (plan × duration 1/2/4/6/12μ, −10% 6μηνο, −15% 12μηνο) ·
  14-day Pro trial (μία ανά λογαριασμό+ΑΦΜ) · κλειδιά `TS-XXXX-...` χειροκίνητα.
- **API/MCP credits**: 5.000 starter ανά org, 1 credit/κλήση (data endpoints),
  `/user` δωρεάν · tab «🔌 API» + `/api/api-keys` + `X-API-Key`.

---

## 4. MODULES ΚΑΤΑ LAYER

### 4.1 API layer (`backend/api/` — 40+ routers)
| Router | Ρόλος |
|---|---|
| `auth` | register/login/redeem/purchase/reset/trial (JWT 12h, bcrypt, rate limits) |
| `admin` | users, license keys, purchases, ops health, matcher quality, LLM cost |
| `admin_organizations` | org provisioning (subdomain + script) |
| `tenders`, `matches`, `drafts`, `chat` | core supplier flows (SSE chat) |
| `opportunities`, `today`, `morning`, `cockpit`, `analytics` | decision surfaces |
| `agents`, `agent_events`, `actions` | per-tender agents, Ροή Β, typed actions |
| `insights`→`bi`, `company_bi`, `margin`, `simulate`, `capabilities`, `intel` | BI/οικονομικά |
| `radar*`, `early_signals`, `funding` (μέσω crawler) | pre-tender |
| `watchlist`, `nav`, `settings`, `calendar_export`, `exports` | UX/εξαγωγές |
| `authority` | Authority Command Center (read-only + διορθώσεις γράφου) |
| `bid_rooms`, `contract_rooms`, `projects` | Revenue OS ροή |
| `drawer` | **Τα 4 primitives σε 1 endpoint** (LIVE/WHY/TIMELINE/GRAPH + stock/risk/gleif) |
| `graph`, `semantic`, `fundsense`, `investsense` | γράφος/Funding/Invest (1839 γρ.) |
| `investsense` (portfolio, xaa, explained, early-warnings, api-keys) | market intel + χαρτοφυλάκιο |
| `darkroom`→`investsense` | dark web triage/σύνθεση |
| `v1` | Public API v1 «OS layer» (events/projects/external/webhooks/modules · keys=org) |
| `api_v1` | Public API v1 data (user/search/companies/llm + **MCP** + well-known) |
| `api_access` | Γενικό org API keys (edition-agnostic, default για +++) |
| `health`, `public`, `crawler`, `ingestion`, `billing`, `company`, `awards`, `knowled` | ops/data |

### 4.2 Core layer (`backend/core/` — οι «μηχανές»)
- **crawler/**: `service` (orchestration), `scheduler` (57 scheduler + 15 collector), `isupplies` (+discovery),
  `diavgeia`, `kimdis` + `kimdis_opendata` + `kimdis_sync`, `eshdis`, `ted_crawler`,
  `funding_calls`, `deliberations`, `site_watch`, `pre_tender_signals`, `identifiers`,
  `dedup`, `http`, `pending_queue` (bounded index/match), `lifecycle` (+canary),
  `gemi`, `parser/`.
- **matching/**: `engine` (βάρη 0.15/0.15/0.20/0.25/0.25 + concept), `service`
  (tender-driven + product-driven + AI gate), `local_reranker`, `domain_firewall`,
  `rematch_queue`/`rematch_window`, `evidence`, `catalog_cpv`, `semantic_keywords`.
- **ai/**: `llm_client` (DeepSeek, guards), `match_gate` (+feedback), `relevance_gate`,
  `domain_detector/policy/scope/lexicons`, `ict_taxonomy`, `cpv_names`, `review_board`,
  `verdict_store`, `json_utils`, `tender_summary`, draft_synthesizer.
- **agents/ (per-tender)**: analyzer, price_intelligence, compliance_matrix (+refresh),
  draft_package, proposal_drafter, bid_no_bid, competitor_intelligence,
  deep_competitor_research, insights_digest, auto_runner.
- **agent/ (Customer Agent OS)**: event_ledger (hash-chain), typed_actions, state_machines,
  twins (supplier/buyer/opportunity/future_twin/*), project_graph (12 stages),
  transitions (P(publication) + Wilson), predictions/Brier, market_pulse, monthly_brief,
  win_plan, win_simulator, opportunity_value, future_opportunities, api_keys,
  webhooks, modules, **tools.py (4.033 γρ. / 85 tools — ο Κάλχας)**, service (chat loop).
- **investsense/ (72 files — Invest/Risk)**: companies/registry/entity (Company 360),
  intel (Client Intel), financials (+backfill), **merton (DD/PD)**, covenants, gleif, risk_direction,
  risk_bayes, factors, scenarios, propagation, meaning (**Πανόπτης**), linking,
  temporal, lineage, decisions, runtime, ontology, case, portfolio(+companies),
  backlog, trade, placement, surety, fdi, perception, weekly, geo, epant_llm,
  extraction, briefs, export, memory, roles, licensing, sources/* (12 adapters:
  espa/greece_20/eprm/ppp/growthfund/hdbi/enterprise_greece/admie/athex/epant),
  euro2day, xaa_announcements, telegram_sense, spikes, cyber, cross_domain,
  darkweb+dark_triage+darkwhisper+darkweb_alerts+linking+runtime,
  company_osint, tender_intel, pipeline_sim, portfolio.py (risk-adjusted pursuits).
- **market/** (v1): prices (ΧΑΑ 94), explained (+brief), early_warning, public_docs.
- **market_graph/**: build (daily), companies, gemi_owners, ranks (decay+PageRank),
  quality, radar, sentinel, semantic workers (canonical/relations/rules).
- **fundsense/**: bridge, catalog, compiler (F5), discover (F4a), documents, eligibility
  (F4b), institutions (F9), joint, notify, outcomes, partners, projects (F7), semantic,
  twin, websearch, sources/* (eu_ft, elidek, cordis, espa, funders, gsri, onassis, snf,
  searx_index), assistant.
- **ingestion/**: service (3 modes), canonicalizer, normalizer, pdf_extractor (3-tier),
  web_scraper, chat_extractor, gemi_autopilot, cpv_suggester, synonym_generator,
  tender_enrichment.
- **λοιπά**: bi/ (materialized views), company_bi/ (funnel/optimizer/backtest/outcomes/
  participation/consultant), documents/ (pdf/ocr/fulltext/pre_tender_index/project_docs),
  embeddings/, scout/, watchlist/, notifications/ (service/priority/admin_alerts),
  jobruntime (jobs/), jobs/leases, local_ai/ (server+client), ml/ (anomaly/discount),
  sanctions/ (UN/OFAC), data_quality/, diavgeia/, jina/ (legacy), web/local_fetch,
  tenancy (Host→org), ttl_cache, usage (metering), engagement, qualification,
  catalog_kind, obsidian_vault, product_knowledge/ (chunks+facts), parser/ (isupplies).
- **db/**: mongo (Motor), chroma (Qdrant), indexes, repositories/ (20: match, tender,
  agent_report, crawler_run, organization, license, purchase, watchlist, ...).

### 4.3 Frontend (`frontend/` — 63 root + 6 nested pages + 45 JS)
- **Marketing**: landing (`/` generic host), os, revenue-os, authority-os, modules,
  docs, developers, developer, data-coverage, evidence, about, contact, terms, privacy,
  pricing, pricing/teams, en/, blog/*.
- **Auth**: login/index, activate, buy, forgot/reset.
- **App (supplier)**: today, overview, app (catalog), onboarding, tenders/[id], matches,
  opportunities, drafts/[id], proposal, chat (legacy), command (**Κάλχας** — 3 στήλες,
  collapsible), radar, projects, graph, capabilities, knowledge, insights (BI 11 reports),
  company-bi, bid_rooms, contract_rooms, cockpit, awards, watchlist, settings, admin,
  morning (Briefing Room), advisors, vault.
- **InvestSense** (`{org}.tendersense.gr`): 14 tabs (Πελάτες, Mandates, Πανόπτης,
  Εταιρείες, ΧΑΑ, Χαρτοφυλάκιο, Σήματα, Radar, Deals, API, ...) — 2523 γρ.
- **FundSense**: 8 όψεις + ΕΛ/EN (587 + 1307 JS).
- **Authority**: authority.html.
- **JS system**: `nav.js` (sidebar role-aware, collapsible) · `drawer.js` (4 primitives
  + stock/risk/scenarios/GLEIF/OSINT — **?v=20261017-gleif**) · `command.js`,
  `fundsense.js`, `investsense` inline Alpine, `api.js` (tsApi), `ui.js`.

---

## 5. ΡΟΕΣ ΔΕΔΟΜΕΝΩΝ (end-to-end)

### 5.1 Ingest → Index → Match
```
Crawlers (isupplies 15' · diavgeia 15' · kimdis 15' · eshdis 15' · kimdis_opendata 05:15
· TED 6:30 · funding 6:00 · deliberations 6:05 · pre_tender 6:15 · site_watch 6:45)
  → tender_repo.bulk_upsert + identifiers/project_docs + pre_tender RAG (20')
  → pending_queue (bounded, index 2'/match) → Qdrant (e5-large)
  → match_tenders (tender-driven) / rematch_user (product-driven)
  → engine score + AI gate → matches (persist ≥0.45) → notifications (10', priority 15')
```
### 5.2 Customer Agent OS
`event_ledger` (append-only hash chain) ← typed actions ← agents/humans.
Twins + predictions (+Brier) + project graph (union-find ΟΠΣ/ΣΑΕ/ΑΔΑ/ΑΔΑΜ) + transitions.
### 5.3 Pre-tender / Radar / Scout
signals/funding/TED/deliberations → Mongo (+enriched_text) → RAG index →
Scout (2.5h, verdict store) → radar/twins/today διαβάζουν ΕΤΟΙΜΑ verdicts.
### 5.4 Market Intelligence (v1)
XAA prices (18:10) → explained moves (evidence+citations) → early warnings (18:30)
→ Brier resolve (18:40) → market brief (18:50). Euro2day/XA announcements 30'.
### 5.5 InvestSense / RiskSense
Sources (12 adapters) → invest_signals (+checksum/provenance) → Πανόπτης chains
(exact keys) → Company 360 / financials / risk direction / factors / scenarios /
propagation / CASE / portfolio. Daily jobs: graph 05:15, sanctions, sentinel,
financials backfill (30'), weekly radar.
### 5.6 FundSense
8 sources (6h) → fs_ collections → discover/eligibility/twins/compiler →
deadline notifications (14/7/3) → outcomes (learning loop).
### 5.7 Public API/MCP
Keys (org, SHA-256, credits) → `/api/v1/*` REST + `/mcp` JSON-RPC (3 tools:
search_companies/get_company/get_company_llm) + host-aware discovery
(`/.well-known/mcp/server-card.json`, `ai-catalog.json`). Legacy OS API:
events/projects/external/webhooks/modules/SDK. **Ένα key (X-API-Key) για όλα —
X-TenderSense-Key alias.**

---

## 6. ΣΗΜΕΙΑ ΠΡΟΣΒΑΣΗΣ ΧΡΗΣΤΩΝ

| Ομάδα | Σελίδες |
|---|---|
| Δημόσιες | `/` (landing), `/docs`, `/developers`, `/developer`, `/modules`, `/os`, `/revenue-os`, `/authority-os`, `/data-coverage`, `/evidence`, `/pricing`, `/pricing/teams`, `/en/`, `/blog/*`, `/terms`, `/privacy`, `/contact`, `/about`, `/guide` (+/guide.md), `/llms.txt`, `/llms-full.txt` |
| Auth | `/login`, `/forgot-password`, `/reset-password`, `/activate`, `/buy` |
| Supplier app | `/today`, `/overview`, `/app`, `/onboarding`, `/tenders`, `/tenders/{id}`, `/matches`, `/opportunities`, `/drafts`, `/drafts/{id}`, `/proposal/{id}`, `/command`, `/chat`, `/radar`, `/projects`, `/graph`, `/capabilities`, `/knowledge`, `/insights`, `/company-bi`, `/bid-rooms`, `/contract-rooms`, `/cockpit`, `/awards`, `/watchlist`, `/settings`, `/morning`, `/advisors`, `/vault`, `/admin` |
| Authority | `/authority` (Command Center) |
| InvestSense | `{org}.tendersense.gr` → `/investsense` (advisor edition only) |
| FundSense | `/fundsense` (Business/Enterprise/pilot/institution) |
| Machine | `/api/v1/*`, `/mcp`, `/.well-known/*`, `/api/openapi.json`, `/api/docs`, `/api/redoc`, `/llms.txt`, `/llms-full.txt`, `/sitemap.xml`, `/robots.txt`, `/api/public/*` |

---

## 7. ΔΕΔΟΜΕΝΑ (κύριες collections)

- **Tenders/matching**: `tenders`, `matches`, `match_feedback_events`, `drafts`,
  `catalog_products`, `catalog_profiles`, `bid_outcomes`, `tender_participants`,
  `agent_reports`, `chat_sessions`.
- **ΚΗΜΔΗΣ**: `kimdis_contracts`, `kimdis_payments`, `kimdis_auctions`, `tender_awards`.
- **Market graph**: `market_companies` (80.743), `market_edges` (192.507),
  `market_quotes` (94), `market_price_bars`, `market_explanations`, `market_briefs`,
  `market_early_warnings`, `market_move_predictions`.
- **Agent OS**: `event_ledger`, `typed_actions`, `predictions`, `agent_events`,
  `webhooks`, `modules`, `job_leases`, `crawler_runs` (32k+), `crawler_pending_tenders`.
- **Invest**: `invest_companies`, `invest_signals`, `invest_financials`,
  `invest_financials_meta`, `invest_portfolio_items`, `invest_cache`,
  `dark_signals_raw`, `dark_whisper_syntheses`, `dark_whispers_dormant`,
  `sanctions_entities`, `entities`, `entity_canonical`.
- **FundSense**: `fs_opportunities`, `fs_funded`, `fs_projects`, `fs_proposals`,
  `fs_ingest_runs`, `fs_institutions`.
- **Πλατφόρμα**: `users`, `organizations`, `org_members`, `api_keys`,
  `org_api_credits`, `admin_alert_state`, `licenses`, `purchase_requests`,
  `password_resets`, `watchlist_items`, `watchlist_feed`, `usage_counters`.
- **Qdrant**: `catalog_products`, `tenders`, `tender_pdf_chunks`,
  `catalog_source_chunks`, `pre_tender_docs`, `cpv_codes`, fundsense.

---

## 8. SCHEDULER — 72 jobs (τα βασικά)

| Χρόνος | Jobs |
|---|---|
| 15' | isupplies_active, diavgeia_active, kimdis_active, eshdis_active, scout(2.5h), enrich_details(30'), participation_extract, watchlist_sweep, agents_auto_runner, knowledge/ingestion recovery |
| 2' | pending_drain (index/match, budget 300s + hard timeouts 180/240) |
| 30' | **intel_watch** (org profiles -> hits; no default profile) |
| 30' | euro2day, xa_announcements, financials_backfill, kalchas_proactive, graph_cycle, insights? · xa 30' |
| 3h | **darkweb_cycle** (isolated signal pool; Intel Watch runs on top) |
| 6h/12h/24h | fundsense_deadlines(12h), tender_lifecycle(12h), watchtower(2h), telegram_sense(3h), insight digests |
| 05:15 | **kimdis_opendata** (CronTrigger + catch-up) |
| 18:10-18:50 | market_prices → early_warnings → move_predictions_resolve → market_brief |
| Daily 04:30-07:30 | compliance_refresh(04:30), sanctions, funding 06:00, deliberations 06:05, pre_tender 06:15, ted 06:30, site_watch 06:45, market_pulse 07:00, hypotheses 09:30, monthly_brief 1η 07:30, insights 07:30 |
| Εβδομαδιαία/μηνιαία | ML retrain (Sun 05:00), graph/sanctions/portfolio (config days), monthly |
| Boot | **catch-up**: crawlers 10-26s + σπάνια jobs (stagger) — ΟΧΙ πλημμύρα |

Heavy queue: `run_exclusive_heavy_job` + **priorities** (syncs=0, scheduler=1) +
coalescing + timeouts (900/1500/1800) + DB leases. Watchdog (cron 2') +
admin_alerts (30') + tenant_activity (10') + nova_alert.

---

## 9. TESTS · DEPLOY · OPS

- **1.775 tests** (`pytest`, unit-level με fakes — χωρίς DB/δίκτυο).
- **Deploy**: `python scripts/deploy_remote.py <files>` (AST check → backup → scp →
  md5 → restart 5 services) · πάντα py_compile/node --check · live verification.
- **Backups**: mongodump 02:00 · Qdrant snapshot 03:00 · restic→R2 04:15 · watchdog.
- **Security**: JWT+bcrypt, rate limits (per-IP + per-token NAT-safe + nginx), RBAC
  server-side, isolation by construction (org_id σε κάθε query), SSRF/XSS guards,
  non-root services, secrets μόνο σε .env.
- **Monitoring**: `/api/health` (mongo/qdrant/stale jobs/backlog) · watchdog Telegram
  (degraded + **recovery**) · admin_alerts (cooldown 6h + recovery) · crawler_runs
  ledger + source health.

---

## 10. ΑΡΧΕΙΑ-ΚΛΕΙΔΙΑ (πλοήγηση)

`backend/main.py` (routes) · `backend/deps.py` (auth/guards/plans) ·
`backend/config.py` (settings/features) · `core/billing/plans.py` (πακέτα) ·
`core/crawler/scheduler.py` (jobs) · `core/matching/service.py` (matcher) ·
`core/agent/tools.py` (Κάλχας) · `core/investsense/meaning.py` (Πανόπτης) ·
`core/market/*` (ΧΑΑ/explained) · `core/market_graph/build.py` (γράφος) ·
`core/fundsense/*` · `api/api_v1.py` (Public API+MCP) · `api/api_access.py` (org keys) ·
`api/drawer.py` (4 primitives) · `frontend/investsense.html` · `frontend/command.html` ·
`docs/OPEN_ITEMS.md` (backlog) · `docs/PROJECT_MEMORY.md` (ιστορικό) · `USER_GUIDE.md`
(49 κεφ. — σερβίρεται στο /guide).
