"""Index creation for Mongo collections — idempotent, run on startup."""
from __future__ import annotations

from pymongo import ASCENDING, DESCENDING, TEXT

from backend.db.mongo import get_db


async def ensure_indexes() -> None:
    db = get_db()

    await db.users.create_index("email", unique=True)

    await db.contracting_authorities.create_index("official_name", unique=True)
    await db.contracting_authorities.create_index([("type", ASCENDING), ("region", ASCENDING)])
    await db.contracting_authorities.create_index("isupplies.subdomain", sparse=True)
    await db.projects.create_index([("last_seen", DESCENDING)])
    # FundSense F1 (Bridge): γρήγορο φιλτράρισμα έργων με στάδια προ-προκήρυξης
    await db.projects.create_index("stage_history.stage")
    # InvestSense deterministic linking: MIS/ΑΔΑ → project (conf 1.0).
    await db.projects.create_index("mis_codes")
    await db.projects.create_index("ada_refs")
    # Bounded crawl queue (progressive index/match) — dedup + FIFO order.
    await db.crawler_pending_tenders.create_index(
        [("source", ASCENDING), ("source_id", ASCENDING)], unique=True)
    await db.crawler_pending_tenders.create_index([("added_at", ASCENDING)])
    await db.pending_match_tenders.create_index("tender_id", unique=True)
    await db.pending_match_tenders.create_index([("added_at", ASCENDING)])
    await db.pending_match_tenders.create_index([("claim_until", ASCENDING)])
    await db.pending_match_tenders.create_index([("claim_owner", ASCENDING)])
    await db.crawler_pending_tenders.create_index([("claim_until", ASCENDING)])
    await db.crawler_pending_tenders.create_index([("claim_owner", ASCENDING)])
    await db.queue_quarantine.create_index(
        [("queue", ASCENDING), ("created_at", DESCENDING)])
    # CPV report categories (org-scoped, one Word per category).
    await db.report_profiles.create_index(
        [("org_id", ASCENDING), ("slug", ASCENDING)], unique=True)
    await db.report_profiles.create_index(
        [("org_id", ASCENDING), ("active", ASCENDING), ("name", ASCENDING)])
    # Usage metering + AI σύμβουλος
    await db.usage_counters.create_index(
        [("user_id", ASCENDING), ("month", ASCENDING), ("kind", ASCENDING)], unique=True)
    await db.company_insights.create_index("user_id", unique=True)
    await db.entity_resolution_misses.create_index("afm", unique=True)
    await db.entity_resolution_misses.create_index("retry_after")
    await db.auth_rate.create_index("created_at", expireAfterSeconds=86400)
    # Engagement telemetry + participation extraction
    await db.engagement_events.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
    await db.tender_participants.create_index(
        [("tender_source", ASCENDING), ("source_id", ASCENDING), ("name_key", ASCENDING)],
        unique=True)
    # Portfolio snapshots (Company BI)
    await db.opportunity_scores.create_index(
        [("user_id", ASCENDING), ("tender_key", ASCENDING), ("day", ASCENDING)],
        unique=True)
    await db.portfolio_snapshots.create_index(
        [("user_id", ASCENDING), ("day", ASCENDING)], unique=True)
    # FundSense F8a — ιδιόκτητο corpus ευκαιριών + run log (namespace fs_)
    await db.fs_opportunities.create_index(
        [("source", ASCENDING), ("source_id", ASCENDING)], unique=True)
    await db.fs_opportunities.create_index(
        [("call_status", ASCENDING), ("deadline", ASCENDING)])
    await db.fs_opportunities.create_index([("instrument_family", ASCENDING)])
    await db.fs_opportunities.create_index([("last_seen", DESCENDING)])
    await db.fs_ingest_runs.create_index(
        [("source", ASCENDING), ("started_at", DESCENDING)])
    # FundSense F8b — χρηματοδοτημένα έργα ΕΕ (CORDIS)
    await db.fs_funded_projects.create_index(
        [("source", ASCENDING), ("source_id", ASCENDING)], unique=True)
    await db.fs_funded_projects.create_index([("start_date", DESCENDING)])
    await db.fs_funded_projects.create_index([("end_date", ASCENDING)])
    # FundSense F7 — Project Twins
    await db.fs_project_twins.create_index(
        [("user_id", ASCENDING), ("updated_at", DESCENDING)])
    # FundSense F5 — Proposal Compiler (αποθηκευμένα drafts)
    await db.fs_proposals.create_index(
        [("user_id", ASCENDING), ("created_at", DESCENDING)])
    await db.fs_proposals.create_index(
        [("project_id", ASCENDING), ("source_id", ASCENDING)])

    # Phase 0 InvestSense — organizations (tenants). Καμία επίπτωση στα
    # υπάρχοντα: νέα collection, οι άγνωστοι host συνεχίζουν στην πλατφόρμα.
    await db.organizations.create_index("slug", unique=True)
    await db.organizations.create_index("domains")
    await db.organizations.create_index(
        [("status", ASCENDING), ("created_at", DESCENDING)])
    await db.org_members.create_index(
        [("org_id", ASCENDING), ("user_id", ASCENDING)], unique=True)
    # InvestSense Phase 0 — org-scoped collections (isolation by construction:
    # κάθε query φιλτράρει org_id — indexes για τα list/get).
    await db.invest_advisory_clients.create_index(
        [("org_id", ASCENDING), ("status", ASCENDING), ("name", ASCENDING)])
    await db.invest_mandates.create_index(
        [("org_id", ASCENDING), ("client_id", ASCENDING), ("created_at", DESCENDING)])
    await db.invest_mandates.create_index(
        [("org_id", ASCENDING), ("status", ASCENDING)])
    # InvestSense Phase 1 — early signals (sources framework)
    await db.invest_signals.create_index(
        [("source", ASCENDING), ("source_id", ASCENDING)], unique=True)
    await db.invest_signals.create_index(
        [("signal_type", ASCENDING), ("observed_at", DESCENDING)])
    await db.invest_signals.create_index([("project_key", ASCENDING)])
    await db.invest_ingest_runs.create_index(
        [("source", ASCENDING), ("started_at", DESCENDING)])

    # 🛡️ Hardening audit 2026-10-07 — indexes νέων InvestSense collections
    # (χωρίς αυτά: full scans στα queries org_id/created_at/key!)
    await db.invest_memory.create_index(
        [("org_id", ASCENDING), ("created_at", DESCENDING)])
    await db.invest_risk_predictions.create_index("key", unique=True)
    await db.invest_risk_predictions.create_index(
        [("outcome", ASCENDING), ("resolve_by", ASCENDING)])
    await db.invest_deal_rooms.create_index(
        [("org_id", ASCENDING), ("created_at", DESCENDING)])
    await db.invest_deal_rooms.create_index([("company_key", ASCENDING)])
    await db.invest_trade_portfolios.create_index(
        [("org_id", ASCENDING), ("created_at", DESCENDING)])
    await db.invest_covenants.create_index(
        [("org_id", ASCENDING), ("company_key", ASCENDING)])
    await db.invest_external_events.create_index("id", unique=True)
    await db.invest_financials.create_index(
        [("afm", ASCENDING), ("year", DESCENDING)])
    await db.invest_surety_opportunities.create_index(
        [("contractor_afm", ASCENDING)])
    await db.invest_surety_opportunities.create_index([("key", ASCENDING)])
    await db.group_entities.create_index(
        [("org_id", ASCENDING), ("key", ASCENDING)], unique=True)
    await db.group_entities.create_index(
        [("org_id", ASCENDING), ("entity_type", ASCENDING)])
    await db.group_entities.create_index(
        [("org_id", ASCENDING), ("parent_key", ASCENDING)])
    await db.macro_series.create_index("series_id", unique=True)
    await db.macro_series.create_index(
        [("dataset", ASCENDING), ("last_period", DESCENDING)])
    await db.macro_observations.create_index(
        [("series_id", ASCENDING), ("period", ASCENDING)], unique=True)
    await db.macro_observations.create_index(
        [("dataset", ASCENDING), ("period", DESCENDING)])
    await db.invest_exposures.create_index(
        [("org_id", ASCENDING), ("as_of", DESCENDING)])
    await db.invest_exposures.create_index(
        [("org_id", ASCENDING), ("counterparty_vat", ASCENDING)])
    await db.invest_limits.create_index(
        [("org_id", ASCENDING), ("scope_type", ASCENDING),
         ("scope_key", ASCENDING)], unique=True)
    await db.invest_trade_limits.create_index(
        [("org_id", ASCENDING), ("portfolio_id", ASCENDING),
         ("buyer_key", ASCENDING)], unique=True)
    await db.invest_risk_outcomes.create_index(
        [("org_id", ASCENDING), ("observed_at", DESCENDING)])
    await db.invest_risk_outcomes.create_index(
        [("org_id", ASCENDING), ("company_key", ASCENDING),
         ("observed_at", ASCENDING)])
    await db.invest_sentinel_watch.create_index(
        [("org_id", ASCENDING), ("vat", ASCENDING)], unique=True)
    await db.sentinel_company_state.create_index(
        [("org_id", ASCENDING), ("vat", ASCENDING)], unique=True)
    await db.portfolio_alerts.create_index(
        [("org_id", ASCENDING), ("seen", ASCENDING), ("created_at", DESCENDING)])
    await db.portfolio_alerts.create_index(
        [("org_id", ASCENDING), ("vat", ASCENDING), ("dedup_key", ASCENDING)])
    await db.onprem_installs.create_index("install_id", unique=True,
                                          sparse=True)
    await db.invest_advisory_clients.create_index(
        [("org_id", ASCENDING), ("vat", ASCENDING)])
    await db.action_runs.create_index(
        [("org_id", ASCENDING), ("at", DESCENDING)])
    await db.ontology_registry.create_index("type", unique=True)
    await db.decisions.create_index("code", unique=True)
    await db.decisions.create_index(
        [("org_id", ASCENDING), ("created_at", DESCENDING)])
    await db.decisions.create_index(
        [("org_id", ASCENDING), ("outcome.status", ASCENDING)])
    await db.b2g_ontology.create_index("code", unique=True)
    await db.b2g_ontology.create_index("sector")
    await db.invest_cache.create_index("key", unique=True)
    await db.invest_cache.create_index("expires_at", expireAfterSeconds=0)

    await db.catalogs.create_index([("user_id", ASCENDING), ("sku", ASCENDING)], unique=True)
    await db.catalogs.create_index([("user_id", ASCENDING), ("active", ASCENDING)])
    await db.catalogs.create_index([("user_id", ASCENDING), ("deleted_at", ASCENDING)])
    await db.catalogs.create_index([("user_id", ASCENDING), ("knowledge_completeness", DESCENDING)])
    await db.catalogs.create_index([("name", TEXT), ("description", TEXT)], default_language="none")

    await db.product_knowledge_documents.create_index([("user_id", ASCENDING), ("updated_at", DESCENDING)])
    await db.product_knowledge_documents.create_index([("user_id", ASCENDING), ("status", ASCENDING), ("updated_at", DESCENDING)])
    await db.product_knowledge_documents.create_index([("user_id", ASCENDING), ("matched_product_id", ASCENDING)])
    await db.product_knowledge_documents.create_index([("sha256", ASCENDING), ("user_id", ASCENDING)])

    await db.company_entities.create_index([("tenant_id", ASCENDING), ("vat_number", ASCENDING)])
    await db.company_entities.create_index([("tenant_id", ASCENDING), ("legal_name", ASCENDING)])
    await db.company_documents.create_index(
        [("tenant_id", ASCENDING), ("legacy_source", ASCENDING), ("legacy_id", ASCENDING)])
    await db.company_documents.create_index(
        [("tenant_id", ASCENDING), ("entity_id", ASCENDING), ("status", ASCENDING)])
    await db.company_documents.create_index(
        [("tenant_id", ASCENDING), ("verification_status", ASCENDING)])
    await db.company_certifications.create_index(
        [("tenant_id", ASCENDING), ("entity_id", ASCENDING), ("valid_until", ASCENDING)])
    await db.company_certifications.create_index(
        [("tenant_id", ASCENDING), ("source_ref", ASCENDING)])
    await db.company_projects.create_index(
        [("tenant_id", ASCENDING), ("entity_ids", ASCENDING), ("status", ASCENDING)])
    await db.company_projects.create_index(
        [("tenant_id", ASCENDING), ("source_ref", ASCENDING)])
    await db.company_project_evidence.create_index(
        [("tenant_id", ASCENDING), ("project_id", ASCENDING), ("document_id", ASCENDING)])
    await db.company_personnel.create_index(
        [("tenant_id", ASCENDING), ("entity_id", ASCENDING), ("availability", ASCENDING)])
    await db.company_personnel.create_index(
        [("tenant_id", ASCENDING), ("source_ref", ASCENDING)])
    await db.company_partnerships.create_index(
        [("tenant_id", ASCENDING), ("entity_id", ASCENDING), ("status", ASCENDING)])
    await db.company_partnerships.create_index(
        [("tenant_id", ASCENDING), ("source_ref", ASCENDING)])
    await db.company_financial_capabilities.create_index(
        [("tenant_id", ASCENDING), ("entity_id", ASCENDING), ("fiscal_year", ASCENDING)])
    await db.company_financial_capabilities.create_index(
        [("tenant_id", ASCENDING), ("source_ref", ASCENDING)])
    await db.company_technical_capabilities.create_index(
        [("tenant_id", ASCENDING), ("entity_id", ASCENDING), ("status", ASCENDING)])
    await db.company_technical_capabilities.create_index(
        [("tenant_id", ASCENDING), ("source_ref", ASCENDING)])
    await db.tender_requirements.create_index(
        [("tenant_id", ASCENDING), ("bid_id", ASCENDING), ("source_key", ASCENDING)])
    await db.tender_requirements.create_index(
        [("tenant_id", ASCENDING), ("bid_id", ASCENDING), ("category", ASCENDING), ("stage", ASCENDING)])
    await db.tender_requirement_versions.create_index(
        [("tenant_id", ASCENDING), ("requirement_id", ASCENDING), ("version", ASCENDING)])
    await db.tender_requirement_embeddings.create_index(
        [("requirement_id", ASCENDING)], unique=True)
    await db.tender_requirement_embeddings.create_index(
        [("tenant_id", ASCENDING), ("bid_id", ASCENDING)])
    await db.bid_evidence_matches.create_index(
        [("tenant_id", ASCENDING), ("bid_id", ASCENDING), ("requirement_id", ASCENDING)])
    await db.bid_compliance_assessments.create_index(
        [("tenant_id", ASCENDING), ("bid_id", ASCENDING), ("requirement_id", ASCENDING)])
    await db.bid_compliance_assessments.create_index(
        [("tenant_id", ASCENDING), ("bid_id", ASCENDING), ("status", ASCENDING)])
    await db.bid_approval_events.create_index(
        [("bid_id", ASCENDING), ("at", DESCENDING)])
    await db.bid_approval_events.create_index(
        [("user_id", ASCENDING), ("at", DESCENDING)])
    await db.bid_submission_packages.create_index(
        [("bid_id", ASCENDING), ("created_at", DESCENDING)])
    await db.bid_submission_packages.create_index(
        [("tenant_id", ASCENDING), ("created_at", DESCENDING)])

    await db.ingestion_sessions.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
    await db.ingestion_sessions.create_index([("user_id", ASCENDING), ("deleted_at", ASCENDING), ("created_at", DESCENDING)])
    await db.ingestion_sessions.create_index("status")

    # Future Tender Twins: cache του AI relevance gate (user×twin) + γρήγορο
    # φιλτράρισμα ενεργών twins.
    await db.twin_relevance.create_index(
        [("user_id", ASCENDING), ("twin_key", ASCENDING)], unique=True
    )
    await db.future_twins.create_index([("status", ASCENDING), ("updated_at", DESCENDING)])

    # Unified relevance gate cache (radar sections: signals/funding/deliberations/
    # sites/TED) — ανά χρήστη×section×item με fingerprint.
    await db.relevance_cache.create_index(
        [("user_id", ASCENDING), ("namespace", ASCENDING), ("item_key", ASCENDING)],
        unique=True,
    )

    # Durable verdict store (Scout + gates) + Scout state/cooldown.
    await db.relevance_verdicts.create_index(
        [("user_id", ASCENDING), ("corpus", ASCENDING), ("item_key", ASCENDING)],
        unique=True,
    )
    await db.relevance_verdicts.create_index(
        [("user_id", ASCENDING), ("relevant", ASCENDING), ("updated_at", DESCENDING)])
    await db.scout_state.create_index("corpus", unique=True)
    await db.scout_users.create_index("user_id", unique=True)

    # Semantic layer (NER worker): entities ανά έγγραφο/τύπο/όνομα.
    await db.market_entities.create_index([("doc_kind", ASCENDING), ("source_id", ASCENDING)])
    await db.market_entities.create_index([("entity_type", ASCENDING), ("normalized", ASCENDING)])
    await db.market_entities.create_index([("entity_type", ASCENDING), ("extracted_at", DESCENDING)])

    # Semantic layer (relations worker): τεκμηριωμένες σχέσεις (edges).
    await db.market_edges.create_index([("doc_kind", ASCENDING), ("source_id", ASCENDING)])
    await db.market_edges.create_index([("src_normalized", ASCENDING), ("relation", ASCENDING)])
    await db.market_edges.create_index([("dst_normalized", ASCENDING), ("relation", ASCENDING)])
    await db.market_edges.create_index([("relation", ASCENDING), ("extracted_at", DESCENDING)])

    # Cross-worker leases (rematch/agents) — TTL αυτό-καθαρίζεται.
    await db.job_leases.create_index([("namespace", ASCENDING), ("key", ASCENDING)], unique=True)
    await db.job_leases.create_index("expires_at", expireAfterSeconds=0)

    # Semantic progress markers (γρήγορα counts στο dashboard/admin).
    for coll_name in ("tenders", "deliberations", "pre_tender_signals",
                      "funding_calls", "ted_notices"):
        await db[coll_name].create_index("ner_extracted_at", sparse=True)
        await db[coll_name].create_index("relations_extracted_at", sparse=True)

    # Canonicalization (Phase 3): mapping, registry, canonical lookups.
    await db.entity_canonical.create_index(
        [("entity_type", ASCENDING), ("normalized", ASCENDING)], unique=True)
    await db.entity_registry.create_index("key", unique=True)
    await db.market_entities.create_index(
        [("entity_type", ASCENDING), ("canonical", ASCENDING)], sparse=True)
    await db.market_entities.create_index(
        [("canonical", ASCENDING), ("extracted_at", DESCENDING)], sparse=True)
    await db.market_edges.create_index(
        [("src_canonical", ASCENDING), ("relation", ASCENDING)], sparse=True)
    await db.market_edges.create_index(
        [("dst_canonical", ASCENDING), ("relation", ASCENDING)], sparse=True)

    await db.tenders.create_index(
        [("source", ASCENDING), ("source_id", ASCENDING)], unique=True
    )
    await db.tenders.create_index([("authority_id", ASCENDING), ("deadline", ASCENDING)])
    await db.tenders.create_index([("status", ASCENDING), ("published_at", DESCENDING)])
    await db.tenders.create_index([("status", ASCENDING), ("deadline", ASCENDING)])
    await db.tenders.create_index([("status", ASCENDING), ("cpv_codes", ASCENDING)])
    await db.tenders.create_index([("dedup_keys", ASCENDING)])
    await db.tenders.create_index([("duplicate_of", ASCENDING)], sparse=True)
    # Φ0.3 — full-text search σε τίτλο + περιγραφή (ένα text index ανά collection:
    # αντικαθιστούμε το παλιό title-only index αν υπάρχει).
    try:
        await db.tenders.drop_index("title_text")
    except Exception:  # noqa: BLE001
        pass
    await db.tenders.create_index(
        [("title", TEXT), ("description", TEXT)], default_language="none"
    )

    await db.crawler_runs.create_index([("source", ASCENDING), ("started_at", DESCENDING)])
    await db.crawler_runs.create_index([("status", ASCENDING), ("started_at", DESCENDING)])
    await db.crawler_runs.create_index([("trigger", ASCENDING), ("started_at", DESCENDING)])
    await db.job_runs.create_index(
        [("job_id", ASCENDING), ("scheduled_run_time", DESCENDING)])
    await db.job_runs.create_index([("status", ASCENDING), ("started_at", DESCENDING)])
    await db.job_runs.create_index([("started_at", DESCENDING)])

    await db.matches.create_index([("user_id", ASCENDING), ("score", DESCENDING)])
    await db.matches.create_index(
        [("tender_id", ASCENDING), ("product_id", ASCENDING)], unique=True
    )
    await db.matches.create_index([("user_id", ASCENDING), ("user_status", ASCENDING), ("score", DESCENDING)])
    await db.matches.create_index([("user_id", ASCENDING), ("product_deleted_at", ASCENDING), ("score", DESCENDING)])
    await db.matches.create_index([("user_id", ASCENDING), ("product_id", ASCENDING), ("product_deleted_at", ASCENDING)])
    await db.matches.create_index([("user_id", ASCENDING), ("notified_at", ASCENDING)])
    await db.matches.create_index("matched_at")
    # Φ0.1 — advanced filters (denormalized tender snapshots)
    await db.matches.create_index([("user_id", ASCENDING), ("tender_region", ASCENDING), ("score", DESCENDING)])
    await db.matches.create_index([("user_id", ASCENDING), ("tender_source", ASCENDING)])
    await db.matches.create_index([("user_id", ASCENDING), ("tender_cpv_codes", ASCENDING)])
    await db.matches.create_index([("user_id", ASCENDING), ("tender_deadline", ASCENDING)])
    await db.matches.create_index([("user_id", ASCENDING), ("tender_estimated_value_eur", ASCENDING)])

    await db.drafts.create_index([("user_id", ASCENDING), ("updated_at", DESCENDING)])
    await db.drafts.create_index([("match_id", ASCENDING)], unique=True)
    await db.drafts.create_index([("user_id", ASCENDING), ("status", ASCENDING)])
    await db.drafts.create_index([("tender_id", ASCENDING), ("product_id", ASCENDING)])

    await db.cpv_codes.create_index("code", unique=True)
    await db.cpv_codes.create_index("parent_code")

    # Deadline Engine — κλιμακωμένα reminders D-7/D-3/D-1: το unique κλειδί
    # = (user, match, milestone). Το παλιό (user, match) index έπεσε (2/10).
    try:
        await db.deadline_reminders.drop_index("user_id_1_match_id_1")
    except Exception:  # noqa: BLE001 — δεν υπάρχει (φρέσκια βάση)
        pass
    await db.deadline_reminders.create_index(
        [("user_id", ASCENDING), ("match_id", ASCENDING), ("milestone", ASCENDING)],
        unique=True,
    )
    await db.deadline_reminders.create_index("created_at")

    # Watchlist («Ακολουθώ») — items + feed + watermarks
    await db.watchlist_items.create_index(
        [("user_id", ASCENDING), ("kind", ASCENDING), ("key", ASCENDING)],
        unique=True,
    )
    await db.watchlist_items.create_index(
        [("user_id", ASCENDING), ("active", ASCENDING), ("created_at", DESCENDING)]
    )
    await db.watchlist_items.create_index(
        [("active", ASCENDING), ("kind", ASCENDING)]
    )
    await db.watchlist_feed.create_index(
        [("user_id", ASCENDING), ("item_id", ASCENDING), ("ref_key", ASCENDING)],
        unique=True,
    )
    await db.watchlist_feed.create_index(
        [("user_id", ASCENDING), ("created_at", DESCENDING)]
    )
    await db.watchlist_feed.create_index(
        [("user_id", ASCENDING), ("read", ASCENDING), ("created_at", DESCENDING)]
    )

    await db.insights_digests.create_index(
        [("user_id", ASCENDING), ("day", ASCENDING)], unique=True
    )

    # Data-quality report (κάτω από το /today) + sparse flag index συμβάσεων
    await db.data_quality_reports.create_index([("day", ASCENDING)], unique=True)
    await db.kimdis_contracts.create_index(
        [("value_suspect", ASCENDING)], sparse=True
    )

    # Φ1.4 Thumbs: append-only label log για LTR (feedback events)
    await db.match_feedback_events.create_index(
        [("user_id", ASCENDING), ("created_at", DESCENDING)]
    )
    await db.match_feedback_events.create_index([("match_id", ASCENDING)])
    await db.match_feedback_events.create_index(
        [("product_id", ASCENDING), ("created_at", DESCENDING)]
    )

    # Φ2: έξυπνος γράφος — εταιρείες + ντετερμινιστικές ακμές (ΚΗΜΔΗΣ)
    await db.market_companies.create_index([("vat", ASCENDING)], unique=True)
    await db.market_companies.create_index([("total_eur", DESCENDING)])
    await db.market_companies.create_index([("name_key", ASCENDING)])
    await db.market_graph_edges.create_index(
        [("src_key", ASCENDING), ("dst_key", ASCENDING), ("relation", ASCENDING)],
        unique=True,
    )
    await db.market_graph_edges.create_index([("src_key", ASCENDING)])
    await db.market_graph_edges.create_index([("dst_key", ASCENDING)])
    await db.market_graph_edges.create_index([("total_eur", DESCENDING)])

    await db.chat_sessions.create_index(
        [("user_id", ASCENDING), ("session_id", ASCENDING)], unique=True
    )
    await db.chat_sessions.create_index([("user_id", ASCENDING), ("updated_at", DESCENDING)])

    # ΚΗΜΔΗΣ Open Data (BI layer)
    await db.kimdis_contracts.create_index([("adam", ASCENDING)], unique=True)
    await db.kimdis_contracts.create_index([("computed_expiry", ASCENDING)])
    await db.kimdis_contracts.create_index([("organization_key", ASCENDING)])
    await db.kimdis_contracts.create_index([("contractors.vat_number", ASCENDING)])
    await db.kimdis_contracts.create_index([("objects.cpvs", ASCENDING)])
    await db.kimdis_contracts.create_index([("contract_signed_date", DESCENDING)])
    await db.kimdis_payments.create_index([("adam", ASCENDING)], unique=True)
    await db.kimdis_payments.create_index([("contract_adam", ASCENDING)])
    await db.kimdis_payments.create_index([("signed_date", DESCENDING)])
    await db.kimdis_auctions.create_index([("adam", ASCENDING)], unique=True)
    await db.kimdis_auctions.create_index([("contractors.vat_number", ASCENDING)])
    await db.kimdis_sync_state.create_index(
        [("kind", ASCENDING), ("key", ASCENDING)], unique=True
    )

    # BI materialized views
    await db.bi_contract_expiries.create_index([("computed_expiry", ASCENDING)])
    await db.bi_contract_expiries.create_index([("organization_name", ASCENDING)])
    await db.bi_recurring_procurements.create_index([("next_prediction", ASCENDING)])
    await db.bi_recurring_procurements.create_index([("organization_name", ASCENDING)])
    await db.bi_price_benchmarks.create_index([("cpv", ASCENDING), ("organization_name", ASCENDING), ("year", ASCENDING)])
    await db.bi_market_share.create_index([("vat_number", ASCENDING), ("cpv", ASCENDING)])
    await db.bi_competitor_profiles.create_index([("vat_number", ASCENDING)], unique=True)
    await db.bi_competitor_profiles.create_index([("contract_count", DESCENDING)])

    await db.company_profiles.create_index([("afm", ASCENDING)], unique=True)
    await db.company_profiles.create_index([("name_el", ASCENDING)])

    # Materialized graph chain (step 1, additive; source collections untouched).
    await db.chain_edges.create_index("edge_key", unique=True)
    await db.chain_edges.create_index(
        [("identity_key", ASCENDING), ("valid_to", ASCENDING)])
    await db.chain_edges.create_index(
        [("tender_id", ASCENDING), ("valid_to", ASCENDING),
         ("relation", ASCENDING)])
    await db.chain_edges.create_index(
        [("src.id", ASCENDING), ("relation", ASCENDING),
         ("valid_to", ASCENDING)])
    await db.chain_edges.create_index(
        [("dst.id", ASCENDING), ("relation", ASCENDING),
         ("valid_to", ASCENDING)])
    await db.chain_edges.create_index([("observed_at", DESCENDING)])
    await db.chain_edges.create_index([("valid_from", DESCENDING)])
    await db.chain_edges.create_index(
        [("status", ASCENDING), ("valid_to", ASCENDING)])
    await db.graph_review_queue.create_index(
        [("kind", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)])

    # Unified cross-graph edge ledger (additive/rebuildable, source graphs untouched).
    await db.graph_edges.create_index("edge_key", unique=True)
    await db.graph_edges.create_index("canonical_key")
    await db.graph_edges.create_index(
        [("identity_key", ASCENDING), ("valid_to", ASCENDING)])
    await db.graph_edges.create_index(
        [("src", ASCENDING), ("relation", ASCENDING), ("valid_to", ASCENDING)])
    await db.graph_edges.create_index(
        [("dst", ASCENDING), ("relation", ASCENDING), ("valid_to", ASCENDING)])
    await db.graph_edges.create_index(
        [("domain", ASCENDING), ("relation", ASCENDING),
         ("observed_at", DESCENDING)])
    await db.graph_edges.create_index(
        [("tenant_scope", ASCENDING), ("org_id", ASCENDING),
         ("observed_at", DESCENDING)])
    await db.graph_edges.create_index(
        [("source_tier", ASCENDING), ("status", ASCENDING)])
    await db.graph_edges.create_index([("observed_at", DESCENDING)])
    await db.graph_edges.create_index(
        [("relation", ASCENDING), ("properties.cpvs", ASCENDING)])
    await db.graph_prediction_feedback.create_index(
        [("org_id", ASCENDING), ("created_at", DESCENDING)])
    await db.graph_prediction_feedback.create_index(
        [("company", ASCENDING), ("authority", ASCENDING)])
    await db.graph_prediction_ledger.create_index(
        [("org_id", ASCENDING), ("created_at", DESCENDING)])
    await db.graph_prediction_ledger.create_index(
        [("status", ASCENDING), ("created_at", ASCENDING)])
    await db.graph_prediction_ledger.create_index(
        [("company", ASCENDING), ("authority", ASCENDING)])
    await db.graph_model_health_reports.create_index(
        [("generated_at", DESCENDING)])

    # Temporal prediction labels (derived, additive).
    await db.graph_labels.create_index("label_key", unique=True)
    await db.graph_labels.create_index(
        [("target", ASCENDING), ("as_of_year", ASCENDING),
         ("split", ASCENDING), ("label", ASCENDING)])
    await db.graph_labels.create_index(
        [("target", ASCENDING), ("as_of_year", ASCENDING),
         ("src", ASCENDING), ("dst", ASCENDING)])
    await db.graph_label_runs.create_index([("created_at", DESCENDING)])
    await db.graph_edge_quarantine.create_index(
        [("source", ASCENDING), ("reason", ASCENDING)])

    # Intel findings — org-scoped, additive collection.
    await db.intel_findings.create_index(
        [("org_id", ASCENDING), ("dedup_key", ASCENDING)], unique=True)
    await db.intel_findings.create_index(
        [("org_id", ASCENDING), ("status", ASCENDING),
         ("severity_rank", ASCENDING), ("created_at", DESCENDING)])
    await db.intel_findings.create_index(
        [("org_id", ASCENDING), ("type", ASCENDING), ("created_at", DESCENDING)])
    await db.intel_findings.create_index(
        [("org_id", ASCENDING), ("entities.afm", ASCENDING),
         ("created_at", DESCENDING)])
    await db.intel_findings.create_index(
        [("org_id", ASCENDING), ("tender_ids", ASCENDING)])
    await db.intel_findings.create_index([("valid_to", ASCENDING)])

    # Link hypotheses — LLM proposals, deterministic checks, human review.
    await db.link_hypotheses.create_index(
        [("org_id", ASCENDING), ("dedup_key", ASCENDING)], unique=True)
    await db.link_hypotheses.create_index(
        [("org_id", ASCENDING), ("status", ASCENDING),
         ("confidence", DESCENDING), ("created_at", DESCENDING)])
    await db.link_hypotheses.create_index(
        [("org_id", ASCENDING), ("type", ASCENDING), ("created_at", DESCENDING)])
    await db.link_hypotheses.create_index(
        [("org_id", ASCENDING), ("target.vat", ASCENDING)])

    # Διαύγεια pricing intel
    from backend.db.repositories.award_repo import ensure_award_indexes
    await ensure_award_indexes()
