"""Application configuration loaded from environment variables.

All settings are validated at startup. Adding new settings requires updating
both `.env.example` and the `Settings` model below.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── App ──
    app_env: Literal["development", "staging", "production"] = "development"
    app_secret_key: str = Field(default="dev-only-not-for-production-change-me", min_length=16)
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    log_level: str = "INFO"
    log_dir: Path = Path("./storage/logs")
    log_rotation_mb: int = 50          # rotate after N MB
    log_retention_days: int = 30        # keep N days of compressed logs

    # ── CORS / Security ──
    # In production set explicit origins, e.g. "https://tendersense.gr,https://app.tendersense.gr"
    cors_origins: str = "*"
    trusted_hosts: str = "*"             # comma-separated; * = disabled
    rate_limit_login_per_min: int = 5    # per IP
    rate_limit_default_per_min: int = 120  # per IP (anonymous)
    rate_limit_authenticated_per_min: int = 600  # per TOKEN — NAT-safe (enterprise!)
    rate_limiting_enabled: bool = True
    # In-memory limiter — must stay False only if you scale to multiple workers.
    trust_proxy_headers: bool = True     # behind nginx/frontend proxy → real IP from X-Forwarded-For
    security_headers_enabled: bool = True
    hsts_enabled: bool = True            # applies only over HTTPS
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: str | None = None
    content_security_policy: str = ""    # empty = sensible default (see middleware.py)

    # ── Admin bootstrap ──
    # Comma-separated emails — όταν αυτοί οι χρήστες κάνουν εγγραφή ή login,
    # προωθούνται αυτόματα σε admin (μη αντιστρεπτό μέχρι να αφαιρεθεί το env).
    # Παράδειγμα: ADMIN_EMAILS=owner@company.gr,admin@company.gr
    admin_emails: str = ""
    # Πού πηγαίνουν οι ειδοποιήσεις νέων εγγραφών (fallback: ADMIN_EMAILS[0]).
    admin_notify_email: str | None = None

    # ── Billing (B2B, χωρίς πάροχο πληρωμών) ──
    # Εμφανίζονται στη σελίδα /buy ως οδηγίες κατάθεσης.
    billing_company_name: str = "Example Company"
    billing_beneficiary: str = "Example Beneficiary"
    billing_vat_number: str = "000000000"
    billing_gemh_number: str = "000000000000"
    billing_iban: str = "GR00 0000 0000 0000 0000 0000 000"
    billing_bank_name: str = "Example Bank"
    billing_iban_secondary: str = ""
    billing_bank_secondary: str = ""
    billing_swift: str = ""
    billing_contact_email: str = "billing@example.com"
    billing_contact_phone: str = "+30 000 000 0000"
    public_base_url: str = "http://localhost:8000"  # για reset-password links

    @property
    def admin_email_list(self) -> list[str]:
        raw = (self.admin_emails or "").strip()
        if not raw:
            return []
        return [e.strip().lower() for e in raw.split(",") if e.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        raw = (self.cors_origins or "").strip()
        if raw in ("", "*"):
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]

    @property
    def trusted_host_list(self) -> list[str]:
        raw = (self.trusted_hosts or "").strip()
        if raw in ("", "*"):
            return ["*"]
        return [h.strip() for h in raw.split(",") if h.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    # ── LLM (DeepSeek V4, OpenAI-compatible) ──
    # Από 15/9/2026: ΟΛΕΣ οι κλήσεις σε deepseek-flash (V4.1-Flash, 1M
    # context, thinking mode) — πιο γρήγορο & ~4x φθηνότερο από V4-Pro.
    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: str = ""
    llm_model_chat: str = "deepseek-flash"
    llm_model_reasoner: str = "deepseek-flash"
    llm_model_flash: str = "deepseek-flash"
    # Structured extraction (JSON): non-thinking model — γρήγορο/φθηνό.
    # Fallback στο reasoner αν το endpoint δεν το υποστηρίζει.
    llm_model_intel: str = "deepseek-chat"
    # Optional secondary provider (OpenAI-compatible, e.g. Mistral).
    # Disabled unless LLM_FALLBACK_API_KEY is set; primary remains DeepSeek.
    llm_fallback_enabled: bool = True
    llm_fallback_base_url: str = "https://api.mistral.ai/v1"
    llm_fallback_api_key: str = ""
    llm_fallback_model: str = "mistral-small-latest"
    # PAUSE: όταν true, ΚΑΜΙΑ κλήση δεν βγαίνει προς το LLM. Οι μηχανισμοί
    # που έχουν fallback/χειρισμό σφάλματος συνεχίζουν ήπια (match gate →
    # chunk failed, pulse → fallback, agents → skip). Αλλαγή .env απαιτεί
    # restart (cached settings). Για ξεπάγωμα + catch-up: scripts/thaw_ai.py
    llm_paused: bool = False
    # V4-Pro capabilities: 1M-token context window, up to 384k output tokens.
    # We exploit the large context to stop truncating tenders/products and to
    # let agents reason over full διακηρύξεις instead of aggressive slices.
    llm_context_window: int = 1_000_000
    # Absolute ceiling for output budget (V4-Pro hard limit).
    llm_max_output_tokens: int = 384_000
    # Default per-call output budget for agents that need long outputs
    # (analyzer, drafters, pricing, competitor intel). min 100k by design.
    llm_max_tokens: int = 131_072
    llm_temperature: float = 0.2
    llm_request_timeout_sec: float = 300.0
    # Μέγιστες ταυτόχρονες κλήσεις προς το LLM (global semaphore στο
    # llm_client). Προστατεύει από 429 rate limits σε πολλούς χρήστες.
    llm_max_concurrency: int = 10
    # Global ημερήσιο όριο κόστους LLM (€). Όταν ξεπεραστεί → μπλοκάρονται
    # όλες οι κλήσεις μέχρι την επόμενη μέρα + alert. Kill switch, όχι στόχος.
    llm_daily_budget_eur: float = 10.0

    # ── Embeddings ──
    # Qdrant is the vector store; this provider only generates vectors.
    # «local» (default): self-hosted multilingual model στον δικό μας server
    # — δωρεάν, χωρίς API rate limits (Jina/OpenAI χρειάζονται balance).
    embedding_provider: Literal["local", "jina", "openai"] = "local"
    # Local E5 is the production embedding model. `embedding_model` remains
    # for legacy API-provider compatibility only.
    embedding_model: str = "intfloat/multilingual-e5-large"
    embedding_local_model: str = "intfloat/multilingual-e5-large"
    embedding_dim: int = 1024
    embedding_base_url: str = "https://api.jina.ai/v1"
    embedding_api_key: str | None = None
    # ── Jina — LEGACY/DISABLED ──────────────────────────────────────────
    # ΔΕΝ χρησιμοποιείται πλέον (no balance/402). Embeddings, reranker και
    # segmenter τρέχουν στο ΤΟΠΙΚΟ μοντέλο (/opt/ts-ai — run_local_ai.py)
    # και το tender enrichment στο local fetch (web/local_fetch.py).
    # Τα jina_* settings μένουν μόνο για ιστορικό/rollback.
    jina_api_key: str | None = None
    jina_api_url: str = "https://api.jina.ai/v1"
    jina_reranker_enabled: bool = False
    jina_reranker_model: str = "jina-reranker-v2-base-multilingual"
    jina_reranker_timeout_sec: float = 8.0
    # ── Local reranker (αντικαθιστά το Jina — άδειο/402) ────────────────
    # BAAI/bge-reranker-v2-m3: ελληνικά άριστα, 18ms/pair σε CPU, δωρεάν.
    rerank_provider: Literal["local", "modal", "auto", "jina"] = "local"
    rerank_model: str = "BAAI/bge-reranker-v2-m3"
    rerank_max_length: int = 1024
    modal_rerank_url: str = ""
    modal_rerank_key: str = ""
    modal_rerank_secret: str = ""
    modal_rerank_timeout_sec: float = 60.0
    modal_rerank_cooldown_sec: int = 300
    rerank_control_path: str = "/var/www/tendersense/storage/rerank_control.json"
    rerank_modal_queue_threshold: int = 300
    rerank_modal_oldest_minutes: int = 60
    rerank_modal_idle_minutes: int = 15
    # Hard software guard: maximum active GPU wall-clock per UTC day in auto
    # mode. At one warm A10G (8 CPU, 16 GiB), 2h is about $3.20.
    rerank_modal_daily_gpu_hours: float = 2.0
    # ── Local AI inference service (tendersense-ai: 127.0.0.1:8310) ─────
    # Ένα process φορτώνει τα τοπικά μοντέλα για ΟΛΟΥΣ τους workers (HTTP).
    # Fallback: in-process load (lazy) — graceful, ποτέ σιωπηλό.
    local_ai_url: str = "http://127.0.0.1:8310"
    local_ai_timeout_sec: float = 300.0
    jina_reader_enabled: bool = False
    jina_reader_url: str = "https://r.jina.ai"
    jina_reader_timeout_sec: float = 45.0
    jina_search_enabled: bool = False
    jina_search_url: str = "https://s.jina.ai"
    jina_search_timeout_sec: float = 45.0
    # ── Open-source web search (χωρίς keys) ──
    # Primary: DDGS (DuckDuckGo, MIT) — καμία ρύθμιση. Προαιρετικά SearXNG
    # (self-hosted metasearch) για περισσότερη σταθερότητα/ιδιωτικότητα.
    searxng_url: str | None = None
    telegram_sense_channels: str = ""  # CSV handles (t.me/s!) — data centers/υποδομές
    euro2day_feeds: str = ""           # CSV «name:catid=NN» (κενό = DEFAULT_FEEDS)
    euro2day_enabled: bool = True      # 📰 Euro2day RSS → signals (spikes!)
    xa_announcements_enabled: bool = True  # 🏛 ΧΑ/Euronext ανακοινώσεις (browser!)
    otx_api_key: str = ""              # OTX AlienVault (cyber watchtower!)
    greynoise_api_key: str = ""        # GreyNoise (enrichment v2)
    eodhd_api_key: str = ""            # EODHD (ΧΑΑ daily closes — fallback!)
    # ── Dark Web Intelligence (XDART-Φ adapted — CLEARNET ONLY!) ──
    # Isolated dirty pool (dark_signals_raw) — ΠΟΤΕ ανάμειξη με τα
    # verified data! DISABLED by default (fail-closed) — enable explicitly.
    # ΣΗΜΑΝΤΙΚΟ: CSV strings (όπως telegram_sense_channels) — ΟΧΙ list
    # (pydantic-settings απαιτεί JSON για list fields στο env!).
    darkweb_enabled: bool = False
    darkweb_collection_interval: int = 10800  # seconds (3h — 3-4h cadence)
    darkweb_telegram_channels: str = (
        "vxunderground,RedPacketSecurity,secharvester"
    )  # public channels με web preview (verified 2026-04-28)
    darkweb_ahmia_enabled: bool = False  # JS-rendered — χρειάζεται headless
    darkweb_paste_enabled: bool = True   # pastebin public archive
    darkweb_rss_enabled: bool = True     # CISA/BleepingComputer/HackerNews
    darkweb_rss_feeds: str = (
        "https://www.cisa.gov/cybersecurity-advisories/all-advisories.xml,"
        "https://www.bleepingcomputer.com/feed/,"
        "https://feeds.feedburner.com/TheHackersNews"
    )
    darkweb_threat_keywords: str = (
        "ransomware,data breach,cyberattack,ddos,"
        "supply chain attack,zero-day,"
        "Greece,greek,public sector,government"
    )
    darkweb_intelx_key: str = ""       # IntelligenceX (optional)
    darkweb_darkowl_key: str = ""      # DarkOwl (optional, paid)
    darkweb_ransomwatch_enabled: bool = True  # victim announcements (free!)
    # Ελληνικά ερευνητικά μέσα (Reporters United, Solomon κ.ά.) — έρευνες
    # για δημόσιες συμβάσεις/εταιρικά συμφέροντα/λογοδοσία!
    darkweb_gr_media_enabled: bool = True
    darkweb_gr_media_feeds: str = (
        # Investigative / accountability
        "https://www.reportersunited.gr/feed/,"
        "https://wearesolomon.com/feed/,"
        # Greek business / markets / companies
        "https://www.euro2day.gr/rss.ashx?catid=122,"
        "https://www.euro2day.gr/rss.ashx?catid=124,"
        "https://www.euro2day.gr/rss.ashx?catid=123,"
        "https://www.euro2day.gr/rss.ashx?catid=148,"
        "https://www.insider.gr/rss,"
        "https://www.newmoney.gr/feed/,"
        "https://www.naftemporiki.gr/rss,"
        "https://www.banks.com.gr/feed/,"
        "https://www.sofokleousin.gr/feed/,"
        "https://www.politic.gr/feed/,"
        "https://www.protothema.gr/rss/,"
        "https://www.ertnews.gr/feed/,"
        "https://news.google.com/rss/search?q=site:capital.gr&hl=el&gl=GR&ceid=GR:el,"
        "https://news.google.com/rss/search?q=site:economico.gr&hl=el&gl=GR&ceid=GR:el,"
        "https://news.google.com/rss/search?q=site:insider.gr&hl=el&gl=GR&ceid=GR:el,"
        "https://news.google.com/rss/search?q=site:newmoney.gr&hl=el&gl=GR&ceid=GR:el,"
        "https://news.google.com/rss/search?q=site:naftemporiki.gr&hl=el&gl=GR&ceid=GR:el,"
        # Exact company query (public Google News RSS) — high-signal demo source
        "https://news.google.com/rss/search?q=%22Space+Hellas%22&hl=el&gl=GR&ceid=GR:el"
    )
    darkweb_gr_media_keywords: str = (
        "συμβασ,αναθεσ,διαγωνισμ,δημο,εταιρει,λογοδοσ,διαφαν,"
        "συμφερ,υπουργ,νοσοκομ,οργανισμ,χρηματοδοτ,μιζ,σκανδαλ,"
        "εξοπλισμ,προμηθει,υποδομ,data center,"
        # Business/market coverage for Intel Watch:
        "κέρδ,τζίρ,αποτελέσ,μετοχ,χρηματιστ,ομολογ,μέρισμ,"
        "εξαγορ,συγχών,επένδυ,άμυνα,αμυντ,κυβερνο,ψηφιακ,"
        "τηλεπικοινων,τεχνολογ,πληροφορ,καινοτομ,startup,"
        "απόλυσ,προσλήψ,διευθυντ,ανάδοχ,προσφορ,προσφυγ,"
        "αρχαιολογ,πωλητήρ,μουσε,πολιτισμ,υππο,οδαπ,radiant"
    )
    # Vouliwatch — κοινοβουλευτικός έλεγχος (official Public API, ODC-BY!)
    # Μέσω playwright (Cloudflare JS challenge — data center IPs blocked!)
    darkweb_vouliwatch_enabled: bool = True
    darkweb_min_credibility: float = 0.05
    darkweb_triage_batch_size: int = 10
    darkweb_reactivation_threshold: float = 0.35
    darkweb_max_signal_age_hours: int = 168  # 7 days
    # ── Research Oracle (XDART-Φ CrossSystemLearner port) ──
    # On-demand ακαδημαϊκή αναζήτηση (arXiv + OpenAlex + Springer + Zenodo!)
    cross_domain_mailto: str = "info@tendersense.gr"  # OpenAlex polite pool
    springer_api_key: str = ""  # Springer Nature OA (10M+ papers — optional!)
    websearch_timeout_sec: float = 25.0
    jina_segmenter_enabled: bool = False
    jina_segmenter_timeout_sec: float = 30.0
    jina_segmenter_max_chunk_chars: int = 2500
    jina_deepsearch_enabled: bool = False
    jina_deepsearch_url: str = "https://deepsearch.jina.ai/v1"
    jina_deepsearch_model: str = "jina-deepsearch-v1"
    jina_deepsearch_timeout_sec: float = 240.0
    jina_classifier_enabled: bool = False
    jina_classifier_model: str = "jina-embeddings-v3"
    jina_classifier_timeout_sec: float = 30.0

    # ── Perception Layer (Πράκτορας Πελάτη) ──
    # Εξωτερικές πηγές με σύντομη παρατηρήσιμη αλυσίδα: UCDP (συγκρούσεις),
    # FRED (Brent/πληθωρισμός), Finnhub (αγορές), Brave (αναζήτηση).
    perception_enabled: bool = True
    ucdp_api_token: str | None = None
    fred_api_key: str | None = None
    finnhub_api_key: str | None = None
    brave_search_api_key: str | None = None
    market_pulse_interval_hours: int = 24
    market_pulse_brent_series: str = "DCOILBRENTEU"

    # ── Domain detection ──
    domain_detector_top_k: int = 3
    domain_detector_min_score: float = 0.15
    domain_detector_sample_products: int = 80
    domain_policy_enabled: bool = True
    domain_policy_min_confidence: float = 0.55
    domain_policy_sample_products: int = 80

    # ── Mongo ──
    mongo_uri: str = "mongodb://localhost:27017"
    mongo_db_name: str = "tendersense"

    # ── Chroma ──
    chroma_persist_dir: Path = Path("./storage/chroma_data")

    # ── Storage ──
    storage_dir: Path = Path("./storage")
    upload_dir: Path = Path("./storage/uploads")
    tender_pdf_dir: Path = Path("./storage/pdfs")

    # ── Auth ──
    jwt_algorithm: str = "HS256"
    # 12h — security hardening για εταιρικά δεδομένα (logout/token_version
    # revocation παραμένει άμεσο). Πριν ήταν 7 ημέρες.
    jwt_expire_min: int = 60 * 12

    # ── Ingestion limits ──
    ingestion_max_file_mb: int = 50
    ingestion_max_uncompressed_mb: int = 200
    ingestion_max_pages: int = 300
    ingestion_web_max_pages: int = 1000
    # Διαλογική συνέντευξη στο chat onboarding: ο agent κάνει 2-3 γρήγορες
    # clarifying ερωτήσεις (με CPV context) πριν συνθέσει τις παροχές.
    ingestion_interview_enabled: bool = True
    ingestion_interview_max_questions: int = 3
    ingestion_web_rate_limit_sec: float = 0.3
    ingestion_web_concurrency: int = 8
    ingestion_web_max_playwright: int = 8

    # ── Crawler ──
    crawler_user_agent: str = (
        "Mozilla/5.0 (compatible; TenderSenseBot/0.2; +https://tendersense.gr/bot)"
    )
    crawler_request_timeout: float = 25.0
    crawler_rate_limit_sec: float = 1.5
    crawler_max_concurrent: int = 3
    crawler_max_retries: int = 3
    crawler_isupplies_page_size: int = 50
    crawler_max_pages_per_source: int = 200
    crawler_active_interval_min: int = 15
    # iSupplies: authorities ανά scheduler run (cursor με wrap-around) — το
    # πλήρες sweep (~40 authorities) ξεπερνούσε τα 30' και έσκαγε στο timeout.
    # 12/run + parallel 2: ο κύκλος των 39 authorities ολοκληρώνεται σε
    # ~2 runs (~30-40') αντί 7 runs (~1h45) — κρίσιμο για SLO ≤24h.
    crawler_isupplies_authorities_per_run: int = 12
    # Χρονικό budget ανά scheduler run (bounded parallel με deadline):
    # ό,τι δεν πρόλαβε μένει για το επόμενο run — ουδέποτε heavy timeout.
    crawler_isupplies_run_budget_sec: int = 600
    # Παράλληλες authorities ανά run (ο server κόβει σε >2 connections).
    crawler_isupplies_concurrency: int = 2
    crawler_completed_interval_hours: int = 24
    # 30' αντί 15': ένα πλήρες sweep δεν χωρά σε 15' και γέμιζε την ουρά
    # heavy jobs με διπλότυπα (χρόνια timeouts). Με το budgeted queue
    # (crawler_match_budget_per_run) κάθε run προχωράει χωρίς να βουλώνει.
    crawler_diavgeia_interval_min: int = 30
    crawler_diavgeia_window_days: int = 1
    # Detail-fetch budget ανά sweep (τα υπόλοιπα εμπλουτίζονται από το
    # enrich_details job) — χωρίς αυτό το fetch έσκαγε στα 30' με μεγάλα
    # ημερήσια windows.
    crawler_diavgeia_detail_budget: int = 300
    # Χρονικό όριο για το index/match drain ανά run (δευτ.) — το match_tenders
    # με LLM gate δεν πρέπει να τρώει όλο το heavy-job budget.
    # Job-level drain budget (pending_drain): το βαρύ index/match της ουράς
    # τρέχει out-of-band από τα crawls, με checkpoint ανά slice (restart-safe).
    crawler_drain_budget_sec: int = 600
    # Φάση 1 του drain: index-only items/run (χωρίς LLM — γρήγορα).
    crawler_index_budget_per_run: int = 600
    crawler_index_timeout_sec: int = 600
    # Inline drain εντός crawl: μόνο όσο για να μην αδειάζει το API response —
    # το υπόλοιπο το αναλαμβάνει ο pending_drain job.
    crawler_inline_drain_sec: int = 60
    crawler_kimdis_interval_min: int = 60
    crawler_kimdis_window_days: int = 1
    crawler_kimdis_max_records: int = 100
    # Όριο index+match ανά heavy run — τα υπόλοιπα προχωρούν στο επόμενο
    # (ουρά crawler_pending_tenders, progressive· ποτέ 30' timeout).
    crawler_match_budget_per_run: int = 250
    # Batched full matcher calls; no loss of AI-gate coverage.
    crawler_match_group_size: int = 5
    crawler_match_concurrency: int = 4
    crawler_match_timeout_sec: int = 300
    crawler_match_wave_size: int = 40
    # New tenders must not wait behind a large historical backlog.
    crawler_fresh_ratio: float = 0.6
    crawler_fresh_window_minutes: int = 60
    crawler_claim_max_attempts: int = 3
    crawler_pending_cap: int = 2000
    pending_match_claim_max_attempts: int = 3
    pending_match_timeout_sec: int = 600
    # ΚΗΜΔΗΣ Open Data API (BI layer) — δωρεάν, CC BY 4.0
    kimdis_opendata_enabled: bool = True
    kimdis_opendata_interval_hours: int = 24
    kimdis_opendata_window_days: int = 2
    bi_compute_enabled: bool = True
    bi_compute_interval_hours: int = 24
    # Ραντάρ λήξης — ποιοτικά φίλτρα (εφάπαξ αναθέσεις & απευθείας ανάθεση
    # <30k δεν είναι "ανανεώσιμες συμβάσεις" — είναι θόρυβος).
    bi_radar_min_duration_days: int = 90
    bi_radar_min_value_eur: int = 30_000
    bi_radar_blocked_cpv_prefixes: str = "92,7995"  # πολιτιστικά + εκδηλώσεις
    # Περιοδικότητα: ≥3 εμφανίσεις για αξιόπιστο μοτίβο (2 = μία διάσταση,
    # στατιστικά αναξιόπιστο).
    bi_recurring_min_appearances: int = 3
    crawler_eshdis_interval_min: int = 30
    crawler_eshdis_window_days: int = 1
    crawler_eshdis_max_records: int = 50
    crawler_enabled: bool = True
    # Run heavy collector/analytics jobs in scripts.run_collector_worker
    # instead of the scheduler event loop.
    collector_worker_enabled: bool = False
    # Drain crawler/match queues in a dedicated process, not the scheduler loop.
    matcher_worker_enabled: bool = False
    # Auto-outcome closer (ΑΦΜ × ΚΗΜΔΗΣ → won/awarded_elsewhere) — light job.
    match_outcomes_enabled: bool = True
    match_outcomes_interval_hours: int = 12
    # Ημερήσια snapshots του pipeline (Company BI) για trend/portfolio.
    portfolio_snapshots_enabled: bool = True
    # Participation extraction από αποφάσεις κατακύρωσης (budgeted batch job).
    # 60/3h = 480/μέρα: contracts (11k backlog) + awards high-value (Β.2.1
    # πρακτικά / Δ.2.x κατακυρώσεις — 8.6k με έτοιμο document_url).
    # Μετρημένο: 30 items σε 33s (awards), per-item hard timeout 150s.
    participation_extract_enabled: bool = True
    participation_extract_budget: int = 60
    participation_extract_interval_hours: int = 3
    # FundSense F8a — ingest χρηματοδοτικών πηγών σε fs_opportunities (additive).
    fundsense_ingest_enabled: bool = True
    fundsense_ingest_interval_hours: int = 6
    # InvestSense Phase 1 — early signals (sources framework, additive)
    investsense_ingest_enabled: bool = True
    investsense_ingest_interval_hours: int = 12
    # ΕΣΠΑ κατάλογος πράξεων: κρατάμε πράξεις με start_year >= αυτό (48k σύνολο
    # — θέλουμε τα «έρχονται/τρέχουν τώρα»).
    espa_min_start_year: int = 2026

    # ── Optional integrations ──
    telegram_bot_token: str | None = None
    # Microsoft Teams incoming webhook (για τους χρήστες με teams_enabled)
    teams_webhook_url: str | None = None
    # TED Europa API key (EU Login — για Visualisation/Validation· Search δουλεύει χωρίς)
    ted_api_key: str | None = None
    # Λίστα-στόχος sites φορέων για monitoring (comma-separated URLs)
    site_watch_urls: str = ""
    telegram_chat_id: str | None = None
    brave_search_api_key: str | None = None
    # ΓΕΜΗ Open Data API (εταιρικά στοιχεία ανά ΑΦΜ) — 8 req/min
    gemi_api_key: str | None = None
    # NASA FIRMS (Perception Layer / Watchtower — πυρκαγιές)
    firms_map_key: str = ""
    # On-prem license signing secret (licensing.py)
    onprem_license_secret: str = ""
    gemi_base_url: str = "https://opendata-api.businessportal.gr/api/opendata/v1"
    gemi_rate_per_min: int = 7  # κάτω από το όριο των 8
    gemi_documents_enabled: bool = True
    gemi_documents_batch: int = 2
    fr_api_key: str | None = None
    fr_base_url: str = "https://api.financialreports.eu"
    fr_timeout_sec: int = 45
    fr_cache_days: int = 30

    # ── Notifications ──
    notifications_enabled: bool = True
    notifications_interval_min: int = 10
    notifications_app_base_url: str = "http://localhost:8000"

    # SMTP (optional — emails are skipped if not configured)
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_use_tls: bool = True
    smtp_from_email: str | None = None
    smtp_from_name: str = "TenderSense"

    # ── AI Agents auto-run ──
    # Quality-first: DeepSeek V4-Pro calls are allowed when they improve
    # matching, pricing, drafts, and decision support.
    agents_auto_enabled: bool = True
    agents_auto_interval_min: int = 15
    agents_auto_min_match_score: float = 0.6
    agents_auto_batch_size: int = 5         # max tenders per sweep
    agents_auto_run_pricing: bool = True
    agents_auto_run_drafter: bool = True    # quality-first: use V4-Pro when it improves outcome

    # ── Heavy job runtime ──
    # Φραγή χρόνου για κάθε heavy job (crawls/rematch/agents) ώστε ένα
    # κολλημένο job να μην μπλοκάρει για πάντα ολόκληρη την ουρά.
    heavy_job_timeout_sec: int = 1800            # 30′ · 0 = χωρίς timeout

    # ── Scout (προληπτική σάρωση pre-tender πηγών ανά χρήστη) ──
    # Κάθε κύκλος: incremental ανάγνωση νέων docs από signals/funding/
    # deliberations/TED (+warm twins) → ντετερμινιστικό φίλτρο → AI
    # επιβεβαίωση με κατάλογο+CPV → verdicts, agent events, push.
    scout_enabled: bool = True
    scout_interval_minutes: int = 150            # 2.5 ώρες
    scout_initial_lookback_days: int = 7         # πρώτος κύκλος χωρίς watermark
    scout_max_docs_per_corpus: int = 400         # docs ανά corpus ανά batch
    scout_drain_batches: int = 3                 # batches ανά κύκλο (backlog drain)
    scout_max_candidates_per_user: int = 40      # φραγή AI ανά χρήστη/κύκλο
    scout_query_items: int = 5                   # catalog items ως semantic queries
    scout_max_users: int = 500
    scout_notify_enabled: bool = True
    scout_notify_min_score: float = 0.7          # κάτω από αυτό: γεμίζει σελίδες, χωρίς push
    scout_notify_max_items: int = 5
    scout_notify_cooldown_min: int = 360         # min χρόνος μεταξύ push ανά χρήστη

    # ── Compliance refresh (νυχτερινό) ──
    # Ανανεώνει cached Compliance Matrix όλων των χρηστών: αλλαγές κανόνων,
    # νέα έγγραφα Knowledge, νέες αναλύσεις. Χωρίς χειροκίνητο force.
    compliance_refresh_enabled: bool = True
    compliance_refresh_hour: int = 4             # 04:30 Europe/Athens
    compliance_refresh_min_age_hours: int = 20   # report «φρέσκο» έως 20h
    compliance_refresh_max_per_user: int = 25    # φραγή κόστους/χρήστη/βράδυ
    compliance_refresh_create_min_score: float = 0.55  # δημιουργία missing reports
    compliance_refresh_global_max: int = 400     # συνολική φραγή/βράδυ

    # ── Matching AI gate ──
    # Numeric CPV/keyword/embedding scores create a shortlist. The AI gate is
    # the final compatibility check: does this product actually cover what the
    # Greek tender asks for, including Greek↔English technical synonyms?
    match_ai_gate_enabled: bool = True
    # An AI "compatible" verdict is NECESSARY but the bar is high — we want real
    # technical fit, not generic same-domain similarity.
    match_ai_gate_min_confidence: float = 0.72
    match_ai_gate_timeout_sec: float = 120.0
    match_ai_gate_max_context_chars: int = 24000
    # Batched gate: scores N tender candidates per single LLM call (per product).
    # V4-Pro's 1M context lets us send FULL tender requirements per candidate
    # instead of a 520-char teaser, so keep the batch small and the slices fat.
    # (2026-08-16) batch_size = llm_candidates_per_product: ΟΛΟΙ οι candidates
    # ενός προϊόντος πάνε σε ΕΝΑ call — το μοντέλο βλέπει όλη την εικόνα και
    # κάνει cross-referencing μεταξύ tenders, όχι αποφάσεις σε απομόνωση.
    match_ai_gate_batch_size: int = 32
    match_ai_gate_batch_concurrency: int = 3
    match_ai_gate_product_concurrency: int = 3
    match_ai_gate_llm_candidates_per_product: int = 32
    match_ai_gate_batch_timeout_sec: float = 300.0

    # 402 «Insufficient Balance»: cooldown πριν ξαναδοκιμάσουμε το gate —
    # αλλιώς μένει σβηστό για πάντα μέχρι restart (auto-recovery).
    match_balance_retry_minutes: int = 30
    # LLM TRIAGE (2026-08-19): πριν το πλήρες gate, ο DeepSeek κρίνει σε
    # φτηνά batches ποιοι από ΟΛΟΥΣ τους eligible candidates είναι καν
    # στην ίδια κατηγορία προϊόντος (καταλαβαίνει γάντια==γαντιών==gloves,
    # CPV check-digit διαφορές κλπ). Αντικαθιστά το «κόψιμο στους 32 με
    # embed/rerank» που έπνιγε τα CPV-exact matches. Fail-open: αν το triage
    # σπάσει, οι candidates πάνε στο gate όπως πριν.
    match_triage_enabled: bool = True
    match_triage_batch_size: int = 40
    match_triage_min_candidates: int = 40
    match_triage_timeout_sec: float = 240.0
    # Full-context slices (2026-08): every candidate sends the complete
    # requirement text the gate needs to adjudicate real technical fit.
    match_ai_gate_batch_tender_chars: int = 12000
    match_ai_gate_batch_product_chars: int = 6000
    # Two-pass gate (2026-08): ambiguous first-pass verdicts (lo ≤ conf < hi)
    # get a second DeepSeek call with explicit step-by-step reasoning. The
    # second verdict wins. Cost hits only the hard cases.
    match_ai_gate_two_pass_enabled: bool = True
    match_ai_gate_two_pass_lo: float = 0.50
    match_ai_gate_two_pass_hi: float = 0.90
    # ── Agent Review Board (consensus σε borderline ζεύγη) ──────────────
    # Αντικαθιστά το single two-pass escalation με 3 εξειδικευμένους reviewers
    # (domain/scope/skeptic) + consensus. Default off → A/B πριν production.
    match_review_board_enabled: bool = False
    match_review_board_veto_confidence: float = 0.85
    match_review_board_max_tokens: int = 4000
    # DETERMINISTIC PRE-FILTER (huge speed-up): with the strict deterministic
    # gate active, a candidate whose deterministic ceiling (best-case final with
    # a perfect AI=1.0 verdict) is below the persist threshold can NEVER persist.
    # Skip the expensive LLM gate for those candidates — zero precision loss,
    # eliminates the bulk of off-domain LLM calls.
    match_ai_gate_prefilter_enabled: bool = True
    # AI-FIRST DECISION (2026-06-28): the DeepSeek gate is the authority on
    # compatibility. With the gate now seeing FULL tender requirements (2600
    # chars/candidate) and a high bar (min_confidence=0.72), a positive verdict
    # CARRIES the match; the deterministic hybrid score (embed/rerank/keyword/
    # cpv) becomes a *ranking* signal, not a veto. This also disables the
    # deterministic pre-filter (guarded by this flag in matching/service.py), so
    # every candidate surviving the cheap domain firewall reaches the LLM gate —
    # exactly the "retrieve everything → let the smart AI find & decide" flow.
    # Set True to restore the strict "deterministic score must also clear the
    # threshold" precision gate (fewer matches, no reliance on the gate alone).
    # (2026-08-19) ΓΥΡΙΣΕ ΣΕ STRICT: το legacy mode (False) έβαζε
    # «acceptance floor» max(raw, threshold+lift) — δηλαδή κάθε AI-accepted
    # match έπαιρνε αυτόματα σκορ πάνω από το threshold ακόμα κι όταν τα
    # components αθροίζονταν πολύ κάτω (π.χ. 32% → 58%). Τώρα: το raw
    # deterministic score πρέπει να περνάει το threshold μόνο του· το AI
    # δίνει μόνο μικρό lift. Σε συνδυασμό με το CPV-renormalization (engine).
    match_require_deterministic_support: bool = True
    # Small lift for strong AI verdicts so a clear match sitting just under the
    # threshold is not lost (only applied when deterministic support is on).
    match_ai_acceptance_floor_weight: float = 0.35
    # Mongo CPV-root retrieval branch: ignore coarse 2-digit roots (e.g. "33"
    # pulls thousands of unrelated tenders). Require ≥ this many digits so the
    # broad branch only fires for precise LLM-policy prefixes.
    match_cpv_root_min_digits: int = 3

    # ── Semantic keyword scoring (local E5 embeddings) ──
    # The deterministic keyword signal used to be literal + fuzzy string match,
    # which is blind to Greek↔English technical synonyms ("CGM" vs "συνεχής
    # καταγραφή γλυκόζης"). We embed product terms and tender chunks with the local E5 model
    # and count semantic hits, so real matches gain deterministic support and
    # clear the strict persist threshold. Never lowers the literal score.
    match_semantic_keyword_enabled: bool = True
    match_semantic_keyword_threshold: float = 0.55   # cosine similarity to count a hit
    match_semantic_keyword_saturation: int = 5       # term-hits for a full 1.0 score
    match_semantic_keyword_max_terms: int = 24
    match_semantic_keyword_max_chunks: int = 8
    match_semantic_keyword_chunk_chars: int = 480
    # Quality-first retrieval: broad Chroma/Mongo recall, local reranker narrows
    # the pool, then DeepSeek V4-Pro adjudicates compatibility.
    match_retrieval_top_k_products_per_tender: int = 120
    match_retrieval_top_k_tenders_per_product: int = 360
    # Quick-verify pipeline: parallel products + rerank/AI limits
    match_verify_product_concurrency: int = 3
    match_verify_rerank_top: int = 80
    match_verify_ai_top: int = 40
    match_mongo_top_k_tenders_per_product: int = 360
    # Legacy names kept for env compatibility; the actual reranker is local.
    match_jina_rerank_candidates_per_tender: int = 90
    match_jina_rerank_candidates_per_product: int = 90
    match_retrieval_queries_per_item: int = 4
    match_rerank_query_max_chars: int = 6000
    match_rerank_document_max_chars: int = 4000

    # ── Opportunity Command Center ──
    # The per-tender agent pipeline (analyzer→compliance→pricing→package→bid) is
    # serial *within* a tender (downstream agents need the analysis), but tenders
    # are independent — process several concurrently to cut multi-hour refreshes.
    opportunities_refresh_concurrency: int = 3
    # Funnel: τα ακριβά στάδια (pricing/draft/bid) ΔΕΝ τρέχουν όταν η κάλυψη
    # απαιτήσεων είναι πρακτικά μηδέν — γλιτώνουμε 3/5 του κόστους στα άσχετα.
    opportunities_low_coverage_skip_threshold: float = 0.05
    # Quality gate για preemptive refresh: μόνο matches με AI confidence >= αυτό.
    opportunities_refresh_min_ai_confidence: float = 0.85
    # ── Rematch (heavy) ──────────────────────────────────────────────────
    # Ωράριο: Δευ 06:00 → Παρ 15:00 (Europe/Athens) — Σαβ/Κυρ κλειστά.
    # ── Rematch (heavy) ──────────────────────────────────────────────────
    # ΠΑΛΑΙΟ artifact: το window υπήρχε όταν τα AI κόστη ήταν ακριβά.
    # Από 2026-10-12: ΑΝΟΙΧΤΟ ΠΑΝΤΑ (ο πελάτης αλλάζει κατάλογο και ΣΚ!)
    # — η προστασία κόστους = queue/worker (20s) + leases + heavy-lock.
    rematch_window_enabled: bool = False
    # Dedicated worker (scripts/run_rematch_worker.py): parallel jobs.
    rematch_worker_concurrency: int = 3
    rematch_worker_interval_sec: int = 20
    # Per-agent step budgets. V4-Pro is the quality model — give the analyzer room
    # to read the full διακήρυξη instead of timing out into the lightweight fallback.
    opportunities_analyzer_timeout_sec: int = 300
    opportunities_default_step_timeout_sec: int = 300

    # ── Tender enrichment (local fetch) ──
    enrichment_max_concurrent: int = 6
    enrichment_detail_concurrency: int = 4

    # ── Priority alerts ──
    priority_alerts_enabled: bool = True
    priority_alerts_interval_min: int = 15

    # ── Admin self-alerts (Telegram προς τον operator) ──
    admin_alerts_interval_min: int = 30

    # ── Deadline Engine (κλιμάκωση D-7/D-3/D-1 για interested matches) ──
    deadline_reminders_interval_min: int = 30
    deadline_reminder_hours: int = 168  # ορίζοντας: D-7/D-3/D-1 (max = 168h!)

    # ── Proactive daily insights digest ──
    insights_digest_enabled: bool = True

    # ── Watchlist («Ακολουθώ») — κινήσεις watched φορέων/εταιρειών/CPV ──
    watchlist_enabled: bool = True
    watchlist_sweep_interval_min: int = 15

    # ── Έξυπνος γράφος αγοράς (ΚΗΜΔΗΣ AWARDED_TO/PARTNERED_WITH + ranks) ──
    market_graph_refresh_enabled: bool = True
    market_graph_refresh_days: int = 1  # DAILY rebuild + PageRank (25s — freshness!)

    # ── ΓΕΜΗ ownership enrichment (SHAREHOLDER_OF/SUBSIDIARY_OF, throttled) ──
    market_graph_enrich_enabled: bool = True
    market_graph_enrich_batch: int = 30       # ΑΦΜ/run (7/min rate limit!)
    market_graph_enrich_interval_min: int = 60
    tender_graph_enabled: bool = True
    tender_graph_hours: int = 6
    graph_predictions_enabled: bool = False
    graph_prediction_min_validation_periods: int = 2
    graph_preview_enabled: bool = True
    graph_preview_orgs: str = "spacehellas,ideal"
    chain_edges_historical_enabled: bool = True
    chain_edges_historical_batch: int = 200
    chain_edges_historical_interval_min: int = 30

    # ── ΧΑΑ daily closes (prices → market_quotes, 18:10!) ──
    market_prices_enabled: bool = True
    # ── Financials backfill (ΓΕΜΗ ισολογισμοί → invest_financials, 20/30') ──
    financials_backfill_enabled: bool = True

    # ── Sanctions (UN + OFAC δημόσιες λίστες → market_companies flags) ──
    sanctions_enabled: bool = True
    sanctions_refresh_days: int = 7

    # ── Portfolio Sentinel (early-warning monitored εταιρειών) ──
    portfolio_sentinel_enabled: bool = True
    portfolio_sentinel_days: int = 7

    @field_validator(
        "chroma_persist_dir", "storage_dir", "upload_dir", "tender_pdf_dir", "log_dir", mode="before"
    )
    @classmethod
    def _resolve_path(cls, v: object) -> Path:
        return Path(str(v)).expanduser().resolve()

    @field_validator("app_secret_key")
    @classmethod
    def _check_secret(cls, v: str) -> str:
        weak = {
            "changeme", "changethis", "secret", "please-change-me",
            "dev-secret", "development", "insecure",
        }
        if v.lower() in weak:
            raise ValueError(
                "APP_SECRET_KEY is using a placeholder value — generate a strong "
                "random one (e.g. `python -c \"import secrets; print(secrets.token_urlsafe(48))\"`)"
            )
        return v

    def ensure_dirs(self) -> None:
        for p in (self.storage_dir, self.upload_dir, self.tender_pdf_dir, self.chroma_persist_dir, self.log_dir):
            p.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings accessor — call from anywhere."""
    s = Settings()  # type: ignore[call-arg]
    s.ensure_dirs()
    return s
