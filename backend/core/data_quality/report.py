"""Data-quality report — deterministic ευρήματα + LLM αφήγηση.

Περιλαμβάνει:
1. **Ύποπτα ποσά** (value_suspect — deterministic flags).
2. **Coverage & κενά** ανά πηγή: ΑΦΜ σε αναθέσεις, financials κάλυψη,
   εταιρείες από Διαύγεια, πληρότητα γράφου.
3. **Freshness**: τελευταία επιτυχία ανά crawler (από το ledger).

Ο LLM γράφει 2-4 γραμμές πάνω στα έτοιμα facts (ποτέ νέοι αριθμοί).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from loguru import logger

from backend.core.market_graph.quality import assess_amount
from backend.db.mongo import get_db

COLLECTION = "data_quality_reports"

# bump όταν αλλάζει το findings schema (cache invalidation!)
REPORT_VERSION = 2

_SYSTEM_PROMPT = (
    "Είσαι ο data-quality συντάκτης του TenderSense. Εξηγείς σε προμηθευτή "
    "δημοσίου, απλά και ήρεμα, προβλήματα ΠΟΙΟΤΗΤΑΣ και ΚΑΛΥΨΗΣ στα δεδομένα "
    "πηγών. Κανόνες: ΜΟΝΟ τα δεδομένα που σου δίνονται — ποτέ μην εφεύρεις "
    "αριθμούς, ονόματα ή αιτίες. Γράφε 3-5 σύντομες γραμμές: τι βρέθηκε, "
    "ότι έτσι το εξέδωσε η πηγή, και τι κάνουμε εμείς (σηματοδότηση, "
    "εναλλακτικό ποσό, δευτερεύουσα πηγή με ετικέτα). Χωρίς λίστες."
)


def _day_key(now: datetime) -> str:
    return now.strftime("%Y-%m-%d")


def _fmt_eur(v: Any) -> str:
    if not isinstance(v, (int, float)):
        return "—"
    return f"{v:,.0f} €".replace(",", ".")


def _fmt_int(v: Any) -> str:
    if not isinstance(v, (int, float)):
        return "—"
    return f"{v:,.0f}".replace(",", ".")


async def _coverage(db: Any) -> dict[str, Any]:
    """Deterministic counters — μία φορά ανά report."""
    async def _c(coll: str, q: dict | None = None) -> int:
        try:
            return await db[coll].count_documents(q or {})
        except Exception:  # noqa: BLE001
            return 0

    tenders = await _c("tenders")
    contracts = await _c("kimdis_contracts")
    payments = await _c("kimdis_payments")
    awards = await _c("awards")
    awards_afm = await _c("awards", {"contractor_afm": {"$nin": [None, ""]}})
    companies = await _c("market_companies")
    award_companies = await _c("market_companies",
                               {"source": "diavgeia_awards"})
    financials = await _c("invest_financials")
    listed = await _c("market_quotes")
    participants = await _c("tender_participants")
    edges = await _c("market_graph_edges")
    pending = await _c("crawler_pending_tenders")
    return {
        "tenders": tenders,
        "contracts": contracts,
        "payments": payments,
        "awards": awards,
        "awards_with_afm": awards_afm,
        "market_companies": companies,
        "awards_companies": award_companies,
        "financials": financials,
        "listed": listed,
        "participants": participants,
        "graph_edges": edges,
        "pending_backlog": pending,
    }


def _gap(code: str, label: str, value: int, of: int, *,
         note: str, action: str) -> dict[str, Any]:
    pct = round(100.0 * value / of, 1) if of else None
    return {"code": code, "label": label, "value": int(value),
            "of": int(of), "pct": pct, "note": note, "action": action}


_FRESHNESS_SOURCES = (
    "kimdis", "diavgeia", "eshdis", "isupplies", "ted_notices",
    "funding_calls", "deliberations", "enrich_details",
    "financials_backfill", "participation_extract", "scout",
    "bi_compute", "entity_resolution", "market_graph_enrich",
    "fundsense_ingest", "investsense_ingest",
    "watchtower_refresh", "match_outcomes",
)


def _utc(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


async def _freshness(db: Any) -> dict[str, Any]:
    """Last attempt + last success per source, from the crawler ledger.

    ``age_hours`` is calculated from the last **successful data run**, while
    ``last_status`` exposes a currently failing attempt. A recent success must
    not hide the fact that the latest run failed (KIMDIS read timeout).
    """
    out: dict[str, Any] = {
        source: {
            "last_success": None,
            "last_run_at": None,
            "last_status": None,
            "last_error": None,
            "age_hours": None,
            "state": "unknown",
        }
        for source in _FRESHNESS_SOURCES
    }
    try:
        latest: dict[str, dict[str, Any]] = {}
        async for r in db["crawler_runs"].aggregate([
            {"$match": {"source": {"$in": list(_FRESHNESS_SOURCES)}}},
            {"$sort": {"started_at": -1}},
            {"$group": {"_id": "$source", "doc": {"$first": "$$ROOT"}}},
        ]):
            latest[r["_id"]] = r["doc"]

        successes: dict[str, dict[str, Any]] = {}
        async for r in db["crawler_runs"].aggregate([
            {"$match": {"source": {"$in": list(_FRESHNESS_SOURCES)},
                        "status": "succeeded"}},
            {"$sort": {"started_at": -1}},
            {"$group": {"_id": "$source", "doc": {"$first": "$$ROOT"}}},
        ]):
            successes[r["_id"]] = r["doc"]

        now = datetime.now(UTC)
        for source in _FRESHNESS_SOURCES:
            last = latest.get(source)
            success = successes.get(source)
            if last is None and success is None:
                continue
            success_at = _utc((success or {}).get("started_at"))
            age_h = (round((now - success_at).total_seconds() / 3600, 1)
                     if success_at else None)
            last_at = _utc((last or {}).get("started_at"))
            last_status = (last or {}).get("status")
            if last_status == "failed":
                state = "failed"
            elif age_h is None:
                state = "unknown"
            elif age_h <= 24:
                state = "ok"
            elif age_h <= 72:
                state = "degraded"
            else:
                state = "stale"
            out[source] = {
                "last_success": success_at.isoformat() if success_at else None,
                "last_run_at": last_at.isoformat() if last_at else None,
                "last_status": last_status,
                "last_error": ((last or {}).get("error") or "")[:240] or None,
                "age_hours": age_h,
                "state": state,
            }
    except Exception as exc:  # noqa: BLE001
        logger.warning("data-quality freshness skipped: {}", exc)
    return out


async def build_findings(db: Any) -> dict[str, Any]:
    """Deterministic ευρήματα — μόνο από τα flags/καταμέτρησή μας."""
    flagged = await db.kimdis_contracts.find(
        {"value_suspect": True},
        {
            "adam": 1, "title": 1, "organization_name": 1, "contractors": 1,
            "total_cost_without_vat": 1, "contract_budget": 1,
            "value_note": 1,
        },
    ).sort("total_cost_without_vat", -1).to_list(50)

    contracts: list[dict[str, Any]] = []
    for d in flagged:
        a = assess_amount(d.get("total_cost_without_vat"),
                          d.get("contract_budget"))
        contractors = ", ".join(
            (c.get("name") if isinstance(c, dict) else str(c)) or ""
            for c in (d.get("contractors") or [])[:3]).strip(", ")
        contracts.append({
            "adam": d.get("adam"),
            "title": str(d.get("title") or "")[:140],
            "organization": str(d.get("organization_name") or "")[:120],
            "contractors": contractors[:160],
            "value_eur": d.get("total_cost_without_vat"),
            "value_text": _fmt_eur(d.get("total_cost_without_vat")),
            "display_text": (_fmt_eur(a["display_eur"])
                             if a["display_eur"] is not None else None),
            "kind": a["kind"],
            "note": a["note"],
        })

    n_companies = await db.market_companies.count_documents(
        {"n_suspect": {"$gt": 0}})
    n_edges = await db.market_graph_edges.count_documents(
        {"n_suspect": {"$gt": 0}})
    try:
        total_contracts = await db.kimdis_contracts.estimated_document_count()
    except Exception:  # noqa: BLE001
        total_contracts = await db.kimdis_contracts.count_documents({})

    cov = await _coverage(db)
    gaps: list[dict[str, Any]] = []
    missing_afm = cov["awards"] - cov["awards_with_afm"]
    if missing_afm > 0:
        gaps.append(_gap(
            "awards_missing_afm",
            "Αναθέσεις Διαύγειας χωρίς ΑΦΜ αναδόχου", missing_afm,
            cov["awards"],
            note=("Η πηγή δεν δημοσιεύει ΑΦΜ σε όλες τις πράξεις — "
                  "αξιοποιούμε όσες το έχουν (secondary source)."),
            action="Σύνδεση μέσω ονόματος όπου είναι εφικτό (base-name)."))
    missing_fin = max(0, cov["market_companies"] - cov["financials"])
    if missing_fin > 0:
        gaps.append(_gap(
            "companies_missing_financials",
            "Εταιρείες γράφου χωρίς οικονομικά (ΓΕΜΗ)", missing_fin,
            cov["market_companies"],
            note=("Το backfill τρέχει σταδιακά ανά αξία συμβάσεων· "
                  "δεν εφευρίσκουμε οικονομικά."),
            action="Αυτόματο backfill 30' → αυξάνεται η κάλυψη."))
    if cov["pending_backlog"] > 0:
        gaps.append(_gap(
            "pending_backlog",
            "Ουρά indexing/matching", cov["pending_backlog"],
            max(1, cov["tenders"]),
            note="Η ουρά εκκαθαρίζεται με ρυθμό ~150/κύκλο (2').",
            action="Καθαρίζει αυτόματα — δεν επηρεάζει την αναζήτηση."))

    return {
        "amounts": {
            "contracts": contracts,
            "n_contracts": len(contracts),
            "graph_companies": n_companies,
            "graph_edges": n_edges,
        },
        "coverage": cov,
        "gaps": gaps,
        "freshness": await _freshness(db),
        "totals": {"contracts_scanned": int(total_contracts)},
    }


def summary_line(findings: dict[str, Any]) -> str:
    """Ντετερμινιστική σύνοψη — χωρίς LLM."""
    am = findings.get("amounts") or {}
    n = int(am.get("n_contracts") or 0)
    total = int((findings.get("totals") or {}).get("contracts_scanned") or 0)
    cov = findings.get("coverage") or {}
    parts: list[str] = []
    if n:
        parts.append(
            f"⚠️ {n} συμβάσεις με λανθασμένο ποσό στην πηγή (ΚΗΜΔΗΣ) — "
            f"από {_fmt_int(total)}. Εμφανίζεται εναλλακτικό ποσό με ⚠️.")
    else:
        parts.append(
            f"✅ Μηδέν ύποπτα ποσά — ελέγχθηκαν {_fmt_int(total)} συμβάσεις.")
    parts.append(
        f"Γράφος: {_fmt_int(cov.get('market_companies'))} εταιρείες "
        f"({_fmt_int(cov.get('awards_companies'))} από Διαύγεια) · "
        f"{_fmt_int(cov.get('graph_edges'))} σχέσεις · οικονομικά: "
        f"{_fmt_int(cov.get('financials'))}.")
    return " ".join(parts)


def _facts_block(findings: dict[str, Any]) -> str:
    am = findings.get("amounts") or {}
    cov = findings.get("coverage") or {}
    lines = ["=== ΕΥΡΗΜΑΤΑ (ΔΕΔΟΜΕΝΑ — ΜΗΝ εφεύρεις άλλα) ==="]
    lines.append(f"Σύνολο συμβάσεων στη βάση: "
                 f"{_fmt_int((findings.get('totals') or {}).get('contracts_scanned'))}")
    lines.append(f"Συμβάσεις με λανθασμένο ποσό πηγής: {am.get('n_contracts', 0)}")
    lines.append(f"Εταιρείες στο γράφο με ύποπτες συμβάσεις: "
                 f"{am.get('graph_companies', 0)} · σχέσεις (ακμές): "
                 f"{am.get('graph_edges', 0)}")
    lines.append(f"Γράφος: {cov.get('market_companies', 0)} εταιρείες · "
                 f"{cov.get('awards_companies', 0)} προερχόμενες από "
                 f"Διαύγεια · {cov.get('graph_edges', 0)} σχέσεις")
    lines.append(f"Αναθέσεις Διαύγειας: {cov.get('awards', 0)} σύνολο, "
                 f"{cov.get('awards_with_afm', 0)} με ΑΦΜ")
    lines.append(f"Οικονομικά ΓΕΜΗ: {cov.get('financials', 0)} εταιρείες · "
                 f"εισηγμένες με τιμές: {cov.get('listed', 0)}")
    lines.append(f"Ουρά indexing/matching: {cov.get('pending_backlog', 0)}")
    for g in (findings.get("gaps") or []):
        lines.append(f"ΚΕΝΟ: {g.get('label')} — {g.get('value')} από "
                     f"{g.get('of')} ({g.get('pct')}%)")
    for i, c in enumerate((am.get("contracts") or [])[:10], 1):
        alt = (f"αντί {c.get('display_text')}"
               if c.get("display_text") else "χωρίς αξιόπιστη εναλλακτική")
        lines.append(f"{i}. {c.get('adam')} — {c.get('value_text')} {alt} "
                     f"({c.get('organization')}) — {c.get('kind')}")
    return "\n".join(lines)


async def narrate(findings: dict[str, Any]) -> tuple[str | None, float]:
    """LLM αφήγηση πάνω στα έτοιμα facts (3-5 γραμμές). Fail-safe."""
    try:
        from backend.config import get_settings
        from backend.core.ai.llm_client import (
            NO_THINKING,
            estimate_cost_eur,
            get_llm_client,
        )

        s = get_settings()
        client = get_llm_client()
        resp = await client.chat.completions.create(
            model=s.llm_model_chat,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": (
                    f"{_facts_block(findings)}\n\n"
                    "Γράψε την εξήγηση για τον χρήστη βάσει ΜΟΝΟ των "
                    "παραπάνω ευρημάτων.")},
            ],
            temperature=0.3,
            max_tokens=700,
            extra_body=NO_THINKING,
        )
        usage = resp.usage
        cost = estimate_cost_eur(
            s.llm_model_chat,
            getattr(usage, "prompt_tokens", 0) or 0,
            getattr(usage, "completion_tokens", 0) or 0)
        text = (resp.choices[0].message.content or "").strip()
        return (text or None), cost
    except Exception as exc:  # noqa: BLE001
        logger.warning("data-quality narration failed: {}", exc)
        return None, 0.0


async def get_report() -> dict[str, Any]:
    """Report + daily cache — LLM μόνο όταν υπάρχουν findings/gaps."""
    db = get_db()
    now = datetime.now(UTC)
    day = _day_key(now)

    findings = await build_findings(db)
    n = int((findings.get("amounts") or {}).get("n_contracts") or 0)
    has_gaps = bool(findings.get("gaps"))
    if not n and not has_gaps:
        return {"available": False, "day": day,
                "summary_line": summary_line(findings),
                "findings": findings, "narration": None, "cached": False,
                "generated_at": now.isoformat(), "as_of": now.isoformat()}

    cached = await db[COLLECTION].find_one({"day": day})
    if cached and int(cached.get("schema_version") or 0) != REPORT_VERSION:
        cached = None  # παλιό schema → rebuild (μην επιστρέφεις παλιά findings!)
    if cached:
        # Cache only the expensive LLM narration. Freshness/coverage/amounts
        # must always come from the current deterministic run, otherwise the
        # public Data Quality page can show day-old (or restart-old) ages.
        return {
            "available": True, "day": day,
            "summary_line": summary_line(findings),
            "findings": findings,
            "narration": cached.get("narration"),
            "cached": True,
            "generated_at": now.isoformat(), "as_of": now.isoformat(),
        }

    narration, cost = await narrate(findings)
    summary = summary_line(findings)
    if narration:
        try:
            await db[COLLECTION].update_one(
                {"day": day},
                {"$set": {
                    "day": day, "schema_version": REPORT_VERSION,
                    "summary_line": summary,
                    "findings": findings, "narration": narration,
                    "cost_eur": round(cost, 4), "created_at": now,
                }},
                upsert=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("data-quality cache write failed: {}", exc)

    return {"available": True, "day": day, "summary_line": summary,
            "findings": findings, "narration": narration, "cached": False,
            "generated_at": now.isoformat(), "as_of": now.isoformat()}


__all__ = ["build_findings", "get_report", "narrate", "summary_line"]
