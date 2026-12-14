"""Entity Drawer — τα 4 primitives σε ΕΝΑ endpoint (ΓΙΑ ΟΛΟΥΣ!).

LIVE OBJECT + WHY (lineage/evidence!) + TIMELINE + DECISIONS — ένα drawer
που επαναχρησιμοποιείται παντού (suppliers + advisors + όλοι!).

kind: tender (bid flow!) | company (Company 360!) | project (v2!)
Scope-aware: advisors → org, suppliers → user (ΠΟΤΕ δεν χάνονται!).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from loguru import logger

from backend.db.mongo import get_db
from backend.deps import require_active_license
from backend.models.user import User

router = APIRouter(prefix="/api/drawer", tags=["drawer"])


async def _scope(user: User, request: Request | None = None) -> tuple[Any, Any]:
    if request is not None:
        try:
            from backend.core.tenancy import resolve_org_for_user

            org = await resolve_org_for_user(
                request.headers.get("host", ""), user.id)
            return (org["_id"] if org else None), user.id
        except Exception:  # noqa: BLE001
            pass
    try:
        from backend.db.repositories import organization_repo

        orgs = await organization_repo.list_orgs_for_user(user.id)
        return (orgs[0]["_id"] if orgs else None), user.id
    except Exception:  # noqa: BLE001
        return None, user.id


async def _dark_intel_org(request: Request, user: User) -> Any:
    """Current Host org only when the user is a member."""
    try:
        from backend.core.tenancy import resolve_org_by_host
        from backend.db.repositories.organization_repo import is_member

        org = await resolve_org_by_host(request.headers.get("host"))
        if org is not None and await is_member(org["_id"], user.id):
            return org["_id"]
    except Exception:  # noqa: BLE001
        pass
    return None


async def _decisions_for(db: Any, scope_q: dict, *, subject_id: str = "",
                         limit: int = 10) -> list[dict[str, Any]]:
    q = dict(scope_q)
    if subject_id:
        q["subject.id"] = subject_id
    out = []
    async for d in db["decisions"].find(q).sort("created_at", -1).limit(limit):
        h = d.get("human") or {}
        o = d.get("outcome") or {}
        out.append({
            "code": d.get("code"),
            "ai_recommended": (d.get("ai") or {}).get("recommended"),
            "ai_confidence": (d.get("ai") or {}).get("confidence"),
            "human": h.get("decision"),
            "human_reason": (h.get("reason") or "")[:120],
            "outcome": o.get("status"),
            "at": (d.get("created_at").isoformat()
                   if isinstance(d.get("created_at"), datetime) else None),
            "retrospective": bool(d.get("recorded_retrospectively")),
        })
    return out


_RATIO_KEYS = (
    "gross_margin", "net_margin", "ebitda_margin", "current_ratio",
    "debt_equity", "interest_coverage", "roe", "roa", "net_debt",
    "working_capital", "receivable_days",
)


def _iso_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _as_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _ratio_value(ratios: dict[str, Any], key: str) -> float | None:
    row = ratios.get(key)
    if not isinstance(row, dict):
        return None
    value = row.get("value")
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _financial_payload(doc: dict[str, Any] | None) -> dict[str, Any]:
    if not doc:
        return {
            "available": False,
            "reason": "Δεν υπάρχουν cached οικονομικά για την εταιρεία.",
        }
    statements = doc.get("statements") or {}
    income = statements.get("income") or {}
    balance = statements.get("balance") or {}
    cashflow = statements.get("cashflow") or {}
    ratios = doc.get("ratios") or {}
    extracted = _as_dt(doc.get("extracted_at"))
    age_days = None
    if extracted:
        age_days = max(0, (datetime.now(UTC) - extracted).days)
    source = str(doc.get("source") or "")
    source_label = (
        "FinancialFilings.eu" if source == "financialreports"
        else ("Ideal Holdings Annual Report" if source == "ideal_annual_report_2024"
              else ("Byte Annual Report" if source == "byte_annual_report_2025"
                    else ("ΓΕΜΗ" if source else "")))
    )
    return {
        "available": bool(doc.get("has_financials", True)),
        "company_name": doc.get("company_name"),
        "year": doc.get("year") or statements.get("year"),
        "period": doc.get("period"),
        "scale": doc.get("scale") or statements.get("scale"),
        "auditor": doc.get("auditor") or statements.get("auditor"),
        "source": source,
        "source_label": source_label,
        "provider": doc.get("provider"),
        "as_of": _iso_value(doc.get("as_of")),
        "source_url": doc.get("source_url"),
        "extracted_at": _iso_value(doc.get("extracted_at")),
        "age_days": age_days,
        "stale": bool(age_days is not None and age_days > 450),
        "revenue": income.get("revenue"),
        "gross_profit": income.get("gross_profit"),
        "ebitda": income.get("ebitda"),
        "ebit": income.get("ebit"),
        "net_income": income.get("net_income"),
        "interest_expense": income.get("interest_expense"),
        "total_assets": balance.get("total_assets"),
        "current_assets": balance.get("current_assets"),
        "cash": balance.get("cash"),
        "receivables": balance.get("receivables"),
        "equity": balance.get("equity"),
        "total_debt": balance.get("total_debt"),
        "current_liabilities": balance.get("current_liabilities"),
        "operating_cf": cashflow.get("operating_cf"),
        "capex": cashflow.get("capex"),
        "free_cash_flow": (
            (cashflow.get("operating_cf") or 0) - (cashflow.get("capex") or 0)
            if cashflow.get("operating_cf") is not None
            and cashflow.get("capex") is not None else None
        ),
        "ratios": {key: _ratio_value(ratios, key) for key in _RATIO_KEYS},
        "missing": doc.get("missing") or [],
        "computed": doc.get("computed"),
        "available_ratios": doc.get("available"),
        "reason": doc.get("reason"),
        "disclaimer": doc.get("disclaimer"),
    }


async def _financial_snapshot(
    db: Any, vat: str, *, allow_fetch: bool = False,
) -> dict[str, Any]:
    if not vat:
        return _financial_payload(None)
    doc = await db["invest_financials"].find_one(
        {"afm": vat}, sort=[("extracted_at", -1)])
    if doc is None and allow_fetch:
        try:
            import asyncio as _aio

            from backend.core.investsense.financials import (
                analyze_company_financials,
            )

            listed = await db["market_quotes"].find_one(
                {"afm": vat}, {"ticker": 1})
            if listed:
                doc = await _aio.wait_for(
                    analyze_company_financials(db, vat), 6)
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer financials fetch skipped: {}", exc)
    return _financial_payload(doc)


def _board_payload(company: dict[str, Any] | None) -> dict[str, Any] | None:
    if not company:
        return None
    gemi = company.get("gemi") or {}
    if not gemi:
        return None
    persons = [p for p in (gemi.get("persons") or []) if isinstance(p, dict)]
    board = [p for p in persons if p.get("pct") is None]
    return {
        "found": gemi.get("found"),
        "status": gemi.get("status"),
        "legal_type": gemi.get("legal_type"),
        "ar_gemi": gemi.get("ar_gemi"),
        "city": gemi.get("city"),
        "incorporation_date": gemi.get("incorporation_date"),
        "board": board[:20],
        "persons": persons[:24],
    }


def _compact_hypothesis(doc: dict[str, Any]) -> dict[str, Any]:
    target = doc.get("target") or {}
    candidate = doc.get("candidate") or {}
    return {
        "id": str(doc.get("_id") or ""),
        "type": doc.get("type"),
        "status": doc.get("status"),
        "relation": doc.get("relation"),
        "confidence": doc.get("confidence"),
        "hypothesis": doc.get("hypothesis"),
        "why": doc.get("why"),
        "fact_basis": doc.get("fact_basis") or [],
        "target": {"vat": target.get("vat"), "name": target.get("name")},
        "candidate": {
            "vat": candidate.get("vat"), "name": candidate.get("name")},
        "context": doc.get("context") or {},
    }


def _compact_finding(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(doc.get("_id") or ""),
        "type": doc.get("type"),
        "severity": doc.get("severity"),
        "status": doc.get("status"),
        "title": doc.get("title"),
        "summary": doc.get("summary"),
        "why_now": doc.get("why_now"),
        "materiality": doc.get("materiality") or {},
        "confidence": doc.get("confidence") or {},
        "evidence": (doc.get("evidence") or [])[:3],
        "authority": doc.get("authority") or {},
    }


@router.post("/decide")
async def drawer_decide(payload: dict, request: Request,
                        user: User = Depends(require_active_license)):
    """🧠 Ο ΑΝΘΡΩΠΟΣ ΑΠΟΦΑΣΙΖΕΙ — μέσα στο drawer (action + audit!).

    approve_bid-class action: preconditions (υπάρχει; δεν έχει αποφασιστεί!) →
    human decision → AUDIT (action_runs — ποιος/πότε/γιατί!)
    """
    from datetime import datetime, timezone

    from backend.core.investsense.decisions import decide

    code = str(payload.get("code") or "").strip()
    decision = str(payload.get("decision") or "").strip()[:40]
    reason = str(payload.get("reason") or "").strip()[:500]
    if not code or not decision:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Χρειάζεται code + decision.")
    db = get_db()
    org_id, uid = await _scope(user, request)
    now = datetime.now(timezone.utc)

    # PRECONDITION: υπάρχει + δεν έχει αποφασιστεί!
    q = ({"org_id": org_id, "code": code} if org_id is not None
         else {"user_id": uid, "org_id": None, "code": code})
    d = await db["decisions"].find_one(q, {"human.decision": 1})
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"Δεν βρέθηκε απόφαση {code}.")
    if ((d.get("human") or {}).get("decision")):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Η απόφαση έχει ήδη ληφθεί.")

    ok = await decide(db, org_id, code, decision=decision, reason=reason,
                      actor_id=uid, user_id=uid)
    # 📋 AUDIT — πάντα!
    await db["action_runs"].insert_one({
        "org_id": org_id, "actor": uid, "action": "approve_bid" if
        decision in ("bid", "bid_with_conditions") else "decide",
        "params": {"code": code, "decision": decision},
        "ok": bool(ok), "at": now, "via": "drawer"})
    # 📊 EXPLICIT LABEL: bid/no-bid = το ΠΙΟ ΔΥΝΑΤΟ σήμα εκπαίδευσης!
    if ok:
        from backend.core.engagement import record as _engagement

        await _engagement(uid, "decision",
                          meta={"code": code, "decision": decision,
                                "reason": reason[:300] if reason else ""})
    if not ok:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Η απόφαση δεν αποθηκεύτηκε.")
    return {"ok": True, "code": code, "decision": decision}


@router.get("")
async def entity_drawer(kind: str, id: str, request: Request,
                        user: User = Depends(require_active_license)):
    """Τα 4: object (state+relations) · why (chain!) · timeline · decisions!"""
    db = get_db()
    org_id, uid = await _scope(user, request)
    scope_q = {"org_id": org_id} if org_id is not None else {
        "user_id": uid, "org_id": None}

    try:
        from backend.core.investsense.registry import (object_links,
                                                       resolve_object)
        from backend.core.investsense.temporal import timeline
    except Exception as exc:  # noqa: BLE001
        logger.warning("drawer imports skipped: {}", exc)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            "Drawer μη διαθέσιμο") from exc

    type_name = {"tender": "Tender", "company": "Company",
                 "project": "Project"}.get(kind)
    if type_name is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "kind: tender | company | project")

    obj = await resolve_object(db, type_name, id)
    if obj is None and kind == "company":
        # FALLBACK: εταιρεία του ΓΡΑΦΟΥ κατά ΑΦΜ (79.5k — δεν είναι στο
        # invest registry!). Το drawer δουλεύει για ΚΑΘΕ εταιρεία του γράφου.
        try:
            from backend.core.market_graph.companies import normalize_vat

            vat = normalize_vat(id)
            mc0 = None
            if vat and vat.isdigit() and len(vat) == 9:
                mc0 = await db["market_companies"].find_one(
                    {"vat": vat},
                    {"name": 1, "vat": 1, "cpv2_name": 1, "n_contracts": 1,
                     "total_eur": 1, "decayed_eur": 1, "n_orgs": 1})
            if mc0:
                obj = {
                    "object": {
                        "type": "Company", "id": str(mc0.get("vat")),
                        "title": str(mc0.get("name") or "")[:200],
                        "family": "Market",
                    },
                    "properties": {
                        "ΑΦΜ": mc0.get("vat"),
                        "Τομέας": mc0.get("cpv2_name"),
                        "Συμβάσεις": mc0.get("n_contracts"),
                        "Σύνολο €": mc0.get("total_eur"),
                        "Σταθμισμένα €": mc0.get("decayed_eur"),
                        "Φορείς": mc0.get("n_orgs"),
                    },
                    "links": [],
                }
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer vat fallback skipped: {}", exc)
    if obj is None and kind == "company":
        # LISTED-ONLY fallback: εισηγμένη ΕΚΤΟΣ γράφου (Aegean, Coca-Cola
        # HBC, Πειραιώς...) — υπάρχει quote, δεν υπάρχει ΚΗΜΔΗΣ εταιρεία!
        try:
            from backend.core.market_graph.companies import normalize_vat

            vatq = normalize_vat(id)
            if vatq and vatq.isdigit() and len(vatq) == 9:
                q0 = await db["market_quotes"].find_one(
                    {"afm": vatq},
                    {"ticker": 1, "name": 1, "last_close": 1,
                     "last_date": 1})
                if q0:
                    obj = {
                        "object": {
                            "type": "Company", "id": vatq,
                            "title": str(q0.get("name")
                                         or q0.get("ticker") or "")[:200],
                            "family": "Listed",
                        },
                        "properties": {
                            "ΑΦΜ": vatq,
                            "ΧΑΑ": q0.get("ticker"),
                            "Τιμή": q0.get("last_close"),
                            "Κλείσιμο": q0.get("last_date"),
                        },
                        "links": [],
                    }
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer quote fallback skipped: %s", exc)
    if obj is None and kind == "company":
        # MINIMAL fallback: εταιρεία εκτός γράφου/ΧΑΑ (holding, νέα θυγατρική,
        # χωρίς δημόσιες συμβάσεις). Ανοίγει το drawer με ό,τι ξέρουμε αντί
        # για 404 — το UI δείχνει «εκτός γράφο» με το ΑΦΜ και το όνομα.
        try:
            from backend.core.market_graph.companies import normalize_vat

            vatf = normalize_vat(id)
        except Exception:  # noqa: BLE001
            vatf = str(id or "")
        namef = ""
        try:
            it = await db["invest_portfolio_items"].find_one(
                {"vat": vatf}, {"name": 1})
            namef = str((it or {}).get("name") or "")
        except Exception:  # noqa: BLE001
            pass
        obj = {
            "object": {
                "type": "Company", "id": vatf,
                "title": (namef or vatf)[:200],
                "family": "Portfolio",
            },
            "properties": {
                "ΑΦΜ": vatf,
                "Σημείωση": ("Εκτός γράφο ΚΗΜΔΗΣ — καμία δημόσια σύμβαση "
                             "στο όνομά της (π.χ. holding/εταιρεία συμμετοχών)."),
            },
            "links": [],
        }
    if obj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Δεν βρέθηκε.")

    # 📊 IMPLICIT LABEL: κάθε άνοιγμα drawer = σήμα ενδιαφέροντος για το
    # αντικείμενο (training data — τα labels ΧΑΝΟΝΤΑΝ!). Fail-safe.
    from backend.core.engagement import record as _engagement

    await _engagement(uid, "view", source=f"drawer_{kind}", source_id=id)

    try:
        links = await object_links(db, type_name, id)
    except Exception as exc:  # noqa: BLE001 — VAT-compανιες δεν έχουν registry links
        logger.warning("drawer links skipped: {}", exc)
        links = None
    out: dict[str, Any] = {
        "kind": kind, "id": id,
        "object": {**obj, "relations": (links or {}).get("relations") or []},
        "why": None, "timeline": None, "decisions": [],
    }
    # 📈 ΜΕΤΟΧΗ (ΧΑΑ) — ΠΑΝΤΑ για company (και listed-only ΕΚΤΟΣ γράφου!)
    afm_c = ""
    if kind == "company":
        try:
            from backend.core.market_graph.companies import normalize_vat

            # ΑΦΜ: από το id ή — ΟΤΑΝ ΑΝΟΙΓΕΙ ΜΕ KEY (κουμπί «Εταιρείες»!) —
            # από το properties.afm του object! (αλλιώς risk/stock χάνονταν!)
            afm_c = normalize_vat(
                str((obj.get("properties") or {}).get("afm") or id))
            vatq = afm_c
            q = await db["market_quotes"].find_one(
                {"afm": vatq},
                {"_id": 0, "ticker": 1, "last_date": 1, "last_close": 1,
                 "pct_1d": 1, "pct_5d": 1, "pct_20d": 1, "z20": 1,
                 "avg20": 1, "spark": 1, "n_bars": 1, "updated_at": 1})
            if q:
                out["stock"] = q
                # 📐 Merton DD — μόνο εισηγμένες με shares+debt (fail-honest)
                try:
                    from backend.core.investsense.merton import (
                        merton_for_company,
                    )

                    out["stock"]["merton"] = await merton_for_company(
                        db, afm_c)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("drawer merton skipped: %s", exc)
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer stock skipped: %s", exc)
    # Public exposure — δημόσιο συμβατικό αποτύπωμα (όχι ιδιωτικές δαπάνες)
    if kind == "company" and afm_c:
        try:
            from backend.core.investsense.public_exposure import (
                build_public_exposure,
            )

            out["public_exposure"] = await build_public_exposure(db, afm_c)
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer public exposure skipped: %s", exc)
    # 📊 COMPARABLES + 🎯 EXIT READINESS — modal «Εταιρείες» (institutional)
    if kind == "company" and afm_c:
        try:
            import asyncio as _aio

            from backend.core.investsense.comparables import (
                find_comparables,
            )
            from backend.core.investsense.exit_readiness import (
                exit_readiness,
            )

            out["comparables"] = await _aio.wait_for(
                find_comparables(db, afm_c), 8)
            out["exit_readiness"] = await _aio.wait_for(
                exit_readiness(db, afm_c), 8)
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer comparables/exit skipped: %s", exc)
    # ⚖️ RISK DIRECTION + 🔮 ΣΕΝΑΡΙΑ — ίδια λογική με το modal «Εταιρείες»
    if kind == "company":
        try:
            vatr = afm_c
            keys_to_try: list[str] = []
            if vatr and vatr.isdigit() and len(vatr) == 9:
                keys_to_try.append(vatr)
                # FALLBACK: το risk registry είναι key-based — βρες το key
                # από το επίσημο όνομα του γράφου (base-name matching!)
                try:
                    from backend.core.investsense.risk_keys import (
                        find_registry_key,
                    )

                    mc_doc = await db["market_companies"].find_one(
                        {"vat": vatr}, {"name": 1})
                    nm = str((mc_doc or {}).get("name") or "").strip()
                    if nm:
                        key = await find_registry_key(db, nm)
                        if key and key not in keys_to_try:
                            keys_to_try.append(key)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("drawer risk key lookup: %s", exc)
            for k in keys_to_try:
                from backend.core.investsense.risk_direction import (
                    company_risk_direction,
                )

                rd = await company_risk_direction(db, k)
                if not rd or rd.get("level") in (None, "insufficient"):
                    continue
                out["risk"] = rd
                try:
                    from backend.core.investsense.risk_bayes import (
                        company_risk_probability,
                    )

                    out["risk_prob"] = await company_risk_probability(db, k)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    import asyncio as _asyncio

                    from backend.core.investsense.scenarios import (
                        company_scenarios,
                    )

                    # Timeout: το narration είναι LLM (cached 6h) — το drawer
                    # ΔΕΝ περιμένει πάνω από 8s (πρώτη φόρτωση = skip, επόμενη ok)
                    sc = await _asyncio.wait_for(
                        company_scenarios(db, k), timeout=8.0)
                    if sc and (sc.get("scenarios") or []):
                        out["scenarios"] = sc
                except Exception:  # noqa: BLE001
                    pass
                break
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer risk skipped: %s", exc)
    # 🌍 GLEIF — νομική ταυτότητα & όμιλος (exceptions = φυσικά πρόσωπα!)
    if kind == "company":
        try:
            import asyncio as _asyncio

            from backend.core.investsense.gleif import company_identity

            nm_g = str((obj.get("object") or {}).get("title") or "")
            if nm_g:
                gi = await _asyncio.wait_for(
                    company_identity(nm_g, use_llm=False), timeout=8.0)
                if gi and gi.get("found"):
                    out["gleif"] = {k: gi.get(k) for k in (
                        "entity", "direct_parent", "ultimate_parent",
                        "direct_parent_exception",
                        "ultimate_parent_exception", "isins",
                        "record_url", "disclaimer")}
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer gleif skipped: %s", exc)
    # WHY (lineage!)
    try:
        if kind == "company":
            from backend.core.investsense.lineage import company_lineage
            out["why"] = await company_lineage(db, id)
        else:
            from backend.core.investsense.lineage import tender_lineage

            out["why"] = await tender_lineage(db, id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("drawer why skipped: {}", exc)

    # TIMELINE!
    try:
        out["timeline"] = await timeline(db, type_name, id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("drawer timeline skipped: {}", exc)

    # 🏆 MARKET (για tender: το CPV → intel αγοράς!)
    if kind == "tender":
        try:
            from bson import ObjectId as _OID

            tg = await db["tenders"].find_one(
                {"_id": _OID(id)}, {"cpv_codes": 1, "estimated_value_eur": 1})
            cpvs = (tg or {}).get("cpv_codes") or []
            fam = "".join(c for c in str(cpvs[0]) if c.isdigit())[:2] if cpvs else ""
            market = (await db["intel_market"].find_one({"_id": f"cpv:{fam}"})
                      if fam else None)
            disc = await db["intel_market"].find_one({"_id": "discounts:overall"})
            top_contractors = []
            for row in (market or {}).get("top_contractors", [])[:5]:
                item = dict(row)
                vat = str(row.get("afm") or "").strip()
                if vat:
                    mc = await db["market_companies"].find_one(
                        {"vat": vat}, {"name": 1, "gemi": 1})
                    item["gemi"] = _board_payload(mc)
                    item["financials"] = await _financial_snapshot(db, vat)
                top_contractors.append(item)
            user_vat = str(getattr(user, "vat_number", "") or "").strip()
            you = None
            if user_vat:
                mc_you = await db["market_companies"].find_one(
                    {"vat": user_vat}, {"name": 1, "gemi": 1})
                you = {
                    "vat": user_vat,
                    "name": (mc_you or {}).get("name")
                    or getattr(user, "company_name", ""),
                    "gemi": _board_payload(mc_you),
                    "financials": await _financial_snapshot(db, user_vat),
                }
            out["market"] = {
                "cpv_prefix": fam or None,
                "awards_n": (market or {}).get("awards_n"),
                "orgs_n": (market or {}).get("orgs_n"),
                "total_eur": (market or {}).get("total_eur"),
                "top_contractors": top_contractors,
                "you": you,
                "discounts": {k: v for k, v in (disc or {}).items()
                              if k != "_id"},
                "value_eur": (tg or {}).get("estimated_value_eur"),
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer market skipped: {}", exc)

    # 📈 ΓΡΑΦΟΣ ΑΓΟΡΑΣ (v8): κεντρικότητα + ροή + κοινοπραξίες/συνεργασίες!
    if kind == "company":
        try:
            from backend.core.market_graph.companies import normalize_vat
            from backend.core.semantic.canonical import canonical_key

            mc = None
            matched_by = None
            # 1) ΑΠΕΥΘΕΙΑΣ κατά ΑΦΜ (drawer από radar/sentinel/ψαχτήρι!)
            vat_in = normalize_vat(id)
            if vat_in and vat_in.isdigit() and len(vat_in) == 9:
                mc = await db["market_companies"].find_one({"vat": vat_in})
                matched_by = "vat" if mc else None
            # 2) ΑΦΜ από τα properties της οντότητας (invest registry ΠΑΝΤΑ
            #    το έχει! — live bug: ПЛАΙΣΙΟ δεν έβρισκε τον γράφο)
            if mc is None:
                afm_prop = normalize_vat(
                    (obj.get("properties") or {}).get("afm"))
                if afm_prop and afm_prop.isdigit() and len(afm_prop) == 9:
                    mc = await db["market_companies"].find_one(
                        {"vat": afm_prop})
                    matched_by = "afm" if mc else None
            # 3) name_key join (invest registry εταιρείες)
            title = str((obj.get("object") or {}).get("title") or "").strip()
            key_name = canonical_key("organization", title) if title else ""
            if mc is None and key_name:
                mc = await db["market_companies"].find_one(
                    {"name_key": key_name})
                matched_by = "name_key" if mc else None
            if mc is None and title:
                import re as _re

                mc = await db["market_companies"].find_one(
                    {"name": {"$regex": f"^{_re.escape(title[:60])}$",
                              "$options": "i"}})
                matched_by = "name" if mc else None
            if mc:
                vat = str(mc.get("vat"))
                tops = await db["market_graph_edges"].find(
                    {"src_key": vat, "relation": "AWARDED_TO"},
                    {"dst_label": 1, "decayed_eur": 1, "total_eur": 1,
                     "n_contracts": 1, "_id": 0},
                ).sort("decayed_eur", -1).limit(6).to_list(6)
                partners: list[dict[str, Any]] = []
                async for e in db["market_graph_edges"].find(
                        {"relation": {"$in": ["PARTNERED_WITH", "CO_BID_WITH"]},
                         "$or": [{"src_key": vat}, {"dst_key": vat}]},
                        {"src_key": 1, "src_label": 1, "dst_key": 1,
                         "dst_label": 1, "relation": 1, "n_contracts": 1,
                         "total_eur": 1, "_id": 0},
                ).sort("n_contracts", -1).limit(6):
                    other = (e.get("dst_label")
                             if e.get("src_key") == vat else e.get("src_label"))
                    partners.append({
                        "label": str(other or "")[:80],
                        "relation": e.get("relation"),
                        "n": e.get("n_contracts"),
                        "total_eur": e.get("total_eur"),
                    })
                pr = mc.get("pagerank")
                top_pct = None
                if isinstance(pr, (int, float)):
                    total_n = await db["market_companies"].count_documents({})
                    above = await db["market_companies"].count_documents(
                        {"pagerank": {"$gt": pr}})
                    if total_n:
                        top_pct = max(1, round(100 * above / total_n))
                holders: list[dict[str, Any]] = []
                async for e in db["market_graph_edges"].find(
                        {"relation": "SHAREHOLDER_OF", "dst_key": vat},
                        {"src_kind": 1, "src_label": 1, "pct": 1,
                         "role": 1, "_id": 0},
                ).sort("pct", -1).limit(10):
                    holders.append({
                        "label": str(e.get("src_label") or "")[:80],
                        "kind": e.get("src_kind"),
                        "pct": e.get("pct"),
                        "role": e.get("role"),
                    })
                holdings: list[dict[str, Any]] = []
                async for e in db["market_graph_edges"].find(
                        {"$or": [
                            {"relation": "SHAREHOLDER_OF", "src_key": vat},
                            {"relation": "SUBSIDIARY_OF", "src_key": vat}]},
                        {"relation": 1, "dst_label": 1, "dst_kind": 1,
                         "pct": 1, "_id": 0},
                ).sort("pct", -1).limit(10):
                    holdings.append({
                        "label": str(e.get("dst_label") or "")[:80],
                        "kind": e.get("dst_kind"),
                        "relation": e.get("relation"),
                        "pct": e.get("pct"),
                    })
                gemi_info = mc.get("gemi") or None
                gemi_block = None
                if gemi_info:
                    persons = gemi_info.get("persons") or []
                    gemi_block = {
                        "found": bool(gemi_info.get("found")
                                      or gemi_info.get("ar_gemi")
                                      or persons),
                        "status": gemi_info.get("status"),
                        "legal_type": gemi_info.get("legal_type"),
                        "ar_gemi": gemi_info.get("ar_gemi"),
                        "city": gemi_info.get("city"),
                        "incorporation_date": gemi_info.get(
                            "incorporation_date"),
                        "board": [p for p in persons
                                  if p.get("pct") is None][:20],
                        "persons": persons[:24],
                    }
                san = mc.get("sanctions") or {}
                san_state = None
                try:
                    san_state = await db["sanctions_state"].find_one(
                        {"key": "state"}, {"updated_at": 1, "hits": 1})
                except Exception:  # noqa: BLE001
                    san_state = None
                sanctions_block = {
                    "hit": bool(san.get("hit")),
                    "entries": san.get("entries") or [],
                    "checked_at": san.get("checked_at")
                    or (san_state or {}).get("updated_at"),
                    "disclaimer": ("Έλεγχος σε δημόσιες λίστες κυρώσεων "
                                   "(UN/OFAC) — «δεν βρέθηκε» ΔΕΝ είναι "
                                   "πιστοποιητικό συμμόρφωσης."),
                }
                monitored = bool(mc.get("monitored"))
                if org_id is not None:
                    monitored = bool(await db["invest_sentinel_watch"].find_one(
                        {"org_id": org_id, "vat": vat}, {"_id": 1}))
                out["market_graph"] = {
                    "vat": vat,
                    "name": mc.get("name"),
                    "n_contracts": mc.get("n_contracts"),
                    "total_eur": mc.get("total_eur"),
                    "decayed_eur": mc.get("decayed_eur"),
                    "n_orgs": mc.get("n_orgs"),
                    "n_suspect": mc.get("n_suspect") or 0,
                    "pagerank": pr,
                    "top_pct": top_pct,
                    "top_authorities": [
                        {"label": str(t.get("dst_label") or "")[:80],
                         "decayed_eur": t.get("decayed_eur"),
                         "total_eur": t.get("total_eur"),
                         "n": t.get("n_contracts")}
                        for t in tops],
                    "partners": partners,
                    "holders": holders,
                    "holdings": holdings,
                    "gemi": gemi_block,
                    "sanctions": sanctions_block,
                    "monitored": monitored,
                    "matched_by": matched_by,
                }
                out["financials"] = await _financial_snapshot(
                    db, vat, allow_fetch=True)
                if org_id is not None:
                    try:
                        link_docs = await db["link_hypotheses"].find(
                            {"org_id": org_id,
                             "$or": [{"target.vat": vat},
                                     {"candidate.vat": vat}],
                             "status": {"$in": [
                                 "proposed", "needs_review", "verified"]}},
                            {"target": 1, "candidate": 1, "type": 1,
                             "status": 1, "relation": 1, "confidence": 1,
                             "hypothesis": 1, "why": 1, "fact_basis": 1,
                             "context": 1},
                        ).sort([("confidence", -1),
                                ("created_at", -1)]).limit(6).to_list(6)
                        out["link_hypotheses"] = [
                            _compact_hypothesis(d) for d in link_docs]
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("drawer links intel skipped: {}", exc)
                    try:
                        finding_docs = await db["intel_findings"].find(
                            {"org_id": org_id, "entities.afm": vat,
                             "status": {"$nin": ["dismissed", "closed"]}},
                            {"type": 1, "severity": 1, "severity_rank": 1,
                             "status": 1, "title": 1, "summary": 1,
                             "why_now": 1, "materiality": 1,
                             "confidence": 1, "evidence": 1,
                             "authority": 1},
                        ).sort([("severity_rank", 1),
                                ("created_at", -1)]).limit(6).to_list(6)
                        out["findings"] = [
                            _compact_finding(d) for d in finding_docs]
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("drawer findings intel skipped: {}", exc)
                # 🌑 OSINT — mentions: εταιρεία + πρόσωπα διοίκησης/μετόχων!
                person_names: list[str] = []
                for p in ((mc.get("gemi") or {}).get("persons") or []):
                    nm = str(p.get("name") or "").strip()
                    if nm:
                        person_names.append(nm)
                person_names += [
                    str(h.get("label")) for h in holders
                    if h.get("kind") == "person" and h.get("label")]
                seen_pn: set[str] = set()
                uniq_persons = [n for n in person_names
                                if not (n in seen_pn or seen_pn.add(n))]
                try:
                    from backend.core.investsense.company_osint import (
                        scan_company,
                    )

                    out["osint"] = await scan_company(
                        db, mc.get("name") or title, afm=vat,
                        persons=uniq_persons[:10])
                except Exception as exc:  # noqa: BLE001
                    logger.warning("drawer osint skipped: %s", exc)
                # 📈 ΑΝΑΜΕΝΟΜΕΝΟ PIPELINE — invest-native (precomputed!)
                try:
                    from backend.core.investsense.pipeline_sim import (
                        pipeline_sim_for,
                    )

                    nc = int(mc.get("n_contracts") or 0)
                    te = float(mc.get("total_eur") or 0)
                    cpv2 = "".join(ch for ch in str(mc.get("cpv2") or "")
                                   if ch.isdigit())[:2]
                    if nc > 0 and te > 0:
                        mean = round(te / nc)
                        dec = float(mc.get("decayed_eur") or 0)
                        out["sim"] = {
                            "value_eur": mean,
                            "cpv": cpv2 or None,
                            "n_contracts": nc,
                            "total_eur": round(te),
                            "decayed_eur": round(dec),
                            "precomputed": await pipeline_sim_for(
                                db, value_eur=mean, cpv=cpv2 or None,
                                decayed_eur=dec),
                        }
                except Exception as exc:  # noqa: BLE001
                    logger.warning("drawer sim skipped: %s", exc)
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer market_graph skipped: {}", exc)

    if kind == "company" and afm_c and "financials" not in out:
        out["financials"] = await _financial_snapshot(
            db, afm_c, allow_fetch=True)

    # 📋 ΖΩΗ ΜΕΤΑ (v7!): contracts/πληρωμές ΚΗΜΔΗΣ + το έργο του γράφου!
    if kind == "tender":
        try:
            from bson import ObjectId as _OID2

            tg2 = await db["tenders"].find_one(
                {"_id": _OID2(id)}, {"source_id": 1, "title": 1})
            adam_t = str((tg2 or {}).get("source_id") or "")
            # + ΟΛΑ τα adams/adams από τα identifiers (26PROC/26REQ/24SYMV!)
            adams: list[str] = []
            async for i in db["document_identifiers"].find(
                    {"source": "tenders", "source_id": str(id)},
                    {"identifier_type": 1, "value": 1}).limit(20):
                if i.get("identifier_type") == "adam":
                    adams.append(str(i.get("value")))
            if adam_t and adam_t not in adams:
                adams.append(adam_t)
            contracts: list[dict[str, Any]] = []
            if adams:
                async for k in db["kimdis_contracts"].find(
                        {"$or": [{"adam": {"$in": adams}},
                                 {"refs.auction_adam": {"$in": adams}},
                                 {"refs.request_adam": {"$in": adams}},
                                 {"refs.notice_adam": {"$in": adams}}]},
                        {"adam": 1, "title": 1, "contract_budget": 1,
                         "total_cost_without_vat": 1, "contract_signed_date": 1,
                         "contractors": 1, "refs": 1,
                         "value_suspect": 1, "value_note": 1}).limit(8):
                    refs = k.get("refs") or {}
                    from backend.core.market_graph.quality import (
                        EUR_SANE_MAX,
                        assess_amount,
                    )

                    budget = k.get("contract_budget")
                    budget_sane = (isinstance(budget, (int, float))
                                   and 0 < budget <= EUR_SANE_MAX)
                    q = assess_amount(k.get("total_cost_without_vat"), budget)
                    contracts.append({
                        "adam": k.get("adam"),
                        "title": str(k.get("title") or "")[:160],
                        "value_eur": (float(budget) if budget_sane
                                      else q["display_eur"]),
                        "value_suspect": bool(k.get("value_suspect")
                                              or q["suspect"]),
                        "value_note": k.get("value_note") or q["note"],
                        "signed_at": (str(k.get("contract_signed_date"))[:10]
                                      if k.get("contract_signed_date") else None),
                        "contractors": [
                            co.get("name") if isinstance(co, dict) else str(co)
                            for co in (k.get("contractors") or [])[:4]],
                        "payments_n": len(refs.get("payment_adams") or []),
                    })
            proj = None
            if adams or adam_t:
                proj = await db["projects"].find_one(
                    {"$or": [{"adam_refs": {"$in": adams or [adam_t]}},
                             {"ada_refs": adam_t}]},
                    {"key": 1, "canonical_title": 1, "contracts": 1,
                     "payments": 1, "stage_history": 1, "current_stage": 1})
            out["life"] = {
                "adam": adam_t or None,
                "contracts": contracts,
                "project_key": (proj or {}).get("key"),
                "project_title": str((proj or {}).get("canonical_title") or "")[:160],
                "project_contracts": len((proj or {}).get("contracts") or []),
                "paid_eur": ((proj or {}).get("payments") or {}).get("total_paid_eur"),
                "stage_now": (proj or {}).get("current_stage"),
                "stages_n": len((proj or {}).get("stage_history") or []),
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer life skipped: {}", exc)

    # DECISIONS (για tender: subject.id = id! — για company: τα τελευταία!)
    try:
        out["decisions"] = await _decisions_for(
            db, scope_q, subject_id=(id if kind == "tender" else ""),
            limit=10)
    except Exception as exc:  # noqa: BLE001
        logger.warning("drawer decisions skipped: {}", exc)

    # 🕵️ DARK INTEL — ΜΟΝΟ LLM-φιλτραρισμένα relevant hits, με πηγές
    try:
        dark_org = await _dark_intel_org(request, user)
        if dark_org is None:
            raise LookupError("dark intel requires a member org")
        dq: dict = {"llm_relevant": {"$ne": False}, "org_id": dark_org}
        d_name = ""
        if kind == "company":
            try:
                from backend.core.market_graph.companies import normalize_vat

                vat_d = normalize_vat(id)
            except Exception:  # noqa: BLE001
                vat_d = str(id or "")
            d_name = str((obj.get("object") or {}).get("title") or "")
            ors: list = []
            if vat_d:
                ors.append({"entities.afm": vat_d})
            if d_name:
                import re as _re

                ors.append({"entities.name": {
                    "$regex": _re.escape(d_name[:60]), "$options": "i"}})
            if ors:
                dq["$or"] = ors
        elif kind == "tender":
            dq["tender_id"] = str(id)
        hits = await db["intel_watch_hits"].find(dq).sort(
            "created_at", -1).limit(6).to_list(6)
        if hits:
            out["dark_intel"] = [{
                k: h.get(k) for k in (
                    "channel", "matched", "credibility", "llm_relevant",
                    "llm_confidence", "llm_reason", "url", "collected_at",
                    "text")
            } for h in hits]
    except Exception as exc:  # noqa: BLE001
        logger.warning("drawer dark_intel skipped: {}", exc)

    # 🔎 Νέα evidence-first AI assessments (αντικαθιστά το παλιό heuristic
    # Intelligence section στο drawer). Cached only — το run γίνεται async.
    if kind == "tender":
        try:
            from backend.core.investsense.assessments import (
                list_tender_assessments,
            )

            out["intel_ai"] = await list_tender_assessments(db, id, limit=8)
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer intel_ai skipped: {}", exc)

    # 🕸 Read-only exact-identifier chain (tender → authority → award →
    # contract → payments → company → assessment). No fuzzy completion.
    if kind == "tender":
        try:
            from backend.core.investsense.chain import build_tender_chain

            out["chain_graph"] = await build_tender_chain(db, id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer chain_graph skipped: {}", exc)
        try:
            from bson import ObjectId as _OID3

            tdoc = await db["tenders"].find_one(
                {"_id": _OID3(id)},
                {"title": 1, "authority_name": 1, "estimated_value_eur": 1,
                 "deadline": 1, "published_at": 1, "cpv_codes": 1,
                 "procedure_type": 1, "procedure": 1, "source": 1,
                 "source_id": 1, "url": 1},
            )
            if tdoc:
                source = str(tdoc.get("source") or "")
                source_id = str(tdoc.get("source_id") or "")
                from backend.core.company_bi.participation_facts import participant_facts
                pfacts = await participant_facts(
                    db, source=source, source_id=source_id, tender_id=(source_id or str(id)))
                participants_n = int(pfacts.get("count") or 0)
                award_or = [{"tender_id": str(id)}]
                if source_id:
                    award_or.append({"tender_source_id": source_id})
                award_query = {"$or": award_or}
                award_count = await db["tender_awards"].count_documents(
                    award_query)
                award_sum = await db["tender_awards"].aggregate([
                    {"$match": award_query},
                    {"$group": {"_id": None,
                                "total": {"$sum": "$award_amount_eur"}}},
                ]).to_list(1)
                award_rows = await db["tender_awards"].find(
                    award_query,
                    {"award_ada": 1, "award_contractor": 1, "award_afm": 1,
                     "award_amount_eur": 1, "award_date": 1, "link": 1},
                ).limit(8).to_list(8)
                awards_total = float(
                    (award_sum[0].get("total") if award_sum else 0) or 0)
                quality = []
                if not tdoc.get("authority_name"):
                    quality.append("missing_authority")
                if tdoc.get("estimated_value_eur") in (None, 0):
                    quality.append("missing_value")
                if not tdoc.get("deadline"):
                    quality.append("missing_deadline")
                if not tdoc.get("cpv_codes"):
                    quality.append("missing_cpv")
                if not (tdoc.get("procedure_type") or tdoc.get("procedure")):
                    quality.append("missing_procedure")
                if not participants_n:
                    quality.append("no_participants")
                if not award_rows:
                    quality.append("no_awards")
                out["tender_facts"] = {
                    "title": tdoc.get("title"),
                    "authority": tdoc.get("authority_name"),
                    "value_eur": tdoc.get("estimated_value_eur"),
                    "deadline": _iso_value(tdoc.get("deadline")),
                    "published_at": _iso_value(tdoc.get("published_at")),
                    "cpv_codes": tdoc.get("cpv_codes") or [],
                    "procedure": (tdoc.get("procedure_type")
                                  or tdoc.get("procedure")),
                    "source": source,
                    "source_id": source_id,
                    "url": tdoc.get("url"),
                    "participants_count": participants_n,
                    "participants_summary": pfacts,
                    "awards_count": award_count,
                    "awards_total_eur": awards_total,
                    "awards": [{
                        "ada": a.get("award_ada"),
                        "contractor": a.get("award_contractor"),
                        "afm": a.get("award_afm"),
                        "amount_eur": a.get("award_amount_eur"),
                        "date": _iso_value(a.get("award_date")),
                        "url": a.get("link"),
                    } for a in award_rows],
                    "quality_flags": quality,
                }
                companies = []
                seen_vats: set[str] = set()
                for node in (out.get("chain_graph") or {}).get("nodes") or []:
                    if node.get("type") != "company":
                        continue
                    vat = str(node.get("vat") or "")
                    if not vat or vat in seen_vats:
                        continue
                    seen_vats.add(vat)
                    mc = await db["market_companies"].find_one(
                        {"vat": vat},
                        {"name": 1, "n_contracts": 1, "total_eur": 1,
                         "gemi": 1})
                    gemi = _board_payload(mc)
                    financials = await _financial_snapshot(db, vat)
                    awarded = sum(
                        float(a.get("award_amount_eur") or 0)
                        for a in award_rows
                        if str(a.get("award_afm") or "") == vat)
                    companies.append({
                        "vat": vat,
                        "name": (mc or {}).get("name") or node.get("label"),
                        "n_contracts": (mc or {}).get("n_contracts"),
                        "total_eur": (mc or {}).get("total_eur"),
                        "awarded_eur": awarded or None,
                        "gemi": gemi,
                        "financials": financials,
                    })
                    if len(companies) >= 6:
                        break
                out["tender_companies"] = companies
        except Exception as exc:  # noqa: BLE001
            logger.warning("drawer tender intel skipped: {}", exc)

    return out
