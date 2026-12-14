"""Competitor Intelligence agent (Agent 4).

Authority-scoped ανταγωνιστική νοημοσύνη για συγκεκριμένο διαγωνισμό:

1. Παίρνει το ``Tender``, εντοπίζει τον φορέα (authority_id → organization_id).
2. Τραβάει τις τελευταίες ``MAX_AWARDS_TO_ANALYZE`` αναθέσεις του φορέα από
   τη συλλογή ``awards`` (Διαύγεια). Αν δεν υπάρχουν αρκετές locally, κάνει
   ζωντανή κλήση σε Διαύγεια API.
3. Aggregates ανά ``contractor_name``: count, total_eur, avg_eur, last_date,
   κατηγορίες (από subject keywords).
4. Κρατά τους Top-N (default 10) και τους στέλνει στο DeepSeek V4-Pro με
   prompt που ζητάει στρατηγική: ποιοι είναι frequent winners, τι μερίδιο
   έχουν, σε τι κατηγορίες κυριαρχούν, και πώς να τους ξεπεράσει ο user.
5. Επιστρέφει ``CompetitorIntelligencePayload``.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import defaultdict
from datetime import datetime
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import THINKING_ENABLED, estimate_cost_eur, get_llm_client
from backend.core.diavgeia.client import search_awards
from backend.db.mongo import get_db
from backend.db.repositories import agent_report_repo, award_repo
from backend.models.agent_report import (
    AgentReport,
    CompetitorIntelligencePayload,
    TokenUsage,
)
from backend.models.tender import Tender

# ── Tunables ───────────────────────────────────────────────────────────────
MAX_AWARDS_TO_ANALYZE = 200       # ιστορικό φορέα προς aggregation
MIN_LOCAL_THRESHOLD = 30          # κάτω από αυτό, fetch ζωντανά από Διαύγεια
LIVE_FETCH_SIZE = 100             # πόσα να ζητήσει live ανά query
TOP_COMPETITORS_LIMIT = 10
MAX_AWARDS_TO_LLM = 80            # cap στα prompts
FREQUENT_WINNER_MIN_AWARDS = 3
FREQUENT_WINNER_MIN_VOLUME_PCT = 20.0


_SYSTEM_PROMPT = """Είσαι senior σύμβουλος competitive intelligence για
ελληνικές δημόσιες προμήθειες. Σου δίνονται:

1) Τα στοιχεία ενός τρέχοντος διαγωνισμού (φορέας, αντικείμενο, προϋπολογισμός).
2) Aggregated στατιστικά για τους ανταγωνιστές που έχουν κερδίσει αναθέσεις
   από τον ίδιο φορέα τα τελευταία χρόνια (counts, σύνολα, μέσοι όροι,
   κατηγορίες, ημερομηνίες).
3) Δείγμα από τα πραγματικά awards (subject + contractor + amount).

ΈΡΓΟ ΣΟΥ: παράγεις JSON με στρατηγική ανταγωνιστικής νοημοσύνης:
- Top competitors: profile για κάθε έναν (ισχυρά πεδία, threat level)
- Market concentration: monopoly/oligopoly/competitive/fragmented
- Win strategy: πώς μπορεί ο πελάτης να ξεπεράσει τους frequent winners
- Recommendations: 3-5 actionable προτάσεις

ΑΥΣΤΗΡΟΙ ΚΑΝΟΝΕΣ:
1. ΜΟΝΟ JSON, χωρίς εξηγήσεις πριν/μετά.
2. Ελληνικά για όλα τα ελεύθερα κείμενα.
3. ΜΗΝ εφεύρεις ονόματα ή στατιστικά — χρησιμοποίησε μόνο όσα σου δίνονται.
4. Threat level:
   - high: ≥5 awards ή ≥30% του συνολικού volume
   - medium: 2-4 awards ή 10-30% του volume
   - low: 1 award ή <10% του volume
5. Market concentration:
   - monopoly: ένας ανάδοχος >60%
   - oligopoly: top-3 >70%
   - competitive: top-3 30-70%
   - fragmented: top-3 <30%
6. Win strategy: συγκεκριμένο, πρακτικό (όχι γενικότητες).

ΣΧΗΜΑ ΕΞΟΔΟΥ (JSON object):
{
  "summary_gr": "string",
  "market_concentration": "monopoly|oligopoly|competitive|fragmented",
  "concentration_note": "string",
  "top_competitors": [{
    "name": "string",
    "awards_count": int,
    "total_value_eur": number|null,
    "avg_value_eur": number|null,
    "last_award_date": "ISO datetime|null",
    "win_categories": ["string"],
    "is_frequent_winner": bool,
    "threat_level": "high|medium|low",
    "notes": "string"
  }],
  "win_strategy": "string",
  "recommendations": ["string", "string", "string"]
}
"""


# ── Helpers ────────────────────────────────────────────────────────────────
async def _resolve_organization_id(tender: Tender) -> str | None:
    """Επιστρέφει το Διαύγεια organization_id του φορέα του tender."""
    if tender.authority_id is None:
        return None
    db = get_db()
    auth = await db.contracting_authorities.find_one({"_id": tender.authority_id})
    if not auth:
        return None
    diavgeia = auth.get("diavgeia") or {}
    return diavgeia.get("organization_id") or auth.get("organization_id") or None


async def _fetch_live_awards(
    tender: Tender, organization_id: str | None, *, size: int
) -> list[dict[str, Any]]:
    """Ζωντανή κλήση σε Διαύγεια όταν το local cache είναι φτωχό."""
    # Πρώτη προσπάθεια: όλες οι αναθέσεις του φορέα με κενό query
    try:
        if organization_id:
            r = await search_awards(
                query="*",
                organization_id=organization_id,
                size=size,
                page=0,
                award_only=True,
            )
        else:
            # fallback με authority_name ως free text
            r = await search_awards(
                query=tender.authority_name,
                size=size,
                page=0,
                award_only=True,
            )
        decisions = r.get("decisions") or []
        if decisions:
            await award_repo.upsert_decisions(decisions)
        return decisions
    except Exception as e:
        logger.warning("Live diavgeia fetch failed for {}: {}", tender.authority_name, e)
        return []


def _safe_amount(val: Any) -> float | None:
    try:
        if val is None:
            return None
        f = float(val)
        if f <= 0 or f > 1e10:
            return None
        return f
    except (TypeError, ValueError):
        return None


def _categorize(subject: str) -> list[str]:
    """Naive keyword-based categorization για να βοηθήσει το LLM clustering."""
    s = (subject or "").lower()
    cats: list[str] = []
    keywords = {
        "Ιατρικά αναλώσιμα": ["αναλώσιμ", "γάντια", "σύριγγ", "καθετήρ", "γάζα"],
        "Φάρμακα": ["φάρμακ", "φαρμακευτικ", "ορό", "αντιβιοτικ"],
        "Ιατρικός εξοπλισμός": ["εξοπλισμό", "συσκευή", "μηχάνημα", "αναπνευστή", "monitor"],
        "Καθαριότητα": ["καθαρ", "απολυμαντ", "απορρυπαντ"],
        "Τρόφιμα": ["τρόφιμ", "διατροφ", "γεύμα", "σίτιση"],
        "Υπηρεσίες": ["υπηρεσί", "συντήρηση", "service"],
        "Μελέτες/Έργα": ["μελέτη", "κατασκευ", "έργο", "ανακαίν"],
    }
    for cat, kws in keywords.items():
        if any(kw in s for kw in kws):
            cats.append(cat)
    return cats


def _aggregate_competitors(awards: list[dict[str, Any]]) -> tuple[
    list[dict[str, Any]],  # top profiles (raw aggregates)
    dict[str, Any],        # global stats
]:
    """Aggregates per contractor."""
    by_contractor: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "name": "",
            "awards_count": 0,
            "total_value_eur": 0.0,
            "amounts": [],
            "dates": [],
            "categories": defaultdict(int),
            "subjects": [],
        }
    )
    total_volume = 0.0
    valid_dates: list[datetime] = []

    for a in awards:
        contractor = (a.get("contractor_name") or "").strip()
        if not contractor or contractor.lower() in {"-", "n/a", "δεν αναφέρεται"}:
            continue
        amt = _safe_amount(a.get("amount_eur"))
        bucket = by_contractor[contractor]
        bucket["name"] = contractor
        bucket["awards_count"] += 1
        if amt is not None:
            bucket["total_value_eur"] += amt
            bucket["amounts"].append(amt)
            total_volume += amt
        date = a.get("issue_date")
        if isinstance(date, datetime):
            bucket["dates"].append(date)
            valid_dates.append(date)
        elif isinstance(date, str):
            try:
                d = datetime.fromisoformat(date.replace("Z", "+00:00"))
                bucket["dates"].append(d)
                valid_dates.append(d)
            except ValueError:
                pass
        for cat in _categorize(a.get("subject") or ""):
            bucket["categories"][cat] += 1
        if len(bucket["subjects"]) < 5:
            bucket["subjects"].append((a.get("subject") or "")[:160])

    # Sort by awards_count desc, then total_value desc
    profiles = list(by_contractor.values())
    profiles.sort(
        key=lambda p: (p["awards_count"], p["total_value_eur"]),
        reverse=True,
    )

    # Mark frequent winners + threat level (raw heuristic — LLM may refine)
    for p in profiles:
        p["volume_pct"] = (
            (p["total_value_eur"] / total_volume * 100.0) if total_volume > 0 else 0.0
        )
        p["is_frequent_winner"] = (
            p["awards_count"] >= FREQUENT_WINNER_MIN_AWARDS
            or p["volume_pct"] >= FREQUENT_WINNER_MIN_VOLUME_PCT
        )
        if p["awards_count"] >= 5 or p["volume_pct"] >= 30:
            p["threat_level"] = "high"
        elif p["awards_count"] >= 2 or p["volume_pct"] >= 10:
            p["threat_level"] = "medium"
        else:
            p["threat_level"] = "low"
        p["avg_value_eur"] = (
            sum(p["amounts"]) / len(p["amounts"]) if p["amounts"] else None
        )
        p["last_award_date"] = max(p["dates"]) if p["dates"] else None
        p["top_categories"] = sorted(
            p["categories"].items(), key=lambda kv: kv[1], reverse=True
        )[:3]

    stats = {
        "awards_analyzed": len(awards),
        "total_volume_eur": total_volume if total_volume > 0 else None,
        "distinct_contractors": len(profiles),
        "period_start": min(valid_dates) if valid_dates else None,
        "period_end": max(valid_dates) if valid_dates else None,
    }
    return profiles[:TOP_COMPETITORS_LIMIT], stats


def _profile_to_compact(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": p["name"],
        "awards_count": p["awards_count"],
        "total_value_eur": round(p["total_value_eur"], 2) if p["total_value_eur"] else None,
        "avg_value_eur": round(p["avg_value_eur"], 2) if p.get("avg_value_eur") else None,
        "last_award_date": p["last_award_date"].isoformat() if p.get("last_award_date") else None,
        "volume_pct": round(p["volume_pct"], 1),
        "is_frequent_winner": p["is_frequent_winner"],
        "threat_level": p["threat_level"],
        "top_categories": [c for c, _ in p["top_categories"]],
        "sample_subjects": p["subjects"][:3],
    }


# ── ΚΗΜΔΗΣ profiles cross-feed (BI → competitor agent) ──────────────────────
_KIMDIS_MAX_PROFILES = 8


async def _load_kimdis_profiles(names: list[str]) -> list[dict[str, Any]]:
    """Στοιχεία συμβάσεων ΚΗΜΔΗΣ για τους top αναδόχους (όνομα → profile)."""
    import re

    from backend.core.bi import COMPETITORS
    from backend.db.mongo import get_db

    db = get_db()
    out: list[dict[str, Any]] = []
    for name in names[:_KIMDIS_MAX_PROFILES]:
        term = re.escape(name[:40])
        doc = await db[COMPETITORS].find_one({"name": {"$regex": term, "$options": "i"}})
        if not doc:
            continue
        out.append({
            "company": doc.get("name"),
            "vat_number": doc.get("vat_number"),
            "contracts": doc.get("contract_count"),
            "total_cost_eur": doc.get("total_cost_eur"),
            "organizations": (doc.get("organizations") or [])[:10],
            "top_cpvs": (doc.get("top_cpvs") or [])[:8],
            "last_signed": doc.get("last_signed").isoformat() if doc.get("last_signed") else None,
        })
    return out


def _build_user_prompt(
    tender: Tender,
    organization_id: str | None,
    profiles: list[dict[str, Any]],
    stats: dict[str, Any],
    sample_awards: list[dict[str, Any]],
    kimdis_profiles: list[dict[str, Any]] | None = None,
) -> str:
    parts: list[str] = []
    parts.append("=== ΤΡΕΧΩΝ ΔΙΑΓΩΝΙΣΜΟΣ ===")
    parts.append(f"Φορέας: {tender.authority_name}")
    if organization_id:
        parts.append(f"Διαύγεια organization_id: {organization_id}")
    parts.append(f"Τίτλος: {tender.title}")
    if tender.estimated_value_eur:
        parts.append(f"Προϋπολογισμός: {tender.estimated_value_eur:,.2f} €")
    if tender.cpv_codes:
        parts.append(f"CPV: {', '.join(tender.cpv_codes)}")

    parts.append("")
    parts.append("=== AGGREGATE ΣΤΑΤΙΣΤΙΚΑ ΦΟΡΕΑ ===")
    parts.append(f"Awards αναλύθηκαν: {stats['awards_analyzed']}")
    if stats["total_volume_eur"]:
        parts.append(f"Συνολικό volume: {stats['total_volume_eur']:,.2f} €")
    parts.append(f"Διακριτοί ανάδοχοι: {stats['distinct_contractors']}")
    if stats["period_start"] and stats["period_end"]:
        parts.append(
            f"Περίοδος: {stats['period_start'].date()} έως {stats['period_end'].date()}"
        )

    parts.append("")
    parts.append("=== TOP ΑΝΤΑΓΩΝΙΣΤΕΣ (aggregated) ===")
    compact_profiles = [_profile_to_compact(p) for p in profiles]
    parts.append(json.dumps(compact_profiles, ensure_ascii=False, indent=1, default=str))

    if sample_awards:
        parts.append("")
        parts.append("=== ΔΕΙΓΜΑ ΑΠΟ ΠΡΑΓΜΑΤΙΚΑ AWARDS ===")
        sample = [
            {
                "subject": (a.get("subject") or "")[:200],
                "contractor": a.get("contractor_name"),
                "amount_eur": _safe_amount(a.get("amount_eur")),
                "date": str(a.get("issue_date"))[:10] if a.get("issue_date") else None,
            }
            for a in sample_awards[:MAX_AWARDS_TO_LLM]
        ]
        parts.append(json.dumps(sample, ensure_ascii=False, indent=1, default=str))

    if kimdis_profiles:
        parts.append("")
        parts.append("=== ΣΤΟΙΧΕΙΑ ΑΝΤΑΓΩΝΙΣΤΩΝ ΑΠΟ ΚΗΜΔΗΣ (συμβάσεις) ===")
        parts.append(
            "Πραγματικά στοιχεία συμβάσεων ΚΗΜΔΗΣ για τους παραπάνω ανταγωνιστές: "
            "πόσες συμβάσεις, συνολική αξία, φορείς εγκατάστασης, κατηγορίες CPV. "
            "Χρησιμοποίησέ τα στο προφίλ κάθε ανταγωνιστή και στη στρατηγική."
        )
        parts.append(json.dumps(kimdis_profiles, ensure_ascii=False, indent=1, default=str))

    parts.append("")
    parts.append(
        "Παρήγαγε JSON ανάλυση ανταγωνισμού σύμφωνα με το schema του system prompt. "
        "Επίστρεψε ΜΟΝΟ JSON object."
    )
    return "\n".join(parts)


def _fingerprint(tender: Tender, awards: list[dict[str, Any]]) -> str:
    h = hashlib.sha256()
    h.update((tender.authority_name or "").encode())
    h.update(b":")
    h.update(str(len(awards)).encode())
    for a in awards[:50]:
        h.update((a.get("ada") or "").encode())
        h.update(b",")
    return h.hexdigest()[:24]


def _complete_without_named_competitors(
    report: AgentReport,
    tender: Tender,
    organization_id: str | None,
    stats: dict[str, Any],
    reason: str,
) -> None:
    analysis = CompetitorIntelligencePayload(
        authority_name=tender.authority_name,
        authority_organization_id=organization_id,
        awards_analyzed=int(stats.get("awards_analyzed") or 0),
        total_volume_eur=stats.get("total_volume_eur"),
        distinct_contractors=int(stats.get("distinct_contractors") or 0),
        period_start=stats.get("period_start"),
        period_end=stats.get("period_end"),
        top_competitors=[],
        summary_gr=reason,
        market_concentration="unknown",
        concentration_note=(
            "Τα διαθέσιμα awards του φορέα δεν περιέχουν αξιόπιστα πεδία "
            "contractor_name, άρα δεν μπορεί να υπολογιστεί συγκέντρωση αγοράς."
        ),
        win_strategy=(
            "Δεν τεκμηριώνεται ανταγωνιστική στρατηγική από ιστορικούς αναδόχους, "
            "επειδή τα πραγματικά awards που αναλύθηκαν δεν δίνουν ονόματα αναδόχων."
        ),
        recommendations=[
            "Χρησιμοποιήστε price intelligence και compliance readiness ως κύρια σήματα για αυτόν τον διαγωνισμό.",
            "Ελέγξτε χειροκίνητα τις συνδεδεμένες αποφάσεις του φορέα αν χρειάζεται ονομαστική εικόνα αναδόχων.",
            "Επανεκτελέστε competitor intelligence μετά από enrichment των awards με contractor_name.",
        ],
    )
    report.payload = analysis.model_dump(mode="json")
    report.mark_completed()


# ── Public entrypoint ──────────────────────────────────────────────────────
async def analyze_competitors(
    tender: Tender,
    *,
    user_id: ObjectId | None = None,
    persist: bool = True,
) -> AgentReport:
    """Run Competitor Intelligence agent end-to-end."""
    settings = get_settings()
    if tender.id is None:
        raise ValueError("Tender must be persisted before competitor analysis.")

    report = AgentReport(
        tender_id=tender.id,
        user_id=user_id,
        kind="competitor_intelligence",
        status="pending",
    )
    report.mark_started()

    try:
        # 1) Resolve org id
        organization_id = await _resolve_organization_id(tender)
        logger.info(
            "Competitor intel [{}] authority={} org_id={}",
            tender.source_id, tender.authority_name, organization_id,
        )

        # 2) Awards: local first, then live if needed
        local_awards: list[dict[str, Any]] = []
        if organization_id:
            local_awards = await award_repo.find_by_organization(
                organization_id, limit=MAX_AWARDS_TO_ANALYZE
            )
        awards = list(local_awards)
        if len(awards) < MIN_LOCAL_THRESHOLD:
            t0 = time.perf_counter()
            live = await _fetch_live_awards(
                tender, organization_id, size=LIVE_FETCH_SIZE
            )
            logger.info(
                "Competitor intel [{}] live fetched {} awards in {:.1f}s",
                tender.source_id, len(live), time.perf_counter() - t0,
            )
            # merge unique by ada
            seen = {a.get("ada") for a in awards if a.get("ada")}
            for a in live:
                if a.get("ada") and a["ada"] not in seen:
                    awards.append(a)
                    seen.add(a["ada"])

        report.inputs_fingerprint = _fingerprint(tender, awards)
        if not awards:
            stats = {
                "awards_analyzed": 0,
                "total_volume_eur": None,
                "distinct_contractors": 0,
                "period_start": None,
                "period_end": None,
            }
            _complete_without_named_competitors(
                report,
                tender,
                organization_id,
                stats,
                f"Δεν βρέθηκαν αναθέσεις για τον φορέα '{tender.authority_name}'.",
            )
            logger.info(
                "Competitor intel [{}] completed without awards for authority={}",
                tender.source_id,
                tender.authority_name,
            )
        else:
            # 3) Aggregate
            top_profiles, stats = _aggregate_competitors(awards)
            if not top_profiles:
                _complete_without_named_competitors(
                    report,
                    tender,
                    organization_id,
                    stats,
                    (
                        f"Αναλύθηκαν {stats['awards_analyzed']} awards για τον φορέα "
                        f"'{tender.authority_name}', αλλά δεν υπήρχε αξιόπιστο όνομα "
                        "αναδόχου στα διαθέσιμα δεδομένα."
                    ),
                )
                logger.info(
                    "Competitor intel [{}] completed without named contractors: awards={}",
                    tender.source_id,
                    stats["awards_analyzed"],
                )
            else:
                # 4) LLM analysis
                client = get_llm_client()
                # δείγμα: τα πιο πρόσφατα awards μέχρι MAX_AWARDS_TO_LLM
                sample = sorted(
                    awards,
                    key=lambda a: a.get("issue_date") or "",
                    reverse=True,
                )[:MAX_AWARDS_TO_LLM]
                # BI cross-feed: ΚΗΜΔΗΣ profiles για τους top αναδόχους
                kimdis_profiles = await _load_kimdis_profiles(
                    [p.get("name") for p in top_profiles[:8] if p.get("name")]
                )
                user_prompt = _build_user_prompt(
                    tender, organization_id, top_profiles, stats, sample, kimdis_profiles
                )

                t1 = time.perf_counter()
                resp = await client.chat.completions.create(
                    model=settings.llm_model_reasoner,
                    messages=[
                        {"role": "system", "content": _SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0.1,
                    max_tokens=int(settings.llm_max_tokens),
                    response_format={"type": "json_object"},
                    extra_body=THINKING_ENABLED,
                )
                llm_t = time.perf_counter() - t1
                raw = resp.choices[0].message.content or "{}"

                from backend.core.ai.json_utils import loads_lenient

                try:
                    parsed = loads_lenient(raw)
                except ValueError as e:
                    raise ValueError(f"LLM returned invalid JSON: {e}: {raw[:500]}") from e

                # Συμπλήρωσε τα πεδία που βάζουμε deterministic
                parsed["authority_name"] = tender.authority_name
                parsed["authority_organization_id"] = organization_id
                parsed["awards_analyzed"] = stats["awards_analyzed"]
                parsed["total_volume_eur"] = stats["total_volume_eur"]
                parsed["distinct_contractors"] = stats["distinct_contractors"]
                parsed["period_start"] = stats["period_start"]
                parsed["period_end"] = stats["period_end"]

                analysis = CompetitorIntelligencePayload.model_validate(parsed)
                report.payload = analysis.model_dump(mode="json")

                usage = resp.usage
                in_tok = getattr(usage, "prompt_tokens", 0) if usage else 0
                out_tok = getattr(usage, "completion_tokens", 0) if usage else 0
                report.usage = TokenUsage(
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_eur=estimate_cost_eur(settings.llm_model_reasoner, in_tok, out_tok),
                    model=settings.llm_model_reasoner,
                )
                report.mark_completed()
                logger.info(
                    "Competitor intel [{}] OK: {} awards, top={}, "
                    "tokens={}/{}, cost=€{:.5f}, llm={:.1f}s",
                    tender.source_id, len(awards), len(top_profiles),
                    in_tok, out_tok, report.usage.cost_eur, llm_t,
                )
    except Exception as e:
        report.mark_failed(str(e))
        logger.exception(
            "Competitor intel failed for {}: {}", tender.source_id, e
        )

    if persist:
        await agent_report_repo.ensure_indexes()
        await agent_report_repo.upsert_report(report)

    return report
