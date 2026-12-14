"""«Το Πρωί μου» — ενιαίο cross-module briefing (TenderSense + FundSense + InvestSense).

Η ιδέα: ΕΝΑ πράγμα να δεις πρώτο — ό,τι αξίζει από όλα τα modules:
matches, χρηματοδοτήσεις, επενδυτικά σήματα, mandates (advisor) — και το
**Value Delivered** panel (τι σου έδωσε το σύστημα, μετρημένο).

**RiskOS (§121-122 του V2)**: Surety opportunities + πρόσφατες M&A συναλλαγές.
**AI Synthesis**: 1 κλήση LLM (cached/ημέρα!) — «τι σημαίνει σήμερα»,
ΜΟΝΟ από τα δεδομένα (abstention όταν δεν υπάρχει βάση).

Deterministic — εκτός του ai_brief. Δεν αγγίζει το `/api/today`.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request

from backend.db.mongo import get_db
from backend.db.repositories import match_repo
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/morning", tags=["morning"])

_HOT_STAGES = ("planning", "announced", "market_testing", "tender_preparation",
               "tender", "awarded")


def _fmt_money(v: Any) -> str:
    if not isinstance(v, (int, float)) or v <= 0:
        return "—"
    return f"{v:,.0f}€".replace(",", ".")


def _greeting() -> str:
    hour = (datetime.now(timezone.utc).hour + 3) % 24  # Europe/Athens ≈
    if 5 <= hour < 12:
        return "Καλημέρα"
    if 12 <= hour < 17:
        return "Καλησπέρα"
    return "Καλό βράδυ"


def _short(title: str | None, limit: int = 90) -> str:
    t = (title or "").strip()
    return t if len(t) <= limit else t[:limit - 3] + "…"


def _iso(v: Any) -> str | None:
    return v.isoformat() if isinstance(v, datetime) else None


def value_summary(matches: list[dict[str, Any]], *, drafts_count: int = 0,
                  funding_upcoming: int = 0, signals_total: int = 0,
                  days: int = 30,
                  now: datetime | None = None) -> dict[str, Any]:
    """Value Delivered — deterministic (testable, χωρίς DB)."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)

    def _recent(m: dict) -> bool:
        ts = m.get("matched_at") or m.get("updated_at")
        return isinstance(ts, datetime) and (
            ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)) >= cutoff

    new_window = [m for m in matches if _recent(m)]
    won = [m for m in matches if m.get("user_status") == "won"]

    def _val(m: dict) -> float:
        try:
            return float(m.get("tender_estimated_value_eur") or 0.0)
        except (TypeError, ValueError):
            return 0.0

    return {
        "window_days": days,
        "new_matches": len(new_window),
        "opportunities_eur": round(sum(_val(m) for m in new_window), 2),
        "won": len(won),
        "won_eur": round(sum(_val(m) for m in won), 2),
        "drafts": drafts_count,
        "funding_upcoming": funding_upcoming,
        "signals_total": signals_total,
    }


async def _advisor_value(db: Any, now: datetime, *,
                         signals_total: int = 0) -> dict[str, Any]:
    """INVEST KPIs για advisor org — ΑΝΤΙ του supplier 0/0/0 panel!

    Live εύρημα audit: το «VALUE DELIVERED: 0 ευκαιρίες / 0 νίκες / 0 drafts»
    φαινόταν ΣΠΑΣΜΕΝΟ στον Halden (δεν είναι supplier!). Εδώ: pipeline που
    ΠΡΑΓΜΑΤΙΚΑ αφορά advisor.
    """
    header = "📊 INVEST PIPELINE — ΖΩΝΤΑΝΗ ΕΙΚΟΝΑ"
    kpis: list[dict[str, Any]] = []

    # Surety pipeline (εγγυήσεις καλής εκτέλεσης)
    try:
        pipe = 0.0
        n = 0
        cursor = db["invest_surety_opportunities"].find(
            {}, {"guarantee_eur": 1})
        async for s in cursor:
            pipe += float(s.get("guarantee_eur") or 0.0)
            n += 1
        kpis.append({
            "label": "Surety pipeline",
            "value": _fmt_money(pipe) if pipe else "—",
            "sub": f"{n} ευκαιρίες εγγυήσεων" if n else "χωρίς ευκαιρίες",
        })
    except Exception:  # noqa: BLE001
        pass

    # M&A κίνηση 30 ημερών (epant)
    try:
        ma_n = await db["invest_signals"].count_documents(
            {"signal_type": "ma",
             "observed_at": {"$gte": now - timedelta(days=30)}})
        kpis.append({
            "label": "M&A κίνηση (30μ)",
            "value": ma_n,
            "sub": "ανακοινωμένες συναλλαγές",
        })
    except Exception:  # noqa: BLE001
        pass

    # Χρηματοδοτήσεις (FundSense ενεργές)
    try:
        fs_n = await db["fs_opportunities"].count_documents({})
        kpis.append({
            "label": "Χρηματοδοτήσεις",
            "value": fs_n,
            "sub": "ενεργές προσκλήσεις FundSense",
        })
    except Exception:  # noqa: BLE001
        pass

    kpis.append({
        "label": "Σήματα αγοράς",
        "value": signals_total,
        "sub": "πρώιμη πληροφόρηση",
    })

    return {"header": header, "kpis": kpis[:4],
            "window_days": 30, "signals_total": signals_total}


_AI_SYSTEM = """Είσαι senior investment advisor σε ελληνικό advisory firm. Σου δίνονται τα σημερινά ΔΕΔΟΜΕΝΑ (λίστα). Σύνθεσε 3-4 ΣΤΕΓΝΕΣ προτάσεις: «τι σημαίνει σήμερα για έναν advisor».
ΚΑΝΟΝΕΣ: ΜΟΝΟ από τα δεδομένα — ΠΟΤΕ επινόηση, υποσχέσεις ή προβλέψεις. Αν δεν υπάρχει ουσιαστικό περιεχόμενο → απάντησε ακριβώς: INSUFFICIENT DATA. Ύφος: επαγγελματικό, σύντομο."""


async def _ai_morning_summary(sections: dict[str, Any],
                               user_id: Any = None) -> str | None:
    """AI σύνθεση ημέρας — 1 κλήση, cached/ημέρα, abstention αν κενά."""
    lines: list[str] = []
    ts = sections.get("tendersense") or {}
    for u in (ts.get("urgent") or [])[:3]:
        lines.append(f"- Λήγει σε {u.get('hours')} ώρες: {u.get('title')} "
                     f"({u.get('authority')}) {u.get('value_text')} — "
                     f"match {u.get('match_pct')}%")
    for f in (ts.get("fresh") or [])[:3]:
        lines.append(f"- Νέο match: {f.get('title')} ({f.get('value_text')})")
    riskos = sections.get("riskos") or {}
    for s in (riskos.get("surety") or [])[:3]:
        lines.append(f"- Surety ευκαιρία: {s.get('contractor')} — "
                     f"εκτιμώμενη εγγύηση ~{s.get('guarantee_text')}")
    for m in (riskos.get("ma_recent") or [])[:2]:
        lines.append(f"- M&A: {m.get('target')} ← {m.get('buyer')}")
    for f in (sections.get("fundsense") or {}).get("recent") or []:
        lines.append(f"- Χρηματοδότηση: {f.get('title')}")
    if not lines:
        return None
    try:
        from backend.core.ttl_cache import ttl_get, ttl_set

        cache_key = ("morning_ai:"
                     + datetime.now(timezone.utc).strftime("%Y-%m-%d")
                     + ":" + str(user_id or "anon"))
        cached = ttl_get(cache_key)
        if cached is not None:
            return cached.get("text")
        from backend.config import get_settings
        from backend.core.ai.llm_client import NO_THINKING, get_llm_client

        client = get_llm_client()
        resp = await asyncio.wait_for(
            client.chat.completions.create(
                model=get_settings().llm_model_flash,
                messages=[{"role": "system", "content": _AI_SYSTEM},
                          {"role": "user", "content": "\n".join(lines)}],
                temperature=0.2, max_tokens=500, extra_body=NO_THINKING),
            timeout=90.0)
        text = (resp.choices[0].message.content or "").strip()
        if not text or "INSUFFICIENT DATA" in text:
            return None
        ttl_set(cache_key, {"text": text}, 6 * 3600.0)
        return text
    except Exception:  # noqa: BLE001 — το πρωί ΔΕΝ σπάει ποτέ
        return None


@router.get("")
async def morning_briefing(request: Request,
                           user: User = Depends(get_current_user)) -> dict[str, Any]:
    db = get_db()
    now = datetime.now(timezone.utc)
    sections: dict[str, Any] = {}
    org_id = None
    try:
        from backend.core.tenancy import resolve_org_for_user

        org = await resolve_org_for_user(
            request.headers.get("host", ""), user.id)
        org_id = org["_id"] if org else None
    except Exception:  # noqa: BLE001
        org_id = None

    # ── TenderSense: matches ────────────────────────────────────────────
    floor = float(getattr(user, "min_contract_value_eur", None) or 0) or None
    try:
        matches, _total = await match_repo.list_for_user(
            user.id, user_status=None, min_score=0.0, tender_id=None,
            limit=300, skip=0, floor_value_min=floor)
    except Exception:  # noqa: BLE001 — το Πρωί δεν σπάει ποτέ
        matches = []

    urgent: list[dict[str, Any]] = []
    for m in matches:
        d = m.get("tender_deadline")
        if not isinstance(d, datetime):
            continue
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        hours = (d - now).total_seconds() / 3600
        if 0 <= hours < 24 * 7 and len(urgent) < 3:
            urgent.append({
                "title": _short(m.get("tender_title")),
                "authority": m.get("tender_authority_name") or "Φορέας",
                "value_text": _fmt_money(m.get("tender_estimated_value_eur")),
                "match_pct": round(float(m.get("score") or 0) * 100),
                "deadline_iso": _iso(d),
                "hours": int(hours),
                "link": "/matches",
            })
    urgent.sort(key=lambda x: x["hours"])

    cutoff48 = now - timedelta(hours=48)
    fresh_matches = [
        m for m in matches
        if isinstance(m.get("matched_at"), datetime)
        and (m["matched_at"] if m["matched_at"].tzinfo
             else m["matched_at"].replace(tzinfo=timezone.utc)) >= cutoff48
    ]
    fresh_matches.sort(key=lambda m: float(m.get("score") or 0), reverse=True)
    sections["tendersense"] = {
        "module": "TenderSense",
        "urgent": urgent,
        "fresh_count": len(fresh_matches),
        "fresh": [{
            "title": _short(m.get("tender_title")),
            "authority": m.get("tender_authority_name") or "Φορέας",
            "value_text": _fmt_money(m.get("tender_estimated_value_eur")),
            "match_pct": round(float(m.get("score") or 0) * 100),
            "link": "/matches",
        } for m in fresh_matches[:3]],
        "link": "/matches",
    }

    # ── FundSense: πρόσφατες προσκλήσεις (TenderSense crawler corpus) ──
    funding_items: list[dict[str, Any]] = []
    try:
        from backend.core.crawler.funding_calls import list_funding_calls

        funding = await list_funding_calls(limit=3)
        for f in funding:
            funding_items.append({
                "title": _short(f.get("subject")),
                "organization": f.get("organization") or "—",
                "call_type": f.get("call_type"),
                "amount_text": _fmt_money(f.get("amount_eur")),
                "url": f.get("url"),
                "date_iso": _iso(f.get("issue_date")),
            })
    except Exception:  # noqa: BLE001
        funding = []
    sections["fundsense"] = {
        "module": "FundSense",
        "recent": funding_items,
        "link": "/fundsense",
    }

    # ── InvestSense: επενδυτικά σήματα ──────────────────────────────────
    signals: list[dict[str, Any]] = []
    signals_total = 0
    try:
        signals_total = await db.invest_signals.count_documents(
            {"stage": {"$in": list(_HOT_STAGES)}})
        cursor = db.invest_signals.find(
            {"stage": {"$in": list(_HOT_STAGES)}},
            {"title": 1, "stage": 1, "authority": 1, "budget_eur": 1,
             "source": 1, "source_url": 1, "observed_at": 1}
        ).sort([("observed_at", -1), ("first_seen", -1)]).limit(3)
        async for s in cursor:
            signals.append({
                "title": _short(s.get("title")),
                "stage": s.get("stage"),
                "source": s.get("source"),
                "budget_text": _fmt_money(s.get("budget_eur")),
                "source_url": s.get("source_url"),
                "date_iso": _iso(s.get("observed_at") or s.get("first_seen")),
            })
    except Exception:  # noqa: BLE001
        pass
    sections["investsense"] = {
        "module": "InvestSense",
        "signals": signals,
        "total": signals_total,
        "link": "/investsense",
    }

    # ── Advisor org (αν ο χρήστης ανήκει σε advisor edition) ────────────
    advisor: dict[str, Any] | None = None
    try:
        from backend.db.repositories.organization_repo import list_orgs_for_user

        orgs = [o for o in await list_orgs_for_user(user.id)
                if o.get("edition") == "advisor"]
        if orgs:
            from backend.core.investsense import service as iservice

            org = orgs[0]
            mandates = await iservice.list_mandates(org["_id"])
            advisor = {
                "org": org.get("name"),
                "org_slug": org.get("slug"),
                "mandates_count": len(mandates),
                "mandates": [{"title": m.get("title"),
                              "status": m.get("status")}
                             for m in mandates[:3]],
            }
    except Exception:  # noqa: BLE001
        advisor = None
    sections["advisor"] = advisor

    financial = None
    try:
        from backend.core.investsense.financial_filings import fetch_for_vat
        from backend.core.investsense.financials import compute_ratios

        vat = str(getattr(user, "vat_number", "") or "").strip()
        if vat:
            fr = await fetch_for_vat(db, vat)
            if fr:
                st = fr.get("statements") or {}
                calc = compute_ratios(st)
                financial = {
                    "module": "Financials",
                    "year": fr.get("year"),
                    "period": fr.get("period"),
                    "source": fr.get("source"),
                    "provider": fr.get("provider"),
                    "as_of": fr.get("as_of"),
                    "source_url": fr.get("source_url"),
                    "company_name": fr.get("company_name"),
                    "revenue_eur": (st.get("income") or {}).get("revenue"),
                    "ebitda_eur": (st.get("income") or {}).get("ebitda"),
                    "net_income_eur": (st.get("income") or {}).get("net_income"),
                    "total_debt_eur": (st.get("balance") or {}).get("total_debt"),
                    "ratios": {
                        name: (calc.get("ratios") or {}).get(name, {}).get("value")
                        for name in ("net_debt_ebitda", "debt_equity",
                                     "current_ratio", "interest_coverage")
                    },
                    "computed": calc.get("computed"),
                    "available": calc.get("available"),
                    "link": "/investsense",
                }
    except Exception:  # noqa: BLE001
        financial = None
    sections["financials"] = financial

    # ── Value Delivered ─────────────────────────────────────────────────
    try:
        drafts_count = await db["drafts"].count_documents(
            {"user_id": user.id})
    except Exception:  # noqa: BLE001
        drafts_count = 0
    value = value_summary(matches, drafts_count=drafts_count,
                          funding_upcoming=len(funding_items),
                          signals_total=signals_total, now=now)

    # ADVISOR org → INVEST KPIs ΑΝΤΙ supplier «Value Delivered» (0/0/0!)
    try:
        from backend.db.repositories import organization_repo

        orgs = await organization_repo.list_orgs_for_user(user.id)
        if orgs and orgs[0].get("edition") == "advisor":
            value = await _advisor_value(db, now,
                                         signals_total=signals_total)
    except Exception:  # noqa: BLE001 — ποτέ δεν σπάει το πρωί
        pass

    # ── RiskOS (V2 §121-122): Surety opportunities + πρόσφατες M&A ──
    riskos: dict[str, Any] = {"surety": [], "ma_recent": []}
    try:
        cursor = db["invest_surety_opportunities"].find(
            {}, {"contractor": 1, "contractor_afm": 1, "guarantee_eur": 1,
                 "contracts_count": 1, "last_seen": 1}).sort(
            [("last_seen", -1), ("guarantee_eur", -1)]).limit(3)
        async for s in cursor:
            riskos["surety"].append({
                "contractor": s.get("contractor"),
                "contractor_afm": s.get("contractor_afm"),
                "guarantee_text": _fmt_money(s.get("guarantee_eur")),
                "contracts_count": s.get("contracts_count") or 0,
                "last_seen": s.get("last_seen"),
            })
        cursor = db["invest_signals"].find(
            {"signal_type": "ma", "stage": "announced"},
            {"title": 1, "buyer": 1, "target": 1, "source_url": 1,
             "observed_at": 1}).sort([("observed_at", -1)]).limit(3)
        async for m in cursor:
            riskos["ma_recent"].append({
                "title": (m.get("title") or "")[:140],
                "buyer": m.get("buyer"),
                "target": m.get("target"),
                "source_url": m.get("source_url"),
                "observed_at": _iso(m.get("observed_at")),
            })
    except Exception:  # noqa: BLE001 — το πρωί δεν σπάει ποτέ
        pass
    sections["riskos"] = riskos

    # 🛰 Παρακολούθηση — alerts (ο χρήστης ΠΡΕΠΕΙ να τα βλέπει στο πρωί!)
    sentinel: dict[str, Any] = {"count": 0, "items": []}
    try:
        alert_q = {"org_id": org_id} if org_id is not None else {}
        sentinel["count"] = await db["portfolio_alerts"].count_documents(alert_q)
        if sentinel["count"]:
            async for a in db["portfolio_alerts"].find(
                    alert_q, {"_id": 0}).sort("created_at", -1).limit(3):
                sentinel["items"].append({
                    "title": a.get("title"),
                    "company": a.get("company"),
                    "vat": a.get("vat"),
                    "detail": str(a.get("detail") or "")[:160],
                    "severity": a.get("severity") or "info",
                })
    except Exception:  # noqa: BLE001
        pass
    sections["sentinel"] = sentinel

    # 🌍 Watchtower (Perception §62) — εξωτερικά γεγονότα με ΕΚΘΕΣΗ στα δεδομένα
    watchtower = {"count": 0, "with_exposure": 0, "events": []}
    try:
        from backend.core.investsense.perception import list_events

        w = await list_events(db, days=7, limit=120, sort="recent")
        watchtower["count"] = w.get("count") or 0
        watchtower["with_exposure"] = w.get("with_exposure") or 0
        for e in (w.get("events") or []):
            exp = e.get("exposures") or {}
            if (exp.get("signals_total") or 0) <= 0:
                continue
            watchtower["events"].append({
                "id": e.get("id"), "type": e.get("type"),
                "title": (e.get("title") or "")[:140],
                "severity": e.get("severity"), "date": e.get("date"),
                "signals_total": exp.get("signals_total"),
                "near": [{"location": n.get("location"),
                          "distance_km": n.get("distance_km"),
                          "signals": n.get("signals")}
                         for n in (exp.get("near") or [])[:3]],
            })
            if len(watchtower["events"]) >= 3:
                break
    except Exception:  # noqa: BLE001 — το πρωί δεν σπάει ποτέ
        pass
    sections["watchtower"] = watchtower

    company = (user.company_name or "φίλε").split("(")[0].strip() or "φίλε"
    highlights = (len(urgent) + len(fresh_matches)
                  + (1 if funding_items else 0) + (1 if signals else 0))
    ai_brief = await _ai_morning_summary(sections, user.id)
    return {
        "generated_at": now.isoformat(),
        "greeting": _greeting(),
        "name": company,
        "summary": (f"{highlights} πράγματα να δεις από "
                    f"TenderSense · FundSense · InvestSense"),
        "sections": sections,
        "value": value,
        "ai_brief": ai_brief,
    }


@router.get("/meaning/for")
async def morning_meaning_for(
    q: str,
    user: User = Depends(get_current_user),
) -> dict:
    """Το νόημα/αλυσίδα ΜΙΑΣ εταιρείας — το ψαχτήρι ΑΛΛΑΖΕΙ τον Πανόπτη!"""
    import re as _re

    from backend.core.investsense.meaning import (
        DISCLAIMER,
        chain_to_mermaid,
        company_chains,
        score_chains,
    )
    from backend.core.market_graph.companies import normalize_vat
    from backend.core.semantic.canonical import canonical_key

    db = get_db()
    query = str(q).strip()
    if not query:
        return {"meaning": None, "reason": "Δώσε όνομα ή ΑΦΜ.",
                "disclaimer": DISCLAIMER}
    afm = normalize_vat(query)
    name = None
    direct_afm = bool(afm and afm.isdigit() and len(afm) == 9)
    if not direct_afm:
        ors: list[dict] = [
            {"name": {"$regex": _re.escape(query), "$options": "i"}},
            {"aliases": {"$regex": _re.escape(query), "$options": "i"}},
        ]
        key = canonical_key("organization", query)[:40]
        if key:
            ors.append({"name_key": {"$regex": "^" + _re.escape(key)}})
        # ΔΟΚΙΜΑΣΕ κατά σειρά ροής — η «καλύτερη» ΠΛΑΙΣΙΟ μπορεί να είναι ΑΜΚΕ
        # χωρίς αλυσίδα εξαρχής! (live: 3 εταιρείες με «ΠΛΑΙΣΙΟ» στο όνομα)
        cands = [d async for d in db["market_companies"].find(
            {"$or": ors}, {"vat": 1, "name": 1}).sort("decayed_eur", -1).limit(5)]
        if not cands:
            return {"meaning": None,
                    "reason": f"Δεν βρέθηκε εταιρεία για «{query}» στον γράφο.",
                    "disclaimer": DISCLAIMER}
        afm, name = str(cands[0].get("vat")), cands[0].get("name")
        for cand in cands:
            if await company_chains(db, afm=str(cand.get("vat")), limit=1):
                afm, name = str(cand.get("vat")), cand.get("name")
                break

    chains = await company_chains(db, afm=afm, limit=1)
    if not chains:
        d2 = await db["market_companies"].find_one({"vat": afm}, {"name": 1})
        return {"meaning": None, "afm": afm,
                "name": name or (d2 or {}).get("name"),
                "reason": ("Χωρίς αλυσίδα exact-key στο 24μηνο (πιθανόν "
                           "χωρίς αναθέσεις Διαύγειας). Άνοιξε το Live "
                           "Object για τον πλήρη γράφο."),
                "disclaimer": DISCLAIMER}

    scored = score_chains(chains)
    m = scored[0]
    m["flow"] = chain_to_mermaid(m)
    return {
        "meaning": m,
        "runners_up": [],
        "total_chains": len(scored),
        "method": "exact ΑΦΜ (ψαχτήρι) + deterministic score",
        "afm": afm,
        "name": name or m.get("title"),
        "disclaimer": DISCLAIMER,
    }


@router.get("/meaning")
async def morning_meaning(request: Request,
                          user: User = Depends(get_current_user)) -> dict:
    """\U0001f441\ufe0f ΤΟ ΝΟΗΜΑ — «1 in a billion» + flowchart (όλες οι editions).

    Deterministic (exact keys). Αν ο χρήστης ανήκει σε advisor org, το
    «ΓΙΑ ΣΕΝΑ» μπαίνει στο score (πολλαπλασιαστής). Cached 120s.
    """
    from backend.core.investsense.meaning import chain_to_mermaid, top_meaning
    from backend.core.ttl_cache import ttl_get, ttl_set

    db = get_db()
    profile = None
    org_id = None
    try:
        from backend.core.investsense.relevance import org_profile
        from backend.core.tenancy import resolve_org_for_user

        org = await resolve_org_for_user(
            request.headers.get("host", ""), user.id)
        if org:
            org_id = org["_id"]
            profile = await org_profile(db, org_id)
    except Exception:  # noqa: BLE001 — το relevance είναι bonus
        profile = None
    ck = f"morning_meaning:{org_id or ''}"
    cached = ttl_get(ck)
    if cached is not None:
        return cached
    out = await top_meaning(db, profile=profile)
    m = out.get("meaning")
    if not m:
        return out
    m["flow"] = m.get("flow") or chain_to_mermaid(m)
    runners = out.get("runners_up") or []
    for r in runners:  # flow για κάθε runner — αλλάζει με το κλικ!
        r["flow"] = chain_to_mermaid(r)
    result = {
        "meaning": m,
        "flow": m["flow"],
        "runners_up": runners,
        "total_chains": out.get("total_chains"),
        "method": out.get("method"),
        "disclaimer": out.get("disclaimer"),
    }
    ttl_set(ck, result, 120.0)
    return result