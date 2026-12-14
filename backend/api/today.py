"""«Σήμερα» — το πρωινό αφήγημα του προμηθευτή.

Όχι dashboard. ΜΙΑ ιστορία με πρόσωπα, ποσά και προθεσμίες: τι τελειώνει,
τι βρήκε το σύστημα όσο κοιμόσουν, τι έρχεται πριν τους άλλους, τι
κινδυνεύει. Κάθε γραμμή = κλικ προς την πλήρη ανάλυση.
Ντετερμινιστικό — χωρίς LLM, από cached δεδομένα.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.db.mongo import get_db
from backend.db.repositories import match_repo
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/today", tags=["today"])


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if isinstance(dt, datetime) else None


def _fmt_money(v: Any) -> str:
    if not isinstance(v, (int, float)) or v <= 0:
        return "—"
    return f"{v:,.0f}€".replace(",", ".")


def _greeting() -> str:
    hour = datetime.now(timezone.utc).hour + 3  # Europe/Athens κατά προσέγγιση
    hour = hour % 24
    if 5 <= hour < 12:
        return "Καλημέρα"
    if 12 <= hour < 17:
        return "Καλησπέρα"
    return "Καλό βράδυ"


def _short_title(title: str | None) -> str:
    t = (title or "").strip()
    return t if len(t) <= 90 else t[:87] + "…"


@router.get("")
async def today_briefing(user: User = Depends(get_current_user)) -> dict[str, Any]:
    db = get_db()
    now = datetime.now(timezone.utc)
    floor = float(getattr(user, "min_contract_value_eur", None) or 0) or None
    matches, _ = await match_repo.list_for_user(
        user.id, user_status=None, min_score=0.0, tender_id=None, limit=500, skip=0,
        floor_value_min=floor)
    matches.sort(key=lambda m: m.get("tender_deadline") or datetime.max.replace(tzinfo=timezone.utc))

    # bid decisions cache
    tender_ids = [m.get("tender_id") for m in matches]
    bids: dict[Any, dict] = {}
    if tender_ids:
        cursor = db["agent_reports"].find({
            "tender_id": {"$in": tender_ids},
            "kind": "bid_no_bid",
            "$or": [{"user_id": user.id}, {"user_id": None}],
            "status": "completed",
        })
        async for d in cursor:
            bids.setdefault(d.get("tender_id"), d)
    compliance_cache: dict[Any, dict] = {}
    if tender_ids:
        cursor = db["agent_reports"].find({
            "tender_id": {"$in": tender_ids},
            "kind": "compliance_matrix",
            "user_id": user.id,
            "status": "completed",
        })
        async for d in cursor:
            compliance_cache.setdefault(d.get("tender_id"), d)

    urgent: list[dict[str, Any]] = []
    at_risk: list[dict[str, Any]] = []
    overnight: list[dict[str, Any]] = []
    for m in matches:
        deadline = m.get("tender_deadline")
        if not isinstance(deadline, datetime):
            continue
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        hours = (deadline - now).total_seconds() / 3600
        title = _short_title(m.get("tender_title"))
        authority = m.get("tender_authority_name") or "Φορέας"
        value = m.get("tender_estimated_value_eur")
        base = {
            "tender_id": str(m.get("tender_id")),
            "match_id": str(m.get("_id")),
            "title": title,
            "authority": authority,
            "value_eur": value,
            "value_text": _fmt_money(value),
            "match_pct": round(float(m.get("score") or 0) * 100),
            "deadline_iso": _iso(deadline),
        }
        if hours < 0:
            continue
        if hours < 72 and len(urgent) < 3:
            comp = compliance_cache.get(m.get("tender_id"))
            comp_payload = (comp or {}).get("payload") or {}
            coverage = comp_payload.get("coverage_score")
            if isinstance(coverage, (int, float)) and coverage <= 0:
                story = (
                    f"Ο {authority} ζητά «{title}» — {_fmt_money(value)} — και η "
                    f"προθεσμία λήγει σε {int(hours)} ώρες. Η τεχνική σου συμμόρφωση "
                    f"είναι ατεκμηρίωτη (0%) — αν ανέβουν datasheets, η απόφαση "
                    f"μετακινείται από Αναβολή σε Συμμετοχή."
                )
            else:
                story = (
                    f"Ο {authority} ζητά «{title}» — {_fmt_money(value)} — και η "
                    f"προθεσμία λήγει σε {int(hours)} ώρες. Το match σου είναι "
                    f"{round(float(m.get('score') or 0) * 100)}% — απόφαση σήμερα."
                )
            urgent.append({**base, "story": story, "hours": int(hours)})
        elif hours < 24 * 7 and len(at_risk) < 3:
            bid = bids.get(m.get("tender_id"))
            if not bid or not (bid.get("payload") or {}).get("decision"):
                at_risk.append({**base, "story": (
                    f"«{title}» του {authority} λήγει σε {int(hours / 24)} ημέρες "
                    f"χωρίς καταγεγραμμένη απόφαση — κινδυνεύει να περάσει χωρίς "
                    f"να το δεις."
                ), "days": int(hours / 24)})

    cutoff = now - timedelta(hours=48)
    for m in matches:
        matched_at = m.get("matched_at") or m.get("updated_at")
        if isinstance(matched_at, datetime) and matched_at >= cutoff:
            overnight.append({
                "tender_id": str(m.get("tender_id")),
                "match_id": str(m.get("_id")),
                "title": _short_title(m.get("tender_title")),
                "authority": m.get("tender_authority_name") or "Φορέας",
                "value_text": _fmt_money(m.get("tender_estimated_value_eur")),
                "match_pct": round(float(m.get("score") or 0) * 100),
                "deadline_iso": _iso(m.get("tender_deadline")),
            })
            if len(overnight) >= 3:
                break

    # Φ2.2 — υπηρεσίες που ταιριάζουν (το κανάλι για έργα)
    service_new = [
        m for m in matches
        if (m.get("product_kind") == "service") and (m.get("user_status") == "new")
    ]
    service_sparks: list[dict[str, Any]] = []
    for m in sorted(service_new, key=lambda x: float(x.get("score") or 0), reverse=True)[:2]:
        authority = m.get("tender_authority_name") or "Φορέας"
        value = m.get("tender_estimated_value_eur")
        service_sparks.append({
            "match_id": str(m.get("_id")),
            "tender_id": str(m.get("tender_id")),
            "service": m.get("product_name"),
            "value_text": _fmt_money(value),
            "story": (
                f"Η υπηρεσία σου «{m.get('product_name')}» ταιριάζει με "
                f"«{_short_title(m.get('tender_title'))}» του {authority} "
                f"({_fmt_money(value)}) — match {round(float(m.get('score') or 0) * 100)}%. "
                "Οι υπηρεσίες ανοίγουν έργα, όχι μόνο προμήθειες."
            ),
        })

    # Φ2.1 — προφίλ ικανοτήτων: ενημέρωση/πρόσκληση
    caps_doc = await db["company_capabilities"].find_one(
        {"user_id": user.id},
        {"services": 1, "certifications": 1, "references": 1},
    ) or {}
    caps_counts = {
        "services": len(caps_doc.get("services") or []),
        "certifications": len(caps_doc.get("certifications") or []),
        "references": len(caps_doc.get("references") or []),
    }
    capabilities = {
        **caps_counts,
        "nudge": (
            "Το προφίλ ικανοτήτων σου είναι κενό — πρόσθεσε υπηρεσίες, "
            "πιστοποιητικά και έργα αναφοράς στο /capabilities: οι υπηρεσίες "
            "γίνονται matchable entries και σε βάζουν σε έργα."
        ) if caps_counts["services"] == 0 else None,
    }

    from backend.core.agent.future_opportunities import list_future_opportunities

    fut = await list_future_opportunities(user.id, months=12, limit=12)
    ahead: list[dict[str, Any]] = []
    for it in (fut.get("items") or [])[:3]:
        if it.get("kind") == "recurrence":
            story = (
                f"Ο {it.get('authority') or 'Φορέας'} αγοράζει σε αυτή την οικογένεια "
                f"κάθε ~{int(it.get('cycle_months') or 0)} μήνες — {it.get('n')} "
                f"προηγούμενες προκηρύξεις. Η επόμενη αναμένεται σε "
                f"~{it.get('expected_in_months')} μήνες (μέσο ποσό "
                f"{_fmt_money(it.get('avg_value_eur'))}). Πρόλαβέ τους."
            )
            ahead.append({"kind": "recurrence", "story": story,
                          "link": "/radar"})
        else:
            contractors = ", ".join(it.get("contractors") or ["—"])
            story = (
                f"Η σύμβαση «{_short_title(it.get('title'))}» του "
                f"{it.get('authority') or 'Φορέα'} λήγει σε "
                f"~{it.get('expires_in_months')} μήνες (ανάδοχος: {contractors}). "
                f"Οι λήξεις οδηγούν ιστορικά σε νέα προκήρυξη — η προετοιμασία σου "
                f"μπορεί να ξεκινήσει πριν καν δημοσιευτεί."
            )
            ahead.append({"kind": "contract_expiry", "story": story,
                          "link": "/insights?tab=radar"})

    # 🔭 Scout — τι εντόπισε ΠΡΙΝ την προκήρυξη (verdicts, χωρίς lazy AI).
    from backend.core.ai import verdict_store as _verdict_store
    from backend.core.documents.pre_tender_index import CORPORA as _SCOUT_CORPORA

    scout_verdicts = await _verdict_store.recent_verdicts(
        user.id,
        corpora=["signal", "funding", "deliberation", "ted", "twin"],
        relevant_only=True,
        since=now - timedelta(days=7),
        limit=30,
    )
    scout_items: list[dict[str, Any]] = []
    if scout_verdicts:
        by_corpus: dict[str, list[str]] = {}
        for v in scout_verdicts:
            key = str(v.get("item_key") or "")
            if ":" not in key:
                continue
            corpus = str(v.get("corpus") or "")
            by_corpus.setdefault(corpus, []).append(key.split(":", 1)[1])
        titles: dict[str, dict[str, Any]] = {}
        for corpus, sids in by_corpus.items():
            try:
                if corpus == "twin":
                    docs = await db["future_twins"].find(
                        {"key": {"$in": sids}}, {"key": 1, "project_title": 1}).to_list(50)
                    for d in docs:
                        titles[f"twin:{d.get('key')}"] = {"title": d.get("project_title")}
                    continue
                spec = _SCOUT_CORPORA.get(corpus)
                if not spec:
                    continue
                docs = await db[spec["mongo"]].find(
                    {spec["id_field"]: {"$in": sids}},
                    {spec["id_field"]: 1, spec["title_field"]: 1, spec["url_field"]: 1},
                ).to_list(50)
                for d in docs:
                    sid = d.get(spec["id_field"])
                    titles[f"{corpus}:{sid}"] = {
                        "title": d.get(spec["title_field"]),
                        "url": d.get(spec["url_field"]),
                    }
                    # item_key format («publication_number:...»/«ada:...») —
                    # ίδιο με relevance_verdicts (χωρίς αυτό: url=None!)
                    titles[f"{spec['id_field']}:{sid}"] = titles[f"{corpus}:{sid}"]
            except Exception:  # noqa: BLE001 — το Σήμερα δεν σπάει ποτέ για τον Scout
                continue
        for v in scout_verdicts[:3]:
            key = str(v.get("item_key") or "")
            t = titles.get(key) or {}
            score_pct = round(float(v.get("score") or 0) * 100)
            reason = str(v.get("reason") or "").strip()
            _url = (t.get("url") or "").replace("/en/notice", "/el/notice")
            scout_items.append({
                "corpus": v.get("corpus"),
                "id": key,
                "score_pct": score_pct,
                "reason": reason,
                "title": _short_title(t.get("title")),
                "url": _url or None,
                "story": (
                    f"Ο Scout εντόπισε «{_short_title(t.get('title')) or key}» "
                    f"— σχετικότητα {score_pct}%"
                    + (f" · {reason}" if reason else "") + "."
                ),
            })
    scout = {
        "count": len(scout_verdicts),
        "items": scout_items,
        "link": "/radar",
    }

    # 🧾 Καθημερινή ροή εξόδων: τι ανέβασε πρόσφατα (7 μέρες!)
    recent_expenses: dict[str, Any] = {"count": 0, "total_eur": 0,
                                       "by_category": [], "pending": 0}
    try:
        since7 = now - timedelta(days=7)
        cat_rows = await db["margin_costs"].aggregate([
            {"$match": {"user_id": user.id, "created_at": {"$gte": since7}}},
            {"$group": {"_id": "$category", "sum": {"$sum": "$total_eur"},
                        "n": {"$sum": 1}}},
        ]).to_list(6)
        pending_n = await db["margin_invoices"].count_documents(
            {"user_id": user.id, "status": "pending"})
        recent_expenses = {
            "count": sum((c["n"] or 0) for c in cat_rows),
            "total_eur": round(sum((c["sum"] or 0) for c in cat_rows), 2),
            "by_category": [{"category": c["_id"] or "purchase",
                             "total_eur": round(c["sum"] or 0, 2),
                             "lines": c["n"]} for c in cat_rows],
            "pending": pending_n,
        }
    except Exception:  # noqa: BLE001
        pass

    # 🧾 Margin alerts — οι τιμές υλικών που ανέβηκαν (από τα τιμολόγιά του!)
    margin_alerts: list[dict[str, Any]] = []
    try:
        from backend.api.margin import _norm_item

        _mc_rows = await db["margin_costs"].aggregate([
            {"$match": {"user_id": user.id, "unit_price_eur": {"$ne": None}}},
            {"$sort": {"invoice_date": 1, "created_at": 1}},
            {"$group": {"_id": "$description",
                        "prices": {"$push": {"d": "$invoice_date",
                                             "p": "$unit_price_eur",
                                             "u": "$unit"}}}},
        ]).to_list(200)
        _merged: dict[str, dict[str, Any]] = {}
        for r in _mc_rows:
            k = _norm_item(r["_id"])
            if not k:
                continue
            _merged.setdefault(k, {"desc": r["_id"], "pts": []})["pts"].extend(
                r.get("prices") or [])
        for k, e in _merged.items():
            pts = sorted((p2 for p2 in e["pts"] if p2.get("p") is not None),
                         key=lambda x: str(x.get("d") or ""))
            if len(pts) < 2 or not pts[-2].get("p"):
                continue
            ch = (pts[-1]["p"] - pts[-2]["p"]) / pts[-2]["p"] * 100
            if abs(ch) >= 5.0:
                _u = pts[-1].get("u") or ""
                margin_alerts.append({
                    "item": e["desc"],
                    "change_pct": round(ch, 1),
                    "story": (
                        f"🧾 Το «{_short_title(e['desc'])}» {'αυξήθηκε' if ch > 0 else 'μειώθηκε'} "
                        f"{abs(round(ch, 1))}% (από {pts[-2]['p']:.2f}€ σε {pts[-1]['p']:.2f}€"
                        f"{('/' + _u) if _u else ''}) — από τα τιμολόγιά σου."),
                    "link": "/company-bi",
                })
        margin_alerts.sort(key=lambda a: -abs(a["change_pct"]))
        margin_alerts = margin_alerts[:3]
    except Exception:  # noqa: BLE001 — το Σήμερα δεν σπάει ποτέ
        margin_alerts = []

    # Ίδια πηγή με το /drafts (collection `drafts`, per-user) — ΠΟΤΕ global
    # agent reports: αλλιώς το «Σήμερα» έδειχνε 72 σε όλους και το /drafts 0.
    drafts_count = await db["drafts"].count_documents({"user_id": user.id})

    # 🕵️ Dark signals — νέα σήματα για ΕΡΓΑ ΤΟΥ ΧΡΗΣΤΗ (ο συνδετήρας!)
    # Verified-only links + «προς διερεύνηση» — από priority_alerts (V3!)
    dark_alerts: list[dict[str, Any]] = []
    try:
        rows = await db["priority_alerts"].find(
            {"user_id": user.id, "kind": "dark_signal", "suppressed": {"$ne": True}},
            {"tender_id": 1, "payload": 1, "created_at": 1},
        ).sort("created_at", -1).limit(3).to_list(3)
        for r in rows:
            p = r.get("payload") or {}
            tid = r.get("tender_id")
            t = (await db["tenders"].find_one(
                {"_id": tid}, {"title": 1})) if tid else None
            title = ((t or {}).get("title") or "Έργο σου")[:90]
            dark_alerts.append({
                "story": (f"🕵️ Νέο σήμα για «{title}»: "
                          + (p.get("summary") or "")[:160]
                          + " — προς διερεύνηση!"),
                "label": "προς διερεύνηση",
                "link": p.get("url") or (f"/tenders/{tid}" if tid else "/darkroom"),
            })
    except Exception:  # noqa: BLE001 — το «Σήμερα» δεν σπάει ποτέ
        dark_alerts = []

    financials = None
    vat = str(getattr(user, "vat_number", "") or "").strip()
    try:
        from backend.core.investsense.financial_filings import fetch_for_vat
        from backend.core.investsense.financials import compute_ratios

        if vat:
            fr = await fetch_for_vat(db, vat)
            if fr:
                st = fr.get("statements") or {}
                calc = compute_ratios(st)
                financials = {
                    "vat": vat,
                    "year": fr.get("year"),
                    "period": fr.get("period"),
                    "provider": fr.get("provider"),
                    "source": fr.get("source"),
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
        financials = None

    intel: dict[str, Any] = {"findings": [], "links": [], "brief": None}
    brief_org_id = None
    try:
        member = await db["org_members"].find_one(
            {"user_id": user.id}, {"org_id": 1})
        brief_org_id = (member or {}).get("org_id")
    except Exception:  # noqa: BLE001
        brief_org_id = None
    try:
        from backend.core.investsense.intel_brief import build_brief
        intel["brief"] = await build_brief(
            db, org_id=brief_org_id, user_id=user.id,
            vat=vat or None,
        )
    except Exception:  # noqa: BLE001 - today must never fail
        intel["brief"] = None
    if vat:
        try:
            org_id = brief_org_id
            if org_id:
                finding_rows = await db["intel_findings"].find(
                    {"org_id": org_id, "entities.afm": vat,
                     "status": {"$nin": ["dismissed", "closed"]}},
                    {"type": 1, "severity": 1, "status": 1, "title": 1,
                     "summary": 1, "why_now": 1, "materiality": 1},
                ).sort([("severity_rank", 1), ("created_at", -1)]).limit(3).to_list(3)
                intel["findings"] = [{
                    "id": str(f.get("_id") or ""),
                    "type": f.get("type"),
                    "severity": f.get("severity"),
                    "status": f.get("status"),
                    "title": f.get("title"),
                    "summary": f.get("summary"),
                    "why_now": f.get("why_now"),
                    "materiality": f.get("materiality") or {},
                } for f in finding_rows]
                link_rows = await db["link_hypotheses"].find(
                    {"org_id": org_id,
                     "$or": [{"target.vat": vat}, {"candidate.vat": vat}],
                     "status": {"$in": [
                         "proposed", "needs_review", "verified"]}},
                    {"type": 1, "status": 1, "relation": 1, "confidence": 1,
                     "hypothesis": 1, "target": 1, "candidate": 1,
                     "fact_basis": 1, "context": 1},
                ).sort([("confidence", -1), ("created_at", -1)]).limit(3).to_list(3)
                intel["links"] = [{
                    "id": str(x.get("_id") or ""),
                    "type": x.get("type"),
                    "status": x.get("status"),
                    "relation": x.get("relation"),
                    "confidence": x.get("confidence"),
                    "hypothesis": x.get("hypothesis"),
                    "target": {
                        "vat": (x.get("target") or {}).get("vat"),
                        "name": (x.get("target") or {}).get("name"),
                    },
                    "candidate": {
                        "vat": (x.get("candidate") or {}).get("vat"),
                        "name": (x.get("candidate") or {}).get("name"),
                    },
                    "fact_basis": x.get("fact_basis") or [],
                    "context": x.get("context") or {},
                } for x in link_rows]
        except Exception:  # noqa: BLE001
            intel["findings"] = []
            intel["links"] = []

    urgent_headers = sum(1 for x in (len(urgent), len(at_risk), len(ahead), len(overnight)) if x)
    urgent_headers += 1 if service_sparks else 0
    urgent_headers += 1 if capabilities.get("nudge") else 0
    urgent_headers += 1 if scout_items else 0
    urgent_headers += 1 if margin_alerts else 0
    urgent_headers += 1 if dark_alerts else 0
    company = (user.company_name or "φίλε").split("(")[0].strip() or "φίλε"
    latest_match = await db["matches"].find_one(
        {"user_id": user.id}, {"matched_at": 1},
        sort=[("matched_at", -1)])
    latest_tender = await db["tenders"].find_one(
        {}, {"created_at": 1}, sort=[("created_at", -1)])
    return {
        "generated_at": now.isoformat(),
        "matches_as_of": _iso((latest_match or {}).get("matched_at")),
        "tenders_as_of": _iso((latest_tender or {}).get("created_at")),
        "greeting": f"{_greeting()}, {company}. Σήμερα έχεις {max(1, len(urgent) + len(at_risk) + len(ahead) + len(service_sparks) + len(scout_items))} πράγματα να δεις:",
        "company": {"vat": vat, "name": user.company_name},
        "urgent": urgent,
        "at_risk": at_risk,
        "overnight": overnight,
        "ahead": ahead,
        "services": service_sparks,
        "scout": scout,
        "margin_alerts": margin_alerts,
        "dark_alerts": dark_alerts,
        "recent_expenses": recent_expenses,
        "financials": financials,
        "intel": intel,
        "capabilities": capabilities,
        "ready_work": {
            "draft_packages": drafts_count,
            "message": f"{drafts_count} έτοιμα draft πακέτα σε περιμένουν — δουλεύτηκαν όσο έλειπες.",
        } if drafts_count else {"draft_packages": 0, "message": None},
        "sections": urgent_headers,
    }


class ScoutExplainRequest(BaseModel):
    item_key: str = Field(min_length=3, max_length=200)


_SCOUT_EXPLAIN_SYSTEM = (
    "Είσαι ο αναλυτής του Scout στο TenderSense. Παίρνεις ένα ΠΡΟΪΟΝ "
    "(πρώιμο σήμα πριν την προκήρυξη) και το προφίλ μιας εταιρείας. "
    "Γράφεις ΣΥΝΤΟΜΗ επιχειρησιακή ανάλυση στα ελληνικά: τι είναι, γιατί "
    "αφορά την εταιρεία, τι ξέρουμε από το ιστορικό, τι περιμένουμε. "
    "Συγκεκριμένος, με αριθμούς όπου υπάρχουν, ΧΩΡΙΣ υποθέσεις που δεν "
    "στηρίζονται στα δεδομένα που σου δίνονται. Αν κάτι δεν το ξέρεις, "
    "γράψε «—»."
)


@router.post("/scout-explain")
async def scout_explain(
    payload: ScoutExplainRequest,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """🤖 «Τι σημαίνει αυτό;» — on-demand ανάλυση του Κάλχα (cached!)."""
    from backend.core.documents.pre_tender_index import CORPORA as _SCOUT_CORPORA

    db = get_db()
    key = payload.item_key.strip()
    v = await db["relevance_verdicts"].find_one(
        {"user_id": user.id, "item_key": key})
    if v is None:
        raise HTTPException(status_code=404, detail="Δεν βρέθηκε το finding.")
    if v.get("explain"):
        return {"explain": v["explain"], "cached": True}

    corpus = str(v.get("corpus") or "")
    sid = key.split(":", 1)[1] if ":" in key else key

    title = desc = date = ""
    cpv: list[str] = []
    if corpus == "twin":
        r = await db["future_twins"].find_one({"key": sid}) or {}
        title = str(r.get("project_title") or "")
        desc = str(r.get("summary") or r.get("description") or "")[:800]
    else:
        spec = _SCOUT_CORPORA.get(corpus)
        if spec:
            r = await db[spec["mongo"]].find_one({spec["id_field"]: sid}) or {}
            title = str(r.get(spec["title_field"]) or "")
            desc = " ".join(
                str(r.get(f) or "") for f in (spec.get("text_fields") or ())
            )[:800]
            if spec.get("cpv_field"):
                cpv = [str(x) for x in (r.get(spec["cpv_field"]) or []) if x][:5]
            date = str(r.get(spec["date_field"]) or "")

    prof: list[str] = []
    async for cdoc in db["catalogs"].find(
            {"user_id": user.id, "active": True, "deleted_at": None},
            {"name": 1, "description": 1}).limit(4):
        txt = " ".join(x for x in (str(cdoc.get("name") or ""),
                                   str(cdoc.get("description") or "")) if x)
        if txt:
            prof.append(txt[:160])

    graph_bits: list[str] = []
    if cpv:
        try:
            q = {"cpv": {"$in": cpv[:3]}}
            tot = await db["awards"].aggregate([
                {"$match": q},
                {"$group": {"_id": None, "s": {"$sum": "$amount_eur"},
                            "n": {"$sum": 1}}},
            ]).to_list(1)
            if tot and tot[0].get("n"):
                s_sum = f"{tot[0]['s']:,.0f}".replace(",", ".") if tot[0].get("s") else "—"
                graph_bits.append(
                    f"{tot[0]['n']} αναθέσεις ιστορικά στο CPV (σύνολο ~{s_sum}€).")
        except Exception:  # noqa: BLE001 — το explain δεν σπάει ποτέ
            pass
    # 🏆 Οι ΔΙΚΕΣ ΜΑΣ αναθέσεις (ΚΗΜΔΗΣ!) — το πραγματικό «κόσμημα»
    comp = (user.company_name or "").strip()
    if comp:
        try:
            import re as _re

            key_name = comp.split()[0] if comp else ""
            if len(key_name) >= 3:
                n_own = await db["awards"].count_documents(
                    {"contractor_name": {"$regex": _re.escape(key_name),
                                         "$options": "i"}})
                if n_own:
                    graph_bits.append(
                        f"{n_own} αναθέσεις ιστορικά με το όνομά σας (ΚΗΜΔΗΣ — "
                        f"contractor ~«{key_name}»).")
        except Exception:  # noqa: BLE001
            pass

    from backend.core.ai.json_utils import loads_lenient
    from backend.core.ai.llm_client import NO_THINKING, get_llm_client
    from backend.config import get_settings

    s = get_settings()
    client = get_llm_client()
    user_prompt = (
        "ΣΗΜΑ ΠΡΟΪΟΝ (πριν την προκήρυξη):\n"
        f"Τίτλος: {title or sid}\nΠεριγραφή: {desc or '—'}\n"
        f"Πηγή: {corpus} · CPV: {', '.join(cpv) or '—'} · Ημερομηνία: {date or '—'}\n\n"
        f"ΚΡΙΣΗ SCOUT: σχετικότητα {round(float(v.get('score') or 0) * 100)}%"
        f" — {v.get('reason') or '—'}\n\n"
        f"ΕΤΑΙΡΕΙΑ: {user.company_name or '—'}\n"
        f"ΠΡΟΦΙΛ/ΚΑΤΑΛΟΓΟΣ: {' · '.join(prof) or '—'}\n"
        f"ΙΣΤΟΡΙΚΟ ΑΓΟΡΑΣ (γράφος): {' '.join(graph_bits) or '—'}\n\n"
        'Απάντησε ΜΟΝΟ με JSON: {"what": "τι είναι (2-3 προτάσεις, απλά)", '
        '"why_us": "γιατί αφορά την εταιρεία (με βάση το προφίλ)", '
        '"from_graph": "τι ξέρουμε από το ιστορικό (ή «—»)", '
        '"expectation": "τι περιμένουμε (χρονοδιάγραμμα/αξία — μόνο αν στηρίζεται)", '
        '"confidence": "high|medium|low"}'
    )
    resp = await client.chat.completions.create(
        model=s.llm_model_reasoner,
        messages=[{"role": "system", "content": _SCOUT_EXPLAIN_SYSTEM},
                  {"role": "user", "content": user_prompt}],
        response_format={"type": "json_object"},
        temperature=0.3,
        max_tokens=700,
        extra_body=NO_THINKING,
    )
    raw = (resp.choices[0].message.content or "").strip()
    try:
        ex = loads_lenient(raw)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=502,
                            detail="Η ανάλυση δεν ήταν έγκυρη — δοκίμασε ξανά.")
    explain = {
        "what": str(ex.get("what") or "")[:600],
        "why_us": str(ex.get("why_us") or "")[:600],
        "from_graph": str(ex.get("from_graph") or "")[:600],
        "expectation": str(ex.get("expectation") or "")[:600],
        "confidence": str(ex.get("confidence") or "medium")[:10],
        "at": datetime.now(timezone.utc).isoformat(),
    }
    await db["relevance_verdicts"].update_one(
        {"_id": v["_id"]}, {"$set": {"explain": explain}})
    return {"explain": explain, "cached": False}
