"""THE EYE — Meaning Engine (Φ1: chains · Φ2: top meaning · Φ3: push).

Η αρχή (`docs/MEANING_ENGINE.md`): τα δεδομένα → 4 μηχανές → **ΤΟ ΜΑΤΙ**
(cross-module fusion) → **MEANING = 1 IN A BILLION** → ο άνθρωπος.

**Φ1 — deterministic αλυσίδες** (ΜΟΝΟ exact keys, κανένα LLM):
- A) `FUNDING → PROJECT → TENDER`:
  linked signals (mis/ada exact, link_method=identifier|llm) → projects
  (mis_codes/ada_refs) → tenders (adam_refs ↔ extra_metadata.adam) →
  *επόμενος κρίκος: award (gap — δηλώνεται έντιμα, όχι εφεύρεση)*
- B) `COMPANY → AWARDS → SURETY → FINANCIALS` (contractor_afm/afm exact)

**Φ2 — Meaning Score** (deterministic, explainable):
`0.45×value + 0.30×completeness + 0.25×recency` → το ΤΟΠ-1 «1 in a billion».
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

DISCLAIMER = ("Το «νόημα» προκύπτει αποκλειστικά από exact-key συνδέσεις των "
              "δεδομένων μας (ΑΔΑ/ΑΔΑΜ/ΟΠΣ/ΑΦΜ) — δεν αποτελεί σύσταση.")

_EXPECTED_LINKS = {"project": 4, "company": 3}  # signal→project→tender→(award) | company→awards→surety/fin


def _iso(v: Any) -> str | None:
    if isinstance(v, datetime):
        return v.isoformat()
    return None


def _days_ago(v: Any, now: datetime) -> float | None:
    if not isinstance(v, datetime):
        return None
    if v.tzinfo is None:
        v = v.replace(tzinfo=timezone.utc)
    return max(0.0, (now - v).total_seconds() / 86400.0)


def score_chains(chains: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Φ2: deterministic score + reasons. Μεγαλύτερο = πιο «1 in a billion»."""
    now = datetime.now(timezone.utc)
    for ch in chains:
        value = float(ch.get("value_eur") or 0)
        value_score = min(1.0, math.log10(1.0 + value) / 10.0) if value > 0 else 0.0
        expected = _EXPECTED_LINKS.get(ch.get("kind") or "", 3)
        completeness = min(1.0, len(ch.get("links") or []) / expected)
        days = _days_ago(ch.get("last_date"), now)
        recency = 1.0 / (1.0 + (days / 30.0)) if days is not None else 0.3
        rel = ch.get("relevance") or {}
        rel_score = float(rel.get("score") or 0.0)
        base = 0.45 * value_score + 0.30 * completeness + 0.25 * recency
        # «ΓΙΑ ΣΕΝΑ» = ΠΟΛΛΑΠΛΑΣΙΑΣΤΗΣ: ένας πελάτης σου σε €1M κερδίζει
        # τον άσχετο των €100M — αυτό είναι το νόημα του Ματιού!
        score = base * (1.0 + 0.6 * rel_score) if rel_score > 0 else base
        reasons: list[str] = []
        if rel.get("reasons"):
            reasons.append("ΓΙΑ ΣΕΝΑ: " + " · ".join(rel["reasons"]))
        if value > 0:
            reasons.append(f"οικονομικό μέγεθος €{value:,.0f}")
        if completeness >= 1.0:
            reasons.append(f"πλήρης αλυσίδα ({len(ch['links'])} κρίκοι, exact keys)")
        elif completeness >= 0.5:
            reasons.append(f"μερική αλυσίδα ({len(ch['links'])}/{expected} κρίκοι)")
        if days is not None and days <= 30:
            reasons.append(f"φρέσκο (εντός {int(days)} ημερών)")
        ch["score"] = round(score, 4)
        ch["reasons"] = reasons
    chains.sort(key=lambda c: -c.get("score", 0.0))
    return chains


def _link(kind: str, label: str, *, refs: dict[str, Any] | None = None,
          url: str | None = None, date: Any = None,
          value_eur: float | None = None) -> dict[str, Any]:
    return {
        "type": kind, "label": (label or "")[:220],
        "refs": {k: v for k, v in (refs or {}).items() if v},
        "url": url, "date": _iso(date), "value_eur": value_eur,
    }


# ── Φ1a: FUNDING → PROJECT → TENDER ─────────────────────────────────────────

async def project_chains(db: Any, *, limit: int = 25,
                         signals_scan: int = 300) -> list[dict[str, Any]]:
    """Αλυσίδες από τα linked funding signals προς projects και tenders."""
    sig_proj = {"title": 1, "source": 1, "source_url": 1, "mis": 1, "ada": 1,
                "budget_eur": 1, "stage": 1, "linked_to_project": 1,
                "link_method": 1, "link_confidence": 1, "first_seen": 1,
                "authority": 1, "signal_type": 1}
    signals = [s async for s in db["invest_signals"].find(
        {"linked_to_project": {"$exists": True, "$nin": [None, "QUEUE"]}},
        sig_proj).sort("first_seen", -1).limit(signals_scan)]
    if not signals:
        return []
    # Νεότερο signal ανά project
    by_proj: dict[str, dict[str, Any]] = {}
    for s in signals:
        by_proj.setdefault(str(s["linked_to_project"]), s)
    keys = list(by_proj.keys())[:limit]
    proj_proj = {"key": 1, "canonical_title": 1, "mis_codes": 1, "ada_refs": 1,
                 "adam_refs": 1, "proclamations": 1, "authorities": 1,
                 "current_stage": 1, "budget_current": 1, "first_seen": 1,
                 "last_seen": 1}
    projects = {}
    async for p in db["projects"].find({"key": {"$in": keys}}, proj_proj):
        projects[str(p["key"])] = p

    chains: list[dict[str, Any]] = []
    for key in keys:
        proj = projects.get(key)
        sig = by_proj[key]
        if proj is None:
            continue
        links: list[dict[str, Any]] = [
            _link("funding_signal", sig.get("title") or "",
                  refs={"mis": sig.get("mis"), "ada": sig.get("ada")},
                  url=sig.get("source_url"), date=sig.get("first_seen"),
                  value_eur=sig.get("budget_eur")),
            _link("project", proj.get("canonical_title") or "",
                  refs={"mis": ", ".join((proj.get("mis_codes") or [])[:3]),
                        "ada": ", ".join((proj.get("ada_refs") or [])[:2])},
                  date=proj.get("first_seen"),
                  value_eur=proj.get("budget_current")),
        ]
        # Tenders μέσω ΑΔΑΜ (exact! kimdis: extra_metadata.adam)
        adam_refs = [a for a in (proj.get("adam_refs") or []) if a]
        tenders: list[dict[str, Any]] = []
        if adam_refs:
            t_proj = {"title": 1, "source": 1, "source_id": 1, "url": 1,
                      "estimated_value_eur": 1, "published_at": 1,
                      "deadline": 1, "authority_name": 1, "cpv_codes": 1,
                      "extra_metadata.adam": 1}
            tenders = [t async for t in db["tenders"].find(
                {"$or": [{"extra_metadata.adam": {"$in": adam_refs}},
                         {"source_id": {"$in": adam_refs}}]},
                t_proj).limit(5)]
        for t in tenders:
            links.append(_link(
                "tender", t.get("title") or "",
                refs={"adam": (t.get("extra_metadata") or {}).get("adam")
                      or t.get("source_id")},
                url=t.get("url"), date=t.get("published_at"),
                value_eur=t.get("estimated_value_eur")))

        last_date = None
        dates = [x for x in (
            sig.get("first_seen"), proj.get("last_seen"),
            *(t.get("published_at") for t in tenders)) if isinstance(x, datetime)]
        if dates:
            last_date = max(dates)
        value = max([float(v) for v in (
            sig.get("budget_eur") or 0, proj.get("budget_current") or 0,
            *((t.get("estimated_value_eur") or 0) for t in tenders))] or [0.0])
        # Candidate contractors: ποιοι παίρνουν αναθέσεις στο ΙΔΙΟ αντικείμενο
        # (exact CPV codes, 24μηνο, ΔΙΑΥΓΕΙΑ) — ΥΠΟΨΗΦΙΟΙ, όχι βεβαιότητα!
        candidates: list[dict[str, Any]] = []
        cpv_codes: list[str] = []
        for t in tenders:
            for c in (t.get("cpv_codes") or []):
                base = str(c).split("-")[0][:8]
                if base.isdigit() and base not in cpv_codes:
                    cpv_codes.append(base)
        cpv_codes = cpv_codes[:3]
        if cpv_codes:
            since2 = datetime.now(timezone.utc) - timedelta(days=730)
            pipeline = [
                {"$match": {"cpv": {"$in": cpv_codes},
                            "contractor_afm": {"$nin": [None, ""]},
                            "issue_date": {"$gte": since2}}},
                {"$group": {"_id": "$contractor_afm", "n": {"$sum": 1},
                            "total": {"$sum": {"$ifNull": ["$amount_eur", 0]}},
                            "name": {"$last": "$contractor_name"}}},
                {"$sort": {"n": -1}},
                {"$limit": 5},
            ]
            async for r in db["awards"].aggregate(pipeline):
                candidates.append({
                    "afm": str(r["_id"]), "name": r.get("name"),
                    "n": int(r["n"] or 0),
                    "total_eur": round(float(r.get("total") or 0), 2),
                    "basis": "cpv:" + ",".join(cpv_codes),
                })
        gaps: list[dict[str, Any]] = []
        if not tenders:
            gaps.append({"after": "project",
                         "expected": "tender",
                         "note": "Δεν βρέθηκε προκήρυξη με τα ΑΔΑΜ του έργου "
                                 "— παρακολούθηση ΕΣΗΔΗΣ"})
        if proj.get("current_stage") not in ("awarded", "contracted"):
            gaps.append({"after": "tender" if tenders else "project",
                         "expected": "award",
                         "note": "Επόμενος κρίκος: ανάθεση — τον δηλώνουμε ως "
                                 "εκκρεμότητα, δεν τον εφευρίσκουμε"})
        chains.append({
            "id": "proj:" + key,
            "kind": "project",
            "title": proj.get("canonical_title") or sig.get("title") or key,
            "links": links,
            "gaps": gaps,
            "candidates": candidates,
            "value_eur": round(value, 2) if value else None,
            "last_date": last_date,
            "confidence": min((float(sig.get("link_confidence") or 1.0), 1.0)),
            "method": sig.get("link_method") or "identifier",
        })
    return chains


# ── Φ1b: COMPANY → AWARDS → SURETY → FINANCIALS ─────────────────────────────

async def _company_chain_from_graph(db: Any, afm: str,
                                    window_months: int = 24
                                    ) -> dict[str, Any] | None:
    """Chain ΜΙΑΣ εταιρείας από τον ΚΗΜΔΗΣ ΓΡΑΦΟ (ΟΧΙ το μερικό Διαύγεια!).

    ΓΙΑΤΙ: το Διαύγεια ingests ΜΕΡΟΣ των αποφάσεων (BYTE: 6/€915K) ενώ ο
    γράφος έχει ΟΛΕΣ τις συμβάσεις (246/€271M). ΜΙΑ αφήγηση — και η
    Διαύγεια εμφανίζεται ΡΗΤΑ ως δευτερεύουσα πηγή, ποτέ ως headline.
    """
    mc = await db["market_companies"].find_one(
        {"vat": afm},
        {"name": 1, "n_contracts": 1, "total_eur": 1, "decayed_eur": 1,
         "n_orgs": 1, "cpv2_name": 1, "first_at": 1, "last_at": 1,
         "pagerank": 1})
    if not mc:
        return None
    name = str(mc.get("name") or afm)
    value = float(mc.get("total_eur") or 0.0)
    links: list[dict[str, Any]] = [_link(
        "company", name, refs={"afm": afm}, date=mc.get("last_at"))]
    if mc.get("n_contracts"):
        links.append(_link(
            "awards",
            f"{mc.get('n_contracts')} συμβάσεις ΚΗΜΔΗΣ σε "
            f"{mc.get('n_orgs')} φορείς — €{value:,.0f} σύνολο",
            refs={"afm": afm}, value_eur=value, date=mc.get("last_at")))

    tops = [e async for e in db["market_graph_edges"].find(
        {"src_key": afm, "relation": "AWARDED_TO"},
        {"dst_label": 1, "total_eur": 1, "n_contracts": 1}
    ).sort("total_eur", -1).limit(5)]
    if tops:
        t = tops[0]
        links.append(_link(
            "top_authority",
            f"κορυφαίος πελάτης: {str(t.get('dst_label') or '')[:70]} "
            f"(€{float(t.get('total_eur') or 0):,.0f} · "
            f"{t.get('n_contracts')}x)",
            refs={"afm": afm}, value_eur=t.get("total_eur")))
    if len(tops) >= 2:
        links.append(_link(
            "flow_spread",
            f"ροή σε {len(tops)}+ φορείς — top-3: "
            + " · ".join(str(x.get("dst_label") or "")[:32] for x in tops[1:3]),
            refs={"afm": afm}))

    part = await db["market_graph_edges"].find_one(
        {"relation": "PARTNERED_WITH",
         "$or": [{"src_key": afm}, {"dst_key": afm}]},
        {"src_key": 1, "src_label": 1, "dst_label": 1,
         "n_contracts": 1},
        sort=[("n_contracts", -1)])
    if part:
        other = (part.get("dst_label") if part.get("src_key") == afm
                 else part.get("src_label"))
        links.append(_link(
            "partners",
            f"κοινοπραξία με {str(other or '')[:60]} "
            f"({part.get('n_contracts')}x κοινές συμβάσεις)",
            refs={"afm": afm}))

    surety = await db["invest_surety_opportunities"].find_one(
        {"contractor_afm": afm}, {"guarantee_eur": 1, "contracts_count": 1})
    if surety and surety.get("guarantee_eur"):
        links.append(_link(
            "surety", f"Εγγύηση ~€{float(surety['guarantee_eur']):,.0f}",
            refs={"afm": afm}, value_eur=surety.get("guarantee_eur")))
    fin = await db["invest_financials"].find_one(
        {"afm": afm}, sort=[("year", -1)])
    if fin:
        inc = (fin.get("statements") or {}).get("income") or {}
        links.append(_link(
            "financials",
            f"Χρήση {fin.get('year')}"
            + (f" · Κύκλος εργασιών €{float(inc['revenue']):,.0f}"
               if inc.get("revenue") else ""),
            refs={"afm": afm}, url=fin.get("source_url"),
            date=fin.get("extracted_at")))

    # Διαύγεια = ΔΕΥΤΕΡΕΥΟΥΣΑ, ΡΗΤΑ με ετικέτα (ποτέ headline!)
    try:
        n_dia = await db["awards"].count_documents({"contractor_afm": afm})
    except Exception:  # noqa: BLE001
        n_dia = 0
    if n_dia:
        links.append(_link(
            "diavgeia",
            f"Διαύγεια (δευτερεύουσα πηγή): {n_dia} αποφάσεις "
            "καταγεγραμμένες στο δικό μας ingest",
            refs={"afm": afm}))

    return {
        "id": "comp:" + afm,
        "kind": "company",
        "title": name,
        "links": links,
        "gaps": [],
        "value_eur": round(value, 2) or None,
        "last_date": mc.get("last_at") or mc.get("first_at"),
        "confidence": 1.0,
        "method": "kimdis_graph",
    }


async def company_chains(db: Any, *, limit: int = 15,
                         window_months: int = 24,
                         afm: str | None = None) -> list[dict[str, Any]]:
    """Αλυσίδες ανά εταιρεία — ΟΛΕΣ από τον ΚΗΜΔΗΣ ΓΡΑΦΟ (consistency!).

    ``afm``: ΜΟΝΟ αυτή η εταιρεία — αλλιώς οι top-15 κατά decayed αξία.
    ΙΔΙΑ πηγή και για τις δύο διαδρομές (live bug: το global ήταν ακόμα
    awards-based «ΟΤΕ 57 αναθέσεις €58M» vs γράφος 831/€4,67δισ.!).
    """
    if afm:
        chain = await _company_chain_from_graph(db, str(afm), window_months)
        return [chain] if chain else []

    tops = [d async for d in db["market_companies"].find(
        {"n_contracts": {"$gt": 0}}, {"vat": 1}
    ).sort("decayed_eur", -1).limit(limit)]
    chains: list[dict[str, Any]] = []
    for t in tops:
        c = await _company_chain_from_graph(db, str(t.get("vat")),
                                            window_months)
        if c:
            chains.append(c)
    return chains


async def _legacy_awards_chains(db: Any, *, limit: int = 15,
                                window_months: int = 24
                                ) -> list[dict[str, Any]]:
    """ΠΑΛΙΟ awards-based (κρατείται για reference — ΠΟΤΕ σε UI!)."""
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    since = now - timedelta(days=30 * window_months)
    match = ({"contractor_afm": str(afm)} if afm
             else {"contractor_afm": {"$nin": [None, ""]}})
    pipeline = [
        {"$match": {**match, "issue_date": {"$gte": since}}},
        {"$group": {"_id": "$contractor_afm", "n": {"$sum": 1},
                    "total": {"$sum": {"$ifNull": ["$amount_eur", 0]}},
                    "last": {"$max": "$issue_date"}}},
        {"$sort": {"total": -1}},
        {"$limit": limit},
    ]
    rows = [r async for r in db["awards"].aggregate(pipeline)]
    chains: list[dict[str, Any]] = []
    for r in rows:
        afm = str(r["_id"])
        comp = await db["invest_companies"].find_one(
            {"contractor_afm": afm},
            {"key": 1, "name": 1, "signals_count": 1, "roles": 1,
             "first_seen": 1, "last_seen": 1})
        samples = [a async for a in db["awards"].find(
            {"contractor_afm": afm},
            {"subject": 1, "amount_eur": 1, "issue_date": 1,
             "organization_label": 1, "url": 1, "ada": 1,
             "contractor_name": 1})
            .sort("issue_date", -1).limit(3)]
        surety = await db["invest_surety_opportunities"].find_one(
            {"contractor_afm": afm},
            {"guarantee_eur": 1, "contracts_count": 1})
        fin = await db["invest_financials"].find_one(
            {"afm": afm}, sort=[("year", -1)])

        name = ((comp or {}).get("name")
                or next((a.get("contractor_name") for a in samples
                         if a.get("contractor_name")), None) or afm)
        links: list[dict[str, Any]] = [_link(
            "company", name,
            refs={"afm": afm, "key": (comp or {}).get("key")},
            date=(comp or {}).get("first_seen"))]
        if samples:
            links.append(_link(
                "awards", f"{r['n']} αναθέσεις 24μήνου",
                refs={"ada": samples[0].get("ada")},
                url=samples[0].get("url"), date=samples[0].get("issue_date"),
                value_eur=r["total"]))
        if surety and surety.get("guarantee_eur"):
            links.append(_link(
                "surety", f"Εγγύηση ~€{float(surety['guarantee_eur']):,.0f}",
                refs={"afm": afm}, value_eur=surety.get("guarantee_eur")))
        if fin:
            inc = (fin.get("statements") or {}).get("income") or {}
            links.append(_link(
                "financials", f"Χρήση {fin.get('year')}"
                              + (f" · Κύκλος εργασιών "
                                 f"€{float(inc['revenue']):,.0f}"
                                 if inc.get("revenue") else ""),
                refs={"afm": afm}, url=fin.get("source_url"),
                date=fin.get("extracted_at")))
        gaps: list[dict[str, Any]] = []
        if not samples:
            gaps.append({"after": "company", "expected": "awards",
                         "note": "Χωρίς αναθέσεις στο παράθυρο"})
        chains.append({
            "id": "comp:" + afm,
            "kind": "company",
            "title": name,
            "links": links,
            "gaps": gaps,
            "value_eur": round(float(r["total"] or 0), 2) or None,
            "last_date": r.get("last") or (comp or {}).get("last_seen"),
            "confidence": 1.0,
            "method": "afm",
        })
    return chains


# ── Φ2: ΤΟ νόημα ─────────────────────────────────────────────────────────────

async def top_meaning(db: Any, *, runners: int = 3,
                      profile: dict[str, Any] | None = None
                      ) -> dict[str, Any]:
    """Το «1 in a billion»: top scored chain + runners + μεθοδολογία."""
    chains = await project_chains(db) + await company_chains(db)
    if profile:
        from backend.core.investsense.relevance import attach_relevance

        attach_relevance(chains, profile)
    scored = score_chains(chains)
    if not scored:
        return {"meaning": None,
                "reason": "Δεν υπάρχουν αλυσίδες με exact keys ακόμα.",
                "disclaimer": DISCLAIMER}
    top = scored[0]
    top["flow"] = chain_to_mermaid(top)
    return {
        "meaning": top,
        "runners_up": scored[1:1 + runners],
        "total_chains": len(scored),
        "method": ("score = 0.45×value(λογαριθμικό) + 0.30×πληρότητα αλυσίδας "
                   "+ 0.25×φρεσκάδα — deterministic, χωρίς LLM"),
        "disclaimer": DISCLAIMER,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


# ── Φ3: ΤΟ ΜΑΤΙ ΜΙΛΑΕΙ (Telegram — μηχανισμός, manual trigger) ────────────────

def _format_meaning(meaning: dict[str, Any]) -> str:
    lines = [f"👁️ 1 in a billion — {meaning.get('title')}"]
    for lk in meaning.get("links") or []:
        icon = {"funding_signal": "💰", "project": "🏗", "tender": "📢",
                "company": "🏢", "awards": "🏛", "surety": "🛡",
                "financials": "📊"}.get(lk.get("type"), "•")
        extra = ""
        if lk.get("value_eur"):
            extra = f" · €{float(lk['value_eur']):,.0f}"
        lines.append(f"{icon} {str(lk.get('label'))[:90]}{extra}")
    for gap in meaning.get("gaps") or []:
        lines.append(f"⏳ {gap.get('note')}")
    if meaning.get("reasons"):
        lines.append("» " + " · ".join(meaning["reasons"]))
    lines.append(f"score {meaning.get('score')} · exact-key evidence · "
                 "InvestSense (ΜΗΝ το προωθήσεις ως σύσταση)")
    return "\n".join(lines)


async def push_top_meaning(db: Any) -> dict[str, Any]:
    """Στέλνει το σημερινό top meaning στο Telegram (manual trigger)."""
    result = await top_meaning(db)
    meaning = result.get("meaning")
    if not meaning:
        return {"sent": False, "reason": result.get("reason")}
    try:
        from backend.config import get_settings
        from backend.core.notifications.service import _send_telegram

        s = get_settings()
        if not (s.telegram_bot_token and s.telegram_chat_id):
            return {"sent": False, "reason": "Telegram μη ρυθμισμένο."}
        ok = await _send_telegram(s.telegram_bot_token, s.telegram_chat_id,
                                  _format_meaning(meaning))
        return {"sent": bool(ok), "meaning_id": meaning.get("id")}
    except Exception as exc:  # noqa: BLE001 — ποτέ δεν σπάει
        return {"sent": False, "reason": str(exc)[:200]}


# ── FLOWCHART: το νόημα σε εικόνα (deterministic mermaid) ────────────────────

_ICONS = {"funding_signal": "💰", "project": "🏗", "tender": "📢",
          "company": "🏢", "awards": "🏛", "surety": "🛡",
          "financials": "📊"}


def chain_to_mermaid(chain: dict[str, Any]) -> str:
    """Deterministic flowchart της αλυσίδας — ΤΟ ΝΟΗΜΑ ΣΕ ΕΙΚΟΝΑ.

    Συμπαγείς κρίκοι, διακεκομμένα = εκκρεμότητες/υποψήφιοι (ΠΟΤΕ βεβαιότητες),
    χρυσό highlight όταν υπάρχει «ΓΙΑ ΣΕΝΑ» hit (πελάτης στην αλυσίδα).
    """
    def esc(s: Any) -> str:
        return (str(s or "").replace('"', "'").replace("\n", " ")[:70])

    lines = ["flowchart LR"]
    prev = None
    for i, lk in enumerate(chain.get("links") or []):
        nid = f"n{i}"
        val = ""
        if lk.get("value_eur"):
            val = f"<br/>€{float(lk['value_eur']):,.0f}"
        label = f"{_ICONS.get(lk.get('type'), '•')} {esc(lk.get('label'))}{val}"
        lines.append(f'  {nid}["{label}"]')
        if prev is not None:
            arrow = "==>" if i <= 1 else "-->"
            lines.append(f"  {prev} {arrow} {nid}")
        prev = nid
    if prev is None:
        return "flowchart LR\n  empty[\"(κενή αλυσίδα)\"]"
    gi = 0
    for g in chain.get("gaps") or []:
        lines.append(f'  gap{gi}["⏳ {esc(g.get("note"))}"]')
        lines.append(f"  {prev} -.-> gap{gi}")
        gi += 1
    for ci, c in enumerate((chain.get("candidates") or [])[:4]):
        lines.append(
            f'  cand{ci}["🏢 {esc(c.get("name"))} · {c.get("n")} αναθ."]')
        lines.append(f"  {prev} -.-> cand{ci}")
    hits = ((chain.get("relevance") or {}).get("hits")) or []
    hot = [h for h in hits if h.get("type") in ("client", "client_name")]
    if hot:
        lines.append("  classDef hot fill:#fef3c7,stroke:#d97706,stroke-width:2px;")
        lines.append(f"  class n0,n1,{prev} hot;")
    return "\n".join(lines)


# ── Κάλχας: αφηγητής ΜΙΑΣ αλυσίδας (1 κλήση, cached, facts-only) ──────────────

_NARRATE_SYSTEM = """Είσαι ο Κάλχας, ο AI analyst του InvestSense. Σου δίνεται ΜΙΑ αλυσίδα από exact-key συνδέσεις δεδομένων (χρηματοδότηση → έργο → διαγωνισμός → εταιρείες) ή εταιρική αλυσίδα (εταιρεία → αναθέσεις → εγγυήσεις → οικονομικά). Γράψε 3-4 ΣΤΕΓΝΕΣ προτάσεις: 1) τι δείχνει η αλυσίδα (η διαδρομή, με τα βασικά ποσά), 2) γιατί αξίζει προσοχή (και αν υπάρχει «ΓΙΑ ΣΕΝΑ» hit, βάλ' το μπροστά), 3) τι εκκρεμεί ή ποιοι είναι οι υποψήφιοι — με τη ρητή σήμανση «υποψήφιοι βάσει ιστορικού, όχι βεβαιότητα», 4) ΜΙΑ επόμενη ενέργεια. ΚΑΝΟΝΕΣ: ΜΟΝΟ από τα δεδομένα — ΠΟΤΕ επινόηση ποσών/ονομάτων. Στεγνό, επαγγελματικό ύφος."""


async def narrate_chain_llm(chain: dict[str, Any]) -> dict[str, Any]:
    """🤖 Αφήγηση 1 αλυσίδας + flowchart — cached ανά chain/score."""
    import asyncio as _asyncio

    from backend.core.ttl_cache import ttl_get, ttl_set

    ck = f"narrate:{chain.get('id')}:{chain.get('score')}"
    cached = ttl_get(ck)
    if cached is not None:
        return cached

    facts = [f"ΑΛΥΣΙΔΑ [{chain.get('kind')}]: {chain.get('title')} "
             f"(score {chain.get('score')})"]
    for lk in chain.get("links") or []:
        extra = f" · €{float(lk['value_eur']):,.0f}" if lk.get("value_eur") else ""
        refs = ", ".join(f"{k}={v}" for k, v in (lk.get("refs") or {}).items())
        facts.append(f"- {lk.get('type')}: {lk.get('label')}{extra}"
                     + (f" [{refs}]" if refs else "")
                     + (f" · {lk.get('date')}" if lk.get("date") else ""))
    for g in chain.get("gaps") or []:
        facts.append(f"- ΕΚΚΡΕΜΕΙ ({g.get('expected')}): {g.get('note')}")
    for c in chain.get("candidates") or []:
        facts.append(f"- ΥΠΟΨΗΦΙΟΣ (βάσει {c.get('basis')}): {c.get('name')} "
                     f"— {c.get('n')} αναθέσεις, €{float(c.get('total_eur') or 0):,.0f}")
    rel = chain.get("relevance") or {}
    if rel.get("reasons"):
        facts.append("ΓΙΑ ΣΕΝΑ: " + " · ".join(rel["reasons"]))

    flow = chain_to_mermaid(chain)
    try:
        from backend.config import get_settings
        from backend.core.ai.llm_client import NO_THINKING, get_llm_client

        client = get_llm_client()
        resp = await _asyncio.wait_for(
            client.chat.completions.create(
                model=get_settings().llm_model_flash,
                messages=[{"role": "system", "content": _NARRATE_SYSTEM},
                          {"role": "user", "content": "\n".join(facts)}],
                temperature=0.3, max_tokens=420, extra_body=NO_THINKING),
            timeout=60.0)
        text = (resp.choices[0].message.content or "").strip()
        out = {
            "chain_id": chain.get("id"),
            "title": chain.get("title"),
            "narration_md": text or None,
            "flow": flow,
            "code": flow,
            "render": "flow",
            "score": chain.get("score"),
            "disclaimer": ("Αφήγηση από exact-key δεδομένα — οι υποψήφιοι "
                           "είναι βάσει ιστορικού, όχι βεβαιότητα."),
        }
        ttl_set(ck, out, 6 * 3600.0)
        return out
    except Exception:  # noqa: BLE001 — ΠΟΤΕ δεν σπάει
        return {"chain_id": chain.get("id"), "title": chain.get("title"),
                "narration_md": None, "flow": flow, "code": flow,
                "render": "flow",
                "reason": "Προσωρινά μη διαθέσιμο — το flowchart είναι έτοιμο."}
