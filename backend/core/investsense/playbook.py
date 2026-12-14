"""Opportunity Playbook — Battlecard (competitors, σχήματα, τιμές) από τα
υπάρχοντα δεδομένα (ΚΗΜΔΗΣ + γράφος + price intel). Καμία εικασία: κάθε
νούμερο φέρει πηγή/ΑΔΑΜ ή n.
"""
from __future__ import annotations

from datetime import datetime, timezone
from statistics import median
from typing import Any

from bson import ObjectId


async def build_battlecard(db: Any, tender_id: str | ObjectId) -> dict[str, Any]:
    """Battlecard για έναν διαγωνισμό."""
    if not ObjectId.is_valid(str(tender_id)):
        raise ValueError("invalid tender id")
    tid = ObjectId(str(tender_id))
    t = await db["tenders"].find_one({"_id": tid})
    if not t:
        raise LookupError("tender not found")
    cpvs = [str(c) for c in (t.get("cpv_codes") or []) if c]
    cpv6 = sorted({c.split("-")[0][:6] for c in cpvs if c})
    authority = str(t.get("authority_name") or "").strip()
    title = str(t.get("title") or "")[:180]
    value = t.get("estimated_value_eur")

    card: dict[str, Any] = {
        "tender": {
            "id": str(tid),
            "title": title,
            "authority": authority,
            "value_eur": value,
            "deadline": (t.get("deadline").isoformat()
                         if hasattr(t.get("deadline"), "isoformat")
                         else t.get("deadline")),
            "cpv": cpv6[:6],
            "source": t.get("source"),
            "source_id": t.get("source_id"),
        },
        "competitors": [],
        "schemes": [],
        "prices": {},
        "winning_patterns": [],
        "notes": [],
    }

    # 1) Ανταγωνιστές: ανάδοχοι σε συμβάσεις στον ίδιο φορέα ή CPV οικογένεια
    q_or: list[dict] = []
    if authority:
        q_or.append({"organization_name": {
            "$regex": authority[:60].replace(".", "\\."), "$options": "i"}})
    for c in cpv6:
        q_or.append({"objects.cpvs": {"$regex": f"^{c}"}})
    if q_or:
        pipeline = [
            {"$match": {"$or": q_or}},
            {"$unwind": "$contractors"},
            {"$match": {"contractors.name": {"$nin": [None, ""]}}},
            {"$group": {
                "_id": {"name": "$contractors.name",
                        "vat": "$contractors.vat_number"},
                "contracts": {"$sum": 1},
                "value": {"$sum": {"$ifNull": [
                    "$total_cost_without_vat", "$contract_budget"]}},
                "last": {"$max": "$contract_signed_date"},
            }},
            {"$sort": {"contracts": -1}}, {"$limit": 12},
        ]
        async for d in db["kimdis_contracts"].aggregate(pipeline):
            card["competitors"].append({
                "name": str((d["_id"] or {}).get("name") or "")[:80],
                "vat": (d["_id"] or {}).get("vat") or "",
                "contracts": d.get("contracts"),
                "value_eur": round(float(d.get("value") or 0), 2),
                "last_contract": (d.get("last").isoformat()
                                  if hasattr(d.get("last"), "isoformat")
                                  else d.get("last")),
            })

    # 2) Σχήματα: συνεργασίες από τον γράφο (PARTNERED_WITH / CO_BID_WITH)
    try:
        big = [c["name"] for c in card["competitors"][:6] if c.get("name")]
        if big:
            edges = await db["market_graph_edges"].find(
                {"relation": {"$in": ["PARTNERED_WITH", "CO_BID_WITH"]}},
                {"src_name": 1, "dst_name": 1, "relation": 1,
                 "weight": 1, "_id": 0}).limit(5000).to_list(5000)
            seen: set = set()
            for e in edges:
                a = str(e.get("src_name") or "")
                b = str(e.get("dst_name") or "")
                for n in big:
                    other = b if n.lower() in a.lower() else (
                        a if n.lower() in b.lower() else "")
                    if not other:
                        continue
                    key = tuple(sorted([n, other]))
                    if key in seen:
                        continue
                    seen.add(key)
                    card["schemes"].append({
                        "company": n,
                        "partner": other,
                        "relation": e.get("relation"),
                        "weight": e.get("weight"),
                    })
            card["schemes"] = card["schemes"][:12]
    except Exception:  # noqa: BLE001
        card["notes"].append("Ο γράφος συνεργασιών δεν ήταν διαθέσιμος.")

    # 3) Τιμές αναφοράς για το CPV (από συμβάσεις)
    try:
        prices: list[float] = []
        qp: dict = {}
        if cpv6:
            qp["objects.cpvs"] = {"$regex": f"^{cpv6[0]}"}
        async for d in db["kimdis_contracts"].find(
                qp, {"total_cost_without_vat": 1,
                     "total_cost_with_vat": 1}).limit(500):
            v = d.get("total_cost_without_vat") or d.get("total_cost_with_vat")
            if isinstance(v, (int, float)) and v > 0:
                prices.append(float(v))
        if prices:
            prices.sort()
            card["prices"] = {
                "n": len(prices),
                "median_eur": round(median(prices), 2),
                "p25_eur": round(prices[int(len(prices) * 0.25)], 2),
                "p75_eur": round(prices[int(len(prices) * 0.75)], 2),
                "cpv": cpv6[0] if cpv6 else None,
                "source": "ΚΗΜΔΗΣ συμβάσεις",
            }
    except Exception:  # noqa: BLE001
        card["notes"].append("Οι τιμές CPV δεν ήταν διαθέσιμες.")

    # 4) Winning patterns: ποιοι κέρδισαν τον ίδιο φορέα (awards)
    if authority:
        try:
            async for a in db["awards"].find(
                    {"authority_name": {"$regex": authority[:50],
                                        "$options": "i"}},
                    {"contractor_name": 1, "award_date": 1, "amount_eur": 1,
                     "_id": 0}).sort("award_date", -1).limit(10):
                card["winning_patterns"].append({
                    "winner": a.get("contractor_name"),
                    "date": (a.get("award_date").isoformat()
                             if hasattr(a.get("award_date"), "isoformat")
                             else a.get("award_date")),
                    "amount_eur": a.get("amount_eur"),
                })
        except Exception:  # noqa: BLE001
            pass

    card["notes"].append(
        "Όλα τα μεγέθη είναι δημόσια (ΚΗΜΔΗΣ/γράφος) — δεν αποτελούν εικασία.")
    return card


def _fold_gr(value: Any) -> str:
    import re
    import unicodedata

    s = unicodedata.normalize("NFD", str(value or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    return re.sub(r"\s+", " ", s).strip()


def _price_analysis(won: bool, our: Any, winner: Any) -> dict[str, Any]:
    try:
        our_f = float(our) if our is not None else None
        win_f = float(winner) if winner is not None else None
    except (TypeError, ValueError):
        our_f = win_f = None
    gap_eur = None
    gap_pct = None
    if our_f is not None and win_f is not None and win_f > 0:
        gap_eur = round(our_f - win_f, 2)
        gap_pct = round((our_f - win_f) / win_f * 100, 1)
    note = ""
    if our_f is None or win_f is None:
        note = ("Δεν δηλώθηκαν και οι δύο τιμές — τα μαθήματα τιμής "
                "είναι περιορισμένα.")
    elif won:
        note = "Κερδίσαμε στη δηλωμένη τιμή."
    elif gap_pct is not None and gap_pct > 0:
        note = (f"Χάσαμε με προσφορά {gap_pct:.1f}% ακριβότερη από τον "
                "νικητή.")
    elif gap_pct is not None:
        note = (f"Χάσαμε παρότι φθηνότεροι κατά {abs(gap_pct):.1f}% — "
                "ελέγξε μη τιμολογιακούς λόγους.")
    return {
        "won": won,
        "our_price_eur": our_f,
        "winner_price_eur": win_f,
        "gap_eur": gap_eur,
        "gap_pct": gap_pct,
        "note": note,
    }


def _gate_verdict(decision: Any, confidence: Any, won: bool) -> dict[str, Any]:
    d = str(decision or "").strip()
    if not d:
        return {"decision": None, "confidence": None, "correct": None,
                "label": "Δεν υπάρχει AI verdict για αυτό το match."}
    supported = d in ("compatible", "possible_equivalent")
    correct = supported if won else (not supported)
    try:
        conf = float(confidence) if confidence is not None else None
    except (TypeError, ValueError):
        conf = None
    if won and supported:
        label = "Το AI gate υποστήριξε συμμετοχή και κερδίσαμε."
    elif won and not supported:
        label = "Το AI gate είχε κρίνει incompatible — χάσαμε ευκαιρία (false negative)."
    elif not won and not supported:
        label = "Το AI gate είχε κρίνει incompatible και χάσαμε — σωστή προειδοποίηση."
    else:
        label = "Το AI gate υποστήριξε συμμετοχή αλλά χάσαμε (false positive)."
    return {"decision": d, "confidence": conf, "correct": correct,
            "label": label}


def _thumbs_summary(events: list[dict[str, Any]],
                    final_status: str | None) -> dict[str, Any]:
    timeline = []
    interested = dismissed = 0
    for e in events[-10:]:
        prev = e.get("prev_status")
        new = e.get("new_status")
        if new == "interested":
            interested += 1
        elif new == "dismissed":
            dismissed += 1
        timeline.append({
            "prev": prev,
            "new": new,
            "at": _iso(e.get("created_at")),
        })
    verdict = "Δεν υπάρχει ιστορικό thumbs."
    if final_status == "won":
        verdict = ("Το ενδιαφέρον επιβεβαιώθηκε." if interested
                   else "Κερδίσαμε χωρίς προηγούμενο thumbs up.")
    elif final_status == "lost":
        verdict = ("Η απόρριψη επιβεβαιώθηκε." if dismissed
                   else "Χάσαμε — το thumbs up δεν επιβεβαιώθηκε.")
    return {
        "interested": interested,
        "dismissed": dismissed,
        "timeline": timeline,
        "verdict": verdict,
    }


def _aggregate_lessons(scope_label: str, agg: dict[str, Any]) -> list[str]:
    n = int(agg.get("n") or 0)
    wins = int(agg.get("wins") or 0)
    lines: list[str] = []
    if n == 0:
        return [f"{scope_label}: δεν υπάρχουν δικά σου αποτελέσματα."]
    if n < 3:
        lines.append(f"{scope_label}: n={n} — μικρό δείγμα, χωρίς ασφαλές "
                     "συμπέρασμα.")
    else:
        wr = (wins / n * 100) if n else 0
        lines.append(f"{scope_label}: {wins}/{n} νίκες ({wr:.0f}%).")
    gap = agg.get("median_loss_gap_pct")
    if gap is not None:
        lines.append(f"{scope_label}: οι ήττες είναι κατά median "
                     f"{gap:.1f}% ακριβότερες από τον νικητή.")
    gate_n = int(agg.get("gate_n") or 0)
    gate_acc = agg.get("gate_accuracy")
    if gate_n >= 3 and gate_acc is not None:
        lines.append(f"{scope_label}: το AI gate είχε ακρίβεια "
                     f"{gate_acc * 100:.0f}% σε {gate_n} αποτελέσματα.")
    return lines


async def _aggregate_outcomes(db: Any, user_id: Any, *, cpv6: str | None,
                              authority: str) -> dict[str, Any]:
    docs = await db["bid_outcomes"].find(
        {"user_id": user_id, "demo": {"$ne": True}}).sort(
        "submitted_at", -1).limit(500).to_list(None)
    auth_f = _fold_gr(authority)

    def _subset(match_cpv: bool) -> list[dict[str, Any]]:
        out = []
        for d in docs:
            if match_cpv:
                if cpv6 and str(d.get("cpv6") or "") == cpv6:
                    out.append(d)
            elif auth_f and auth_f in _fold_gr(d.get("authority_name")):
                out.append(d)
        return out

    async def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        wins = sum(1 for d in rows if d.get("won"))
        gaps = []
        for d in rows:
            if d.get("won"):
                continue
            a, b = d.get("our_price"), d.get("winner_price")
            if a is None or b is None:
                continue
            try:
                a_f, b_f = float(a), float(b)
            except (TypeError, ValueError):
                continue
            if b_f > 0:
                gaps.append((a_f - b_f) / b_f * 100)
        match_ids = [d.get("match_id") for d in rows if d.get("match_id")]
        gate_n = 0
        gate_ok = 0
        if match_ids:
            async for m in db["matches"].find(
                    {"_id": {"$in": match_ids}, "user_id": user_id},
                    {"ai_gate_decision": 1, "_id": 1}):
                dec = str(m.get("ai_gate_decision") or "")
                if not dec:
                    continue
                outcome = next((d for d in rows
                                if d.get("match_id") == m["_id"]), None)
                if not outcome:
                    continue
                supported = dec in ("compatible", "possible_equivalent")
                won = bool(outcome.get("won"))
                gate_n += 1
                if supported == won:
                    gate_ok += 1
        return {
            "n": n,
            "wins": wins,
            "win_rate": round(wins / n, 3) if n else None,
            "median_loss_gap_pct": round(median(gaps), 1) if gaps else None,
            "gate_n": gate_n,
            "gate_accuracy": round(gate_ok / gate_n, 3) if gate_n else None,
        }

    cpv_stats = await _stats(_subset(True)) if cpv6 else {"n": 0}
    auth_stats = await _stats(_subset(False)) if auth_f else {"n": 0}
    cpv_stats["lessons"] = _aggregate_lessons(
        f"CPV {cpv6}" if cpv6 else "CPV", cpv_stats)
    auth_stats["lessons"] = _aggregate_lessons(
        f"Φορέας {authority[:60]}" if authority else "Φορέας", auth_stats)
    return {"cpv": cpv_stats, "authority": auth_stats}


async def build_post_mortem(db: Any, tender_id: str | ObjectId,
                            user_id: Any) -> dict[str, Any]:
    """Post-mortem πάνω σε ΥΠΑΡΧΟΝΤΑ δεδομένα: bid_outcomes + matches +
    match_feedback_events. Δεν δημιουργεί νέο store/μοντέλο.
    """
    if not ObjectId.is_valid(str(tender_id)):
        raise ValueError("invalid tender id")
    tid = ObjectId(str(tender_id))
    t = await db["tenders"].find_one({"_id": tid})
    if not t:
        raise LookupError("tender not found")

    match = await db["matches"].find_one(
        {"user_id": user_id, "tender_id": tid},
        sort=[("user_feedback_at", -1), ("matched_at", -1)],
    )
    if not match:
        return {
            "available": False,
            "tender_id": str(tid),
            "summary_gr": "Δεν υπάρχει match σου για αυτόν τον διαγωνισμό.",
            "next_step": "Άνοιξε το /matches και καταχώρισε αποτέλεσμα.",
            "lessons": [], "sources": [],
        }

    outcome = await db["bid_outcomes"].find_one(
        {"user_id": user_id, "tender_id": tid,
         "demo": {"$ne": True}})
    if not outcome:
        outcome = await db["bid_outcomes"].find_one(
            {"user_id": user_id, "match_id": match["_id"],
             "demo": {"$ne": True}})

    status = str(match.get("user_status") or "")
    if not outcome and status not in ("won", "lost"):
        return {
            "available": False,
            "tender_id": str(tid),
            "summary_gr": ("Δεν έχει καταχωρηθεί αποτέλεσμα (won/lost) "
                           "για αυτόν τον διαγωνισμό."),
            "next_step": ("Άνοιξε το /matches → «📊 Αποτέλεσμα» για να "
                          "καταχωρήσεις won/lost και τιμές."),
            "lessons": [], "sources": [],
        }

    won = bool(outcome.get("won")) if outcome else status == "won"
    our = (outcome or {}).get("our_price")
    winner = (outcome or {}).get("winner_price")
    price = _price_analysis(won, our, winner)
    gate = _gate_verdict(match.get("ai_gate_decision"),
                         match.get("ai_gate_confidence"), won)

    events = await db["match_feedback_events"].find(
        {"user_id": user_id, "match_id": match["_id"]},
    ).sort("created_at", 1).to_list(50)
    thumbs = _thumbs_summary(events, status or None)

    cpv6 = str((outcome or {}).get("cpv6") or "")
    if not cpv6:
        for code in t.get("cpv_codes") or []:
            digits = "".join(ch for ch in str(code) if ch.isdigit())
            if len(digits) >= 6:
                cpv6 = digits[:6]
                break
    authority = str((outcome or {}).get("authority_name")
                    or t.get("authority_name") or "")

    agg = await _aggregate_outcomes(
        db, user_id, cpv6=cpv6 or None, authority=authority)

    lessons: list[str] = []
    if price["gap_pct"] is not None and not won:
        if price["gap_pct"] > 0:
            lessons.append(
                f"Τιμή: ήσουν {price['gap_pct']:.1f}% ακριβότερος από τον "
                f"νικητή — στόχος έκπτωσης ≥{price['gap_pct']:.0f}% ή "
                "διαφοροποίηση αξίας.")
        else:
            lessons.append(
                f"Τιμή: ήσουν {abs(price['gap_pct']):.1f}% φθηνότερος και "
                "έχασες — κοίτα τεχνική επάρκεια/εμπειρία, όχι μόνο τιμή.")
    elif price["gap_pct"] is not None and won:
        lessons.append("Τιμή: κερδίσαμε στη δηλωμένη τιμή — κράτα το "
                       "price positioning ως baseline.")
    else:
        lessons.append("Τιμή: λείπουν our_price/winner_price — συμπλήρωσέ "
                       "τα για ακριβέστερα μαθήματα.")
    lessons.append("AI gate: " + gate["label"])
    lessons.append("Thumbs: " + thumbs["verdict"])
    lessons.extend(agg["cpv"].get("lessons") or [])
    lessons.extend(agg["authority"].get("lessons") or [])

    sources = [
        {"view": "bid_outcomes", "n": 1 if outcome else 0},
        {"view": "matches", "n": 1},
        {"view": "match_feedback_events", "n": len(events)},
        {"view": "bid_outcomes (aggregate)", "n": agg["cpv"].get("n", 0)},
    ]
    return {
        "available": True,
        "tender_id": str(tid),
        "outcome": {
            **price,
            "source": "bid_outcomes" if outcome else "match_status",
            "final_status": status or None,
        },
        "ai_gate": gate,
        "thumbs": thumbs,
        "cpv6": cpv6 or None,
        "authority": authority or None,
        "lessons": lessons,
        "aggregates": agg,
        "sources": sources,
        "disclaimer": ("Διαβάζει τα ΥΠΑΡΧΟΝΤΑ won/lost (bid_outcomes) και "
                       "thumbs (match_feedback_events). Τα ίδια δεδομένα "
                       "τροφοδοτούν ήδη το AI gate (few-shot) και το "
                       "category benchmark — δεν δημιουργείται νέο μοντέλο."),
    }


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _check(cid: str, label: str, status: str, detail: str,
           items: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": cid,
        "label": label,
        "status": status,  # pass | warn | fail
        "detail": detail,
        "items": (items or [])[:12],
    }


async def _report(tid: ObjectId, kind: str, user_id: Any) -> dict[str, Any] | None:
    from backend.db.repositories import agent_report_repo

    try:
        return await agent_report_repo.get_report(tid, kind, user_id)
    except Exception:  # noqa: BLE001
        return None


def _deadline_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


async def build_proposal_qa(db: Any, tender_id: str | ObjectId,
                            user_id: Any) -> dict[str, Any]:
    """Deterministic QA του Draft Package — χωρίς LLM, χωρίς εικασίες.

    Ελέγχει: package status, απαιτούμενα δικαιολογητικά, compliance gaps,
    coverage, evidence, sections, pricing, προθεσμία, product KB.
    """
    if not ObjectId.is_valid(str(tender_id)):
        raise ValueError("invalid tender id")
    tid = ObjectId(str(tender_id))
    t = await db["tenders"].find_one({"_id": tid})
    if not t:
        raise LookupError("tender not found")

    package = await _report(tid, "draft_package", user_id)
    if not package or package.get("status") != "completed":
        return {
            "available": False,
            "tender_id": str(tid),
            "status": "unavailable",
            "score": None,
            "summary_gr": ("Δεν έχει δημιουργηθεί ολοκληρωμένο Draft Package "
                           "για αυτόν τον διαγωνισμό."),
            "next_step": ("Άνοιξε το tab «Draft Package» και πάτησε "
                          "«Δημιουργία» — μετά ξανατρέξε τον QA έλεγχο."),
            "checks": [], "blockers": [], "warnings": [], "sources": [],
        }

    compliance = await _report(tid, "compliance_matrix", user_id)
    analyzer = (await _report(tid, "tender_analyzer", user_id)
                or await _report(tid, "tender_analyzer", None))
    pricing = (await _report(tid, "price_intelligence", user_id)
               or await _report(tid, "price_intelligence", None))

    p = package.get("payload") or {}
    c = (compliance or {}).get("payload") or {}
    a = (analyzer or {}).get("payload") or {}
    pr = (pricing or {}).get("payload") or {}
    checks: list[dict[str, Any]] = []

    # 1) Package status
    ps = str(p.get("package_status") or "needs_review")
    ps_status = ("fail" if ps == "blocked"
                 else ("warn" if ps == "needs_work" else "pass"))
    ps_detail = {
        "blocked": "Το πακέτο είναι blocked — λείπουν απαιτήσεις.",
        "needs_work": "Το πακέτο χρειάζεται δουλειά πριν την υποβολή.",
        "ready": "Το πακέτο είναι έτοιμο.",
    }.get(ps, f"Κατάσταση: {ps}")
    checks.append(_check("package_status", "Κατάσταση Draft Package",
                         ps_status, ps_detail))

    # 2) Απαιτούμενα δικαιολογητικά
    checklist = p.get("checklist") or []
    required = [x for x in checklist if x.get("required") is not False]
    missing = [x for x in required if x.get("have_it") is False]
    unknown = [x for x in required if x.get("have_it") is None]
    doc_items = [str(x.get("label") or "-")
                 + (f" — {x['notes']}" if x.get("notes") else "")
                 for x in (missing + unknown)]
    doc_status = "fail" if missing else ("warn" if unknown else "pass")
    checks.append(_check(
        "required_docs", "Απαιτούμενα δικαιολογητικά", doc_status,
        f"{len(required)} απαιτούμενα · {len(missing)} λείπουν · "
        f"{len(unknown)} χωρίς ένδειξη", doc_items))

    # 3) Compliance: missing / needs review
    rows = c.get("rows") or []
    missing_rows = [r for r in rows if str(r.get("status")) == "missing"]
    review_rows = [r for r in rows
                   if str(r.get("status")) in ("needs_review", "partial")]
    missing_count = int(c.get("requirements_missing")
                        if c.get("requirements_missing") is not None
                        else len(missing_rows))
    review_count = int(c.get("requirements_needing_review")
                       if c.get("requirements_needing_review") is not None
                       else len(review_rows))
    miss_items = [
        f"{r.get('requirement')} — {r.get('gap') or r.get('action') or 'χωρίς ενέργεια'}"
        for r in missing_rows
    ]
    checks.append(_check(
        "compliance_missing", "Απαιτήσεις χωρίς κάλυψη",
        "fail" if missing_count > 0 else "pass",
        f"{missing_count} από {len(rows)} απαιτήσεις", miss_items))
    review_items = [f"{r.get('requirement')} — {r.get('gap') or r.get('action') or ''}"
                    for r in review_rows]
    checks.append(_check(
        "compliance_review", "Απαιτήσεις προς έλεγχο",
        "warn" if review_count > 0 else "pass",
        f"{review_count} απαιτήσεις χρειάζονται έλεγχο", review_items))

    # 4) Coverage
    cov = float(p.get("coverage_score")
                or c.get("coverage_score") or 0)
    cov_status = "fail" if cov < 0.4 else ("warn" if cov < 0.7 else "pass")
    checks.append(_check(
        "coverage", "Coverage συμμόρφωσης", cov_status,
        f"{cov * 100:.0f}% τεκμηριωμένη κάλυψη"))

    # 5) Evidence
    refs = p.get("evidence_refs") or []
    rows_with_ev = sum(1 for r in rows if r.get("evidence"))
    checks.append(_check(
        "evidence", "Παράρτημα τεκμηρίωσης",
        "pass" if refs else "warn",
        f"{len(refs)} evidence quotes · {rows_with_ev}/{len(rows)} "
        "απαιτήσεις με evidence"))

    # 6) Sections
    required_sections = {
        "executive_brief": "Σύνοψη φακέλου",
        "product_proposal": "Προτεινόμενα προϊόντα",
        "compliance_sheet": "Φύλλο συμμόρφωσης",
        "evidence_annex": "Παράρτημα τεκμηρίωσης",
        "gaps_actions": "Κενά και ενέργειες",
    }
    present = {str(s.get("key")) for s in (p.get("sections") or [])}
    missing_sec = [label for key, label in required_sections.items()
                   if key not in present]
    checks.append(_check(
        "sections", "Πληρότητα ενοτήτων",
        "fail" if missing_sec else "pass",
        ("Λείπουν: " + ", ".join(missing_sec)) if missing_sec
        else "Όλες οι βασικές ενότητες υπάρχουν", missing_sec))

    # 7) Pricing
    total = pr.get("suggested_total_bid_eur")
    pricing_ok = bool(pricing and pricing.get("status") == "completed")
    if not pricing_ok:
        pricing_status, pricing_detail = ("warn",
            "Δεν υπάρχει Price Intelligence — η οικονομική προσφορά "
            "δεν έχει ελεγχθεί.")
    elif total is None:
        pricing_status, pricing_detail = ("warn",
            "Υπάρχει ανάλυση τιμής αλλά όχι προτεινόμενη συνολική προσφορά.")
    else:
        disc = pr.get("suggested_discount_pct")
        pricing_status = "pass"
        pricing_detail = (f"Προτεινόμενη προσφορά €{float(total):,.2f}"
                          + (f" · έκπτωση {disc}%" if disc is not None else ""))
    checks.append(_check("pricing", "Οικονομική προσφορά",
                         pricing_status, pricing_detail))

    # 8) Gaps
    gaps = p.get("gaps") or c.get("gaps") or []
    high = [g for g in gaps
            if str(g.get("severity") or "").lower() in ("critical", "high", "blocker")]
    gap_items = [f"{g.get('severity') or 'warning'}: {g.get('description') or '-'}"
                 + (f" → {g['mitigation']}" if g.get("mitigation") else "")
                 for g in gaps]
    checks.append(_check(
        "gaps", "Κενά / κίνδυνοι",
        "fail" if high else ("warn" if gaps else "pass"),
        f"{len(gaps)} κενά · {len(high)} υψηλής σοβαρότητας", gap_items))

    # 9) Deadline
    dl = _deadline_dt(t.get("deadline"))
    if dl is None:
        dl_status, dl_detail = "warn", "Δεν υπάρχει καταχωρημένη προθεσμία."
    else:
        days = (dl - datetime.now(timezone.utc)).total_seconds() / 86400
        if days < 0:
            dl_status, dl_detail = "fail", "Η προθεσμία έχει παρέλθει."
        elif days < 3:
            dl_status = "warn"
            dl_detail = f"Απομένουν {days:.1f} ημέρες — στενό περιθώριο."
        else:
            dl_status, dl_detail = "pass", f"Απομένουν {int(days)} ημέρες."
    checks.append(_check("deadline", "Προθεσμία", dl_status, dl_detail))

    # 10) Product KB coverage
    pc = c.get("product_coverage") or []
    low = [x for x in pc
           if float(x.get("knowledge_completeness") or 0) < 0.6]
    if not pc:
        kb_status, kb_detail = "warn", "Δεν υπάρχουν matched προϊόντα με KB."
    elif low:
        kb_status = "warn"
        kb_detail = f"{len(low)}/{len(pc)} προϊόντα με KB κάλυψη < 60%."
    else:
        kb_status, kb_detail = "pass", f"{len(pc)} προϊόντα με επαρκή KB."
    checks.append(_check("product_kb", "Knowledge Base προϊόντων",
                         kb_status, kb_detail,
                         [str(x.get("sku") or x.get("product_name") or "-")
                          for x in low]))

    # 11) Analyzer documents
    req_docs = a.get("required_documents") or []
    checks.append(_check(
        "analyzer_docs", "Απαιτούμενα έγγραφα Analyzer",
        "pass" if req_docs else "warn",
        (f"{len(req_docs)} έγγραφα από τον Analyzer") if req_docs
        else "Ο Analyzer δεν επέστρεψε απαιτούμενα έγγραφα"))

    score = 100
    for ch in checks:
        if ch["status"] == "fail":
            score -= 20
        elif ch["status"] == "warn":
            score -= 7
    score = max(0, min(100, score))
    blockers = [ch for ch in checks if ch["status"] == "fail"]
    warnings = [ch for ch in checks if ch["status"] == "warn"]
    status = ("blocked" if blockers
              else ("needs_work" if warnings else "ready"))
    passed = sum(1 for ch in checks if ch["status"] == "pass")
    summary = (f"{passed}/{len(checks)} έλεγχοι OK · "
               f"{len(blockers)} blockers · {len(warnings)} warnings.")

    sources: list[dict[str, Any]] = [{
        "view": "draft_package",
        "n": len(p.get("sections") or []),
        "updated_at": _iso(package.get("updated_at")),
    }]
    if compliance:
        sources.append({"view": "compliance_matrix", "n": len(rows),
                        "updated_at": _iso(compliance.get("updated_at"))})
    if analyzer:
        sources.append({"view": "tender_analyzer", "n": len(req_docs),
                        "updated_at": _iso(analyzer.get("updated_at"))})
    if pricing:
        sources.append({"view": "price_intelligence",
                        "n": 1 if total is not None else 0,
                        "updated_at": _iso(pricing.get("updated_at"))})

    return {
        "available": True,
        "tender_id": str(tid),
        "status": status,
        "score": score,
        "summary_gr": summary,
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
        "sources": sources,
        "disclaimer": ("Deterministic έλεγχος πάνω στο Draft Package και το "
                       "Compliance Matrix — δεν αντικαθιστά νομικό έλεγχο."),
    }
