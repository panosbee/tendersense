# TenderSense

> Decision intelligence infrastructure for Greek public procurement, funding, market intelligence and risk.

![TenderSense](TenderSense-logo-primary.png)

TenderSense is a modular, AI-assisted B2G intelligence platform. It brings **tenders, contracts, authorities, companies, funding, market signals and evidence** into one auditable workspace, then helps teams decide what to pursue — without turning AI output into an unchecked fact.

This repository is a **sanitized public source snapshot** of the project. It contains the application code, tests, deployment reference, reranker source, public data files and technical documentation, but excludes production secrets, customer data, runtime storage, backups, invoices and private operational memory.

---

## What TenderSense does

| Area | Capability |
|---|---|
| **Market discovery** | Ingests and links tenders, notices, contracts and awards from Greek and EU public sources |
| **Onboarding** | Builds a company catalog from PDF, website or chat, with CPV suggestions and product/capability extraction |
| **Matching** | Deterministic candidate filtering + local embeddings + reranker + LLM adjudication, with per-user thresholds and human-readable reasons |
| **Opportunities** | Scores and ranks relevant tenders, deadlines, contract expiries, pre-tender signals and watchlists |
| **Bid Room → Proposal** | Converts tender requirements into structured, evidenced compliance and a draft proposal with approval gates and export controls |
| **Knowledge & graph** | Company evidence, capabilities, certifications, people, ownership candidates and a provenance-bearing relationship graph |
| **Intelligence** | FundSense, InvestSense/RiskSense, market/company intelligence, contract rooms, reporting and agent workflows |
| **Admin** | Users, license keys, trial access, organization scoping, graph review, quarantine, impersonation audit and operations health |
| **Public API / MCP** | Versioned API access, scoped API keys, signed webhooks and agent integration |

**Core principle:** deterministic checks first, AI for judgment and synthesis, human approval for consequential actions. TenderSense never auto-submits a bid, never invents evidence and never silently converts an ambiguous candidate into a graph fact.

---

## Architecture at a glance

```text
                         ┌──────────────────────────────────────┐
                         │  Browser / public & tenant portals    │
                         │  HTML + Alpine.js + Tailwind          │
                         └──────────────────┬───────────────────┘
                                            │ HTTPS / JWT
                         ┌──────────────────▼───────────────────┐
                         │ FastAPI web service(s)                │
                         │ backend/main.py · backend/api/*       │
                         └──────────────────┬───────────────────┘
                                            │
        ┌───────────────────────────────────┼───────────────────────────────────┐
        │                                   │                                   │
┌───────▼────────┐                 ┌────────▼─────────┐              ┌──────────▼─────────┐
│ MongoDB        │                 │ Qdrant            │              │ Local AI sidecar    │
│ source of truth│                 │ vectors / search  │              │ E5 + reranker + NER │
└───────┬────────┘                 └────────┬─────────┘              └──────────┬─────────┘
        │                                   │                                   │
        └───────────────────────────────────┼───────────────────────────────────┘
                                            │
             ┌──────────────────────────────┼──────────────────────────────┐
             │                              │                              │
   ┌─────────▼─────────┐          ┌─────────▼─────────┐          ┌─────────▼─────────┐
   │ Scheduler         │          │ Matcher worker    │          │ Collector / heavy │
   │ crawls, sweeps,   │          │ bounded index +   │          │ workers, semantic  │
   │ alerts, graph     │          │ match queues      │          │ enrichment         │
   └───────────────────┘          └───────────────────┘          └───────────────────┘
                                            │
                                   ┌────────▼────────┐
                                   │ LLM provider    │
                                   │ configurable    │
                                   └─────────────────┘
```

### Runtime layers

- **Web:** FastAPI serves both the JSON API and the static HTML/JS frontend.
- **Core:** domain engines under `backend/core/` (crawling, matching, AI, graph, compliance, proposals, intelligence, notifications).
- **Persistence:** MongoDB is the system of record; Qdrant stores vector indexes behind a Chroma-compatible adapter.
- **AI:** local embedding/reranking/entity sidecar plus a configurable OpenAI-compatible LLM endpoint. Provider/model names belong in environment configuration, not hardcoded UI copy.
- **Background work:** APScheduler jobs, dedicated collector/matcher/heavy workers and opt-in semantic workers. The scheduler owns crawls and orchestration; heavy work is isolated so it does not block the request path.
- **Deployment reference:** systemd units and Nginx sample configuration live in `deploy/`.

---

## Key workflows

### 1. Catalog ingestion and onboarding

Companies can create the product/service catalog that powers matching:

1. Upload a catalog PDF or website, or describe the company in chat.
2. Extract products, technical attributes, certifications and commercial categories.
3. Suggest CPV classifications using a deterministic shortlist + semantic/LLM reranking.
4. Index the catalog in Qdrant.
5. Review and confirm the resulting catalog before matching.

### 2. Crawl → queue → match

The matching path is intentionally bounded:

```text
public sources
    → crawlers discover/update tenders and contracts
    → crawler_pending_tenders
    → index phase (local embeddings)
    → deterministic pre-filter
    → semantic + AI match gate
    → matches + scores + reasons
    → notifications / opportunities / Bid Room
```

- Only active accounts with an active license are eligible for matching.
- Candidate matches can be rejected by deterministic rules or the AI gate.
- Scores and reasons are stored so users can review why a match exists.
- Duplicate, stale or low-confidence items are filtered/quarantined rather than silently forced through.

### 3. Bid Room → Proposal

The Bid Room turns a tender opportunity into an auditable bid workflow:

1. **Requirements:** parse the tender into structured requirements with source references.
2. **Evidence:** connect each requirement to company knowledge/capability evidence.
3. **Compliance:** assess mandatory vs optional requirements; identify gaps and risks.
4. **Draft:** compose proposal sections from approved evidence only.
5. **Review:** human review/approval for sections and the final package.
6. **Export gate:** block export if mandatory evidence or approval requirements are missing.
7. **Package:** produce a DOCX with SHA-256 and an audit trail.

The final submission, legal commitments, pricing and signature remain the responsibility of the human team.

### 4. Graph review and provenance

Ownership and TED-link candidates are stored in a review queue:

- Ownership candidates come from GEMI documents/GLEIF and contain numeric ownership only; a board role is **not** treated as UBO.
- TED candidates are fuzzy notice/tender links.
- **Approve** creates a provenance-bearing fact/edge with source, confidence and review identity.
- **Reject** records a rejection and creates nothing in the graph.
- Ambiguous candidates are not auto-approved.

### 5. Intelligence layers

TenderSense exposes several product surfaces over the same data foundation:

- **Supplier OS:** today, matches, opportunities, tenders, watchlists, drafts, Bid Rooms, contract rooms, company BI, graph and chat/agent tools.
- **Authority Command Center:** public-authority view of projects, contracts, evidence and deadlines.
- **FundSense:** funding opportunities, CORDIS/EU funding data, project twins and funding readiness.
- **InvestSense / RiskSense:** company/group intelligence, portfolios, market signals, exposure and risk workflows.
- **Admin:** users, license keys, trials, organizations, graph review, queue quarantine, audited impersonation and health operations.

---

## Data sources

TenderSense is designed around public and licensed sources. Examples include:

- **ΚΗΜΔΗΣ / KIMDIS** — public procurement notices, contracts, payments and awards.
- **ΔΙΑΥΓΕΙΑ** — transparency decisions and public-spending actions.
- **ΕΣΗΔΗΣ / ESHDIS** — electronic public procurement notices.
- **iSupplies** and related supplier portals.
- **TED** — EU procurement notices.
- **EU funding portals / CORDIS** — funding calls, projects and partners.
- **GEMI / GLEIF** — company registry and legal-entity/ownership data.
- **Public market, sanctions and geopolitical feeds** used by the intelligence modules.

Source availability, licensing and freshness vary. Every fact should retain provenance (source, identifier, retrieval/observation context); missing evidence is shown as missing, not guessed.

---

## Technology stack

| Layer | Technology |
|---|---|
| API | Python 3.11+, FastAPI, Uvicorn |
| Frontend | Static HTML, Alpine.js, Tailwind CSS, vanilla JS |
| Database | MongoDB 7 (Motor/PyMongo) |
| Vector search | Qdrant (Chroma-compatible adapter) |
| Local AI | multilingual E5 embeddings, BGE reranker, GLiNER/NER and deterministic extractors |
| LLM | configurable OpenAI-compatible endpoint |
| Scheduling | APScheduler, dedicated worker processes |
| Documents | pdfplumber, pypdf, PyMuPDF, Tesseract OCR, python-docx, ReportLab |
| Web crawling | Playwright, httpx, trafilatura, selectolax |
| Auth | JWT, bcrypt/passlib, token-version revocation, RBAC/tenant guards |
| External GPU reranker | optional Modal endpoint; source in `tendersense_modal_reranker/` |
| Tests | pytest, pytest-asyncio, pytest-timeout |

---

## Repository layout

```text
.
├── backend/
│   ├── main.py                 # FastAPI app, middleware, static routes
│   ├── config.py               # environment-driven settings
│   ├── security.py             # JWT, password hashing, token versioning
│   ├── deps.py                 # auth, license, feature, org and role guards
│   ├── api/                    # thin HTTP routers (auth, admin, bids, matching, graph, ...)
│   ├── core/                   # domain engines and background workers
│   ├── db/                     # Mongo/Qdrant adapters, repositories, indexes
│   ├── models/                 # Pydantic/BSON domain models
│   └── utils/
├── frontend/                   # public, supplier, authority, admin and partner pages
├── tests/                      # unit/contract tests
├── scripts/                    # operational workers, backfills, audits, local AI runner
├── deploy/                     # systemd units, Nginx samples, install/deploy scripts
├── data/                       # public CPV, authority and listed-company reference data
├── docs/                       # architecture, developer and technical narrative
├── extension/                  # browser extension assets
├── tendersense_modal_reranker/  # optional Modal GPU reranker
├── tendersense_runpod_reranker/ # optional RunPod reranker client/worker reference
├── docker-compose.yml          # local MongoDB service
├── pyproject.toml
├── .env.example
└── USER_GUIDE.md
```

---

## Quick start (local)

### Prerequisites

- Python **3.11+** (3.12 recommended)
- MongoDB **7** (local or Docker)
- Qdrant (local or Docker)
- Tesseract OCR for scanned PDFs (optional, required for OCR ingestion)
- Playwright Chromium for JavaScript-rendered sites (optional)
- Optional local AI sidecar for embeddings/reranking/NER

### 1. Clone and install

```bash
git clone https://github.com/panosbee/tendersense.git
cd tendersense
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -e ".[dev]"
python -m playwright install chromium
```

### 2. Start MongoDB and Qdrant

```bash
docker compose up -d mongo
# Qdrant (example)
docker run -d --name tendersense-qdrant \
  -p 127.0.0.1:6333:6333 -p 127.0.0.1:6334:6334 \
  -v tendersense_qdrant:/qdrant/storage qdrant/qdrant
```

### 3. Configure environment

```bash
cp .env.example .env
```

Set at minimum:

- `APP_SECRET_KEY` — random 32+ byte secret
- `PUBLIC_BASE_URL` and `CORS_ORIGINS` / `TRUSTED_HOSTS` for your environment
- `MONGO_URI` and `MONGO_DB_NAME`
- `QDRANT_URL`
- `LOCAL_AI_URL` if using the local AI sidecar
- `LLM_API_KEY` (or your configured provider credentials)
- Optional: SMTP, Telegram, GEMI, backup and deployment settings

Do **not** commit `.env`. The template contains placeholders only.

### 4. Local AI sidecar (optional)

The matching and semantic pipelines use local models for embeddings and reranking:

```bash
python scripts/run_local_ai.py
```

If you use an external reranker or a different embedding backend, configure the corresponding `EMBEDDING_*` / `RERANK_*` / `LOCAL_AI_*` settings. The optional Modal reranker source is included under `tendersense_modal_reranker/`; it requires its own deployment and credentials, which are not part of this repository.

### 5. Bootstrap public reference data

```bash
python -m scripts.load_cpv_taxonomy data/cpv.json
python -m scripts.seed_authorities
```

These steps are optional for a minimal development instance, but CPV taxonomy and authority seed data improve classification and discovery.

### 6. Run

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

- UI: `http://127.0.0.1:8000/`
- API docs: `http://127.0.0.1:8000/api/docs`
- OpenAPI JSON: `http://127.0.0.1:8000/api/openapi.json`

For background ingestion/matching, use the worker services in `deploy/` or run the corresponding scripts under `scripts/` (for example `run_scheduler.py`, `run_collector_worker.py`, `run_matcher_worker.py`, `run_rematch_worker.py`).

---

## Configuration reference

The full template is `.env.example`. Main groups:

| Group | Examples |
|---|---|
| Application | `APP_ENV`, `APP_SECRET_KEY`, `APP_HOST`, `APP_PORT`, `PUBLIC_BASE_URL` |
| Web security | `CORS_ORIGINS`, `TRUSTED_HOSTS`, `RATE_LIMIT_*`, `SECURITY_HEADERS_ENABLED`, `HSTS_ENABLED` |
| Database | `MONGO_URI`, `MONGO_DB_NAME`, `QDRANT_URL`, `QDRANT_API_KEY` |
| AI | `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL_CHAT`, `LOCAL_AI_URL`, `RERANK_PROVIDER` |
| Matching | `MATCH_AI_GATE_*`, `CRAWLER_MATCH_*`, `CRAWLER_DRAIN_*`, `DOMAIN_POLICY_*` |
| Crawlers / workers | `CRAWLER_ENABLED`, `COLLECTOR_WORKER_ENABLED`, `MATCHER_WORKER_ENABLED`, interval settings |
| Notifications | `SMTP_*`, `TELEGRAM_*`, `NOTIFICATIONS_*`, `PRIORITY_ALERTS_*` |
| External data | `KIMDIS_OPENDATA_*`, `GEMI_API_KEY`, `GEMI_BASE_URL` |
| Billing | `BILLING_*` placeholders shown on invoice-instruction pages |
| Storage | `STORAGE_DIR`, `UPLOAD_DIR`, `TENDER_PDF_DIR` |

---

## Testing

The test suite is designed to run without production services by default (external integrations are mocked/isolated in unit and contract tests).

```bash
python -m pytest tests -q
# Optional timeout guard:
python -m pytest tests -q --timeout=180
```

Verified on this snapshot (Python 3.12): **2,059 tests passed**.

Static/import checks used by CI:

```bash
python -c "import backend.main"
python -c "import backend.core.crawler.scheduler"
python -c "import backend.core.scout.service"
```

---

## Deployment reference

The `deploy/` directory contains service definitions and reference Nginx configuration:

- `tendersense.service` / `tendersense-2.service` — FastAPI web pools
- `tendersense-scheduler.service` — APScheduler crawls, sweeps, alerts and graph jobs
- `tendersense-collector.service` — heavy analytics/backfill collectors
- `tendersense-matcher.service` — bounded index/match queue worker
- `tendersense-heavy.service` — rematch/heavy worker
- `tendersense-ai.service` — local AI sidecar
- `ts-ner-extract.service`, `ts-relations-extract.service`, `ts-canonicalize.service` — semantic enrichment workers
- backup/offsite units and scripts

A practical production topology is a single application node with:

1. Nginx terminating TLS and proxying to the web pool.
2. One scheduler process owning time-based jobs.
3. Dedicated collector/matcher/semantic processes.
4. Local AI sidecar on localhost.
5. MongoDB and Qdrant on private/local interfaces with backups.
6. Scheduled heavy ingestion/matching windows if the workload is bursty.

Production credentials, server addresses, database dumps, private backups and customer-specific operational scripts are intentionally **not** included in this repository.

---

## Security and trust model

- **No secrets in Git:** `.env`, production config, private keys, tokens, invoices, uploads and backups are excluded. Use environment variables or a secret manager.
- **Authentication:** signed JWT sessions, server-side token-version revocation, bcrypt password hashing.
- **Authorization:** admin, supplier, public-authority, organization and tenant-role guards; org-scoped data access and server-side isolation checks.
- **Web hardening:** security headers, rate limiting, TrustedHost/CORS configuration, no-cache API responses and SSRF guards for outbound fetches.
- **AI boundaries:** LLM calls are gated and auditable; AI output is a proposal, not an automatic fact. Bid export has a mandatory evidence/approval gate.
- **Human review:** graph candidates, bids, prices and consequential actions require human approval. Impersonation is short-lived and audited.
- **Provenance:** facts carry source identifiers, evidence and review context; ambiguous matches are shown as candidates, not silently promoted.

---

## Limitations and responsible use

- Public-source ingestion depends on third-party portals; availability, formats and freshness can change.
- AI-generated summaries, classifications and drafts can be wrong. They are decision support, not legal, financial or procurement advice.
- Win-probability and other predictive outputs remain research/decision-support features until validated on sufficient real outcomes.
- The deployment definitions are a reference architecture; high availability, backups, monitoring, licensing and security review must be adapted to the operator's environment.
- Customer data, demo accounts and live operational secrets are deliberately excluded from this public snapshot.

---

## Documentation

- [`USER_GUIDE.md`](USER_GUIDE.md) — product guide and operational workflows
- [`docs/ARCHITECTURE_MAP.md`](docs/ARCHITECTURE_MAP.md) — detailed architecture and invariants
- [`docs/DEVELOPER_GUIDE.md`](docs/DEVELOPER_GUIDE.md) — developer handbook, module map and playbooks
- [`docs/TENDERSENSE_TECHNICAL_NARRATIVE.md`](docs/TENDERSENSE_TECHNICAL_NARRATIVE.md) — technical narrative
- [`docs/UNIFIED_GRAPH_ML_WHITEPAPER.md`](docs/UNIFIED_GRAPH_ML_WHITEPAPER.md) — graph/ML design
- [`bid.txt`](bid.txt) and [`bidnarrative.txt`](bidnarrative.txt) — Bid Room design notes

Some internal operational documents, historical memory, customer-specific notes and security runbooks are intentionally omitted from the public release because they contain private operational context or customer information.

---

## License

**Proprietary.** Copyright © 2026 Infosphere Technologies. All rights reserved. See `pyproject.toml` (`license = { text = "Proprietary" }`). No license is granted for redistribution or commercial use except by explicit written permission.
