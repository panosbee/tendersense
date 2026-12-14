"""Placement OS — Deal Rooms (V2 §41-50, Phase F).

Κάθε placement αποκτά **Deal Room**: workspace με need/exposure/risk/markets/
quotes/activities. v1: από **surety opportunity** (auto-fill από τα δεδομένα
μας!) ή χειροκίνητα. Deterministic **Submission draft** (§43) → Word.

Pipeline (§123): draft → qualified → analysing → submission → market →
quoted → negotiation → bound / lost. **Human required** σε binding (§97).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

ROOM_COLLECTION = "invest_deal_rooms"

STATUSES = ("draft", "qualified", "analysing", "submission", "market",
            "quoted", "negotiation", "bound", "lost")
STATUS_LABELS = {
    "draft": "Πρόχειρο", "qualified": "Ποιοτικοποιημένο",
    "analysing": "Σε ανάλυση", "submission": "Submission",
    "market": "Στην αγορά", "quoted": "Με προσφορές",
    "negotiation": "Διαπραγμάτευση", "bound": "Τοποθετήθηκε",
    "lost": "Χάθηκε",
}

DISCLAIMER = ("Το Deal Room οργανώνει τα δεδομένα του placement — ΔΕΝ συνιστά "
              "ασφαλιστική/επενδυτική συμβουλή. Binding ΜΟΝΟ με ανθρώπινη "
              "έγκριση (human-in-the-loop §97).")

# Ενδεικτικός κατάλογος αγορών (surety/trade credit στην Ελλάδα) — ο advisor
# επιλέγει/επεκτείνει. Registry, όχι σύσταση.
MARKETS = [
    {"id": "nbg", "name": "Εθνική Τράπεζα", "types": ["surety", "trade_credit", "structured_credit"]},
    {"id": "piraeus", "name": "Τράπεζα Πειραιώς", "types": ["surety", "trade_credit", "structured_credit"]},
    {"id": "alpha", "name": "Alpha Bank", "types": ["surety", "trade_credit", "structured_credit"]},
    {"id": "eurobank", "name": "Eurobank", "types": ["surety", "trade_credit", "structured_credit"]},
    {"id": "ethniki_asf", "name": "Εθνική Ασφαλιστική", "types": ["surety"]},
    {"id": "interamerican", "name": "Interamerican", "types": ["surety"]},
    {"id": "ergo", "name": "ERGO Ασφαλιστική", "types": ["surety"]},
    {"id": "allianz", "name": "Allianz Ελλάδος", "types": ["surety"]},
    {"id": "generali", "name": "Generali Ελλάδος", "types": ["surety"]},
    {"id": "coface", "name": "Coface (trade credit)", "types": ["trade_credit"]},
    {"id": "atradius", "name": "Atradius (trade credit)", "types": ["trade_credit"]},
    {"id": "euler", "name": "Allianz Trade (Euler Hermes)", "types": ["trade_credit"]},
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def create_room_from_portfolio(db: Any, org_id: Any, *,
                                     portfolio_id: str,
                                     buyer_index: int) -> dict[str, Any] | None:
    """Deal Room «Target Risk Transfer» (§37-40) από έκθεση χαρτοφυλακίου:
    structured credit / trade credit risk transfer για ΕΝΑν μεγάλο obligor."""
    from bson import ObjectId
    from bson.errors import InvalidId

    try:
        oid = ObjectId(portfolio_id)
    except (InvalidId, TypeError):
        return None
    p = await db["invest_trade_portfolios"].find_one({"_id": oid,
                                                      "org_id": org_id})
    if not p:
        return None
    buyers = p.get("buyers") or []
    if buyer_index < 0 or buyer_index >= len(buyers):
        return None
    b = buyers[buyer_index]
    balance = float(b.get("balance_eur") or 0)
    overdue = float(b.get("overdue_eur") or 0)
    kind = str(p.get("kind") or "receivables")
    is_loans = kind == "loans"
    buyer_label = str(b.get("matched_name") or b.get("name") or "")[:110]

    doc = {
        "org_id": org_id,
        "type": "structured_credit" if is_loans else "trade_credit",
        "title": f"Risk Transfer — {buyer_label}",
        "status": "draft",
        "client_id": p.get("client_id"),
        "company_key": b.get("company_key"),
        "company_name": b.get("matched_name") or b.get("name"),
        "company_afm": b.get("afm"),
        "surety_key": None,
        "need": {
            "summary": ("Μεταφορά πιστωτικού κινδύνου (risk transfer) για "
                        + ("δανειακή έκθεση" if is_loans else "απαίτηση")
                        + f" — χαρτοφυλάκιο «{str(p.get('label'))[:80]}»"),
            "guarantee_eur": None,
            "exposure_eur": balance,
        },
        "exposure": {"total_eur": balance,
                     "notes": ((f"ληξιπρόθεσμα €{overdue:,.0f} · "
                                if overdue else "") + f"kind={kind}")},
        "risk_summary": {
            "risk_direction": b.get("risk_direction"),
            "flags": ([{"code": "sanctions", "severity": "critical",
                        "label": "Πιθανό ταίριασμα κυρώσεων!"}]
                      if (b.get("sanctions") or {}).get("hit") else []),
        },
        "markets": [],
        "quotes": [],
        "activities": [{"ts": _now().isoformat(), "kind": "system",
                        "text": "Target Risk Transfer από χαρτοφυλάκιο "
                                f"«{str(p.get('label'))[:60]}» "
                                f"(έκθεση €{balance:,.0f})"}],
        "renewal_date": None,
        "evidence": [{"type": "portfolio",
                      "label": f"Χαρτοφυλάκιο: {str(p.get('label'))[:120]}",
                      "url": None}],
        "created_at": _now(),
        "updated_at": _now(),
    }
    res = await db[ROOM_COLLECTION].insert_one(doc)
    doc["id"] = str(res.inserted_id)
    doc.pop("_id", None)
    doc["org_id"] = str(org_id)
    if doc.get("client_id") is not None:
        doc["client_id"] = str(doc["client_id"])
    for key in ("created_at", "updated_at"):
        if isinstance(doc.get(key), datetime):
            doc[key] = doc[key].isoformat()
    return doc


async def create_room_from_surety(db: Any, org_id: Any,
                                  surety_key: str) -> dict[str, Any] | None:
    """Deal Room από surety opportunity — auto-fill από τα δεδομένα μας."""
    from backend.core.investsense.companies import company_key, get_company
    from backend.core.investsense.risk_direction import company_risk_direction

    s = await db["invest_surety_opportunities"].find_one({"key": surety_key})
    if not s:
        return None
    contractor = str(s.get("contractor") or "")
    afm = str(s.get("contractor_afm") or "").strip()
    key = company_key(contractor)
    company = None
    if afm:
        company = await db["invest_companies"].find_one(
            {"contractor_afm": afm}, {"key": 1, "name": 1})
    if company is None and key:
        company = await db["invest_companies"].find_one(
            {"key": key}, {"key": 1, "name": 1})

    risk_level = None
    if company:
        try:
            rd = await company_risk_direction(db, company["key"])
            if rd:
                risk_level = {"level": rd.get("level"),
                              "label": rd.get("level_label")}
        except Exception:  # noqa: BLE001
            pass

    contracts = s.get("contracts") or []
    evidence = [{"type": "diavgeia", "label": str(c.get("title") or "")[:140],
                 "url": c.get("document_url") or c.get("url"),
                 "ada": c.get("ada"), "date": _iso(c.get("date"))}
                for c in contracts[:5]]

    doc = {
        "org_id": org_id,
        "type": "surety",
        "title": f"Surety — {contractor[:120]}",
        "status": "draft",
        "client_id": None,
        "company_key": (company or {}).get("key") or key,
        "company_name": (company or {}).get("name") or contractor,
        "company_afm": afm or None,
        "surety_key": surety_key,
        "need": {
            "summary": "Εγγύηση καλής εκτέλεσης (5% ν.4412/2016, άρθρο 72)",
            "guarantee_eur": s.get("guarantee_eur"),
            "contract_value_eur": s.get("total_eur"),
            "contracts_count": s.get("contracts_count"),
        },
        "exposure": {"total_eur": s.get("guarantee_eur"), "notes": None},
        "risk_summary": {"risk_direction": risk_level, "flags": []},
        "markets": [],
        "quotes": [],
        "activities": [{"ts": _iso(_now()), "kind": "system",
                        "text": "Δημιουργία από surety opportunity "
                                f"({s.get('key')})"}],
        "renewal_date": None,
        "evidence": evidence,
        "created_at": _now(),
        "updated_at": _now(),
    }
    res = await db[ROOM_COLLECTION].insert_one(doc)
    doc["id"] = str(res.inserted_id)
    return doc


def _iso(v: Any) -> str | None:
    if isinstance(v, datetime):
        return v.isoformat()
    return v if isinstance(v, str) else None


def validate_status(s: str) -> bool:
    return s in STATUSES


APPETITE_STATUSES = ("unknown", "interested", "refer", "declined")


def renewal_readiness(room: dict[str, Any],
                      now: datetime | None = None) -> dict[str, Any]:
    """Deterministic readiness checklist for a renewal / placement room."""
    now = now or _now()
    need = room.get("need") or {}
    exposure = float((room.get("exposure") or {}).get("total_eur") or 0)
    markets = room.get("markets") or []
    quotes = room.get("quotes") or []
    evidence = room.get("evidence") or []
    checks = [
        ("need", "Απαίτηση / περιγραφή", bool(need.get("summary"))),
        ("exposure", "Ποσό έκθεσης", exposure > 0),
        ("identity", "Ταυτότητα οντότητας", bool(
            room.get("company_afm") or room.get("company_key"))),
        ("markets", "Επιλογή αγορών", bool(markets)),
        ("quotes", "Τουλάχιστον μία προσφορά", bool(quotes)),
        ("risk", "Risk summary", bool(
            (room.get("risk_summary") or {}).get("risk_direction")
            or (room.get("risk_summary") or {}).get("flags"))),
        ("evidence", "Τεκμήρια", bool(evidence)),
    ]
    done = sum(1 for _, _, ok in checks if ok)
    score = round(100.0 * done / len(checks))
    missing = [label for _, label, ok in checks if not ok]
    days = None
    raw_date = room.get("renewal_date")
    if raw_date:
        try:
            from datetime import date
            target = date.fromisoformat(str(raw_date)[:10])
            days = (target - now.date()).days
        except ValueError:
            days = None
    status = ("ready" if score >= 80 else
              "partial" if score >= 40 else "not_ready")
    return {
        "score_pct": score,
        "status": status,
        "checks": [{"key": k, "label": label, "done": ok}
                   for k, label, ok in checks],
        "missing": missing,
        "renewal_date": raw_date,
        "days_to_renewal": days,
        "method": "deterministic_checklist_v1",
    }


def market_appetite_summary(room: dict[str, Any]) -> dict[str, Any]:
    appetite = room.get("market_appetite") or {}
    selected = room.get("markets") or []
    counts = {key: 0 for key in APPETITE_STATUSES}
    items = []
    for market_id in selected:
        status = str((appetite.get(market_id) or {}).get("status")
                     or "unknown")
        if status not in APPETITE_STATUSES:
            status = "unknown"
        counts[status] += 1
        items.append({
            "market_id": market_id,
            "status": status,
            **{k: v for k, v in (appetite.get(market_id) or {}).items()
               if k not in ("status",)},
        })
    return {"selected": len(selected), "counts": counts, "items": items}


def quote_sort_key(q: dict[str, Any]) -> tuple:
    """Καθαρή: σύγκριση προσφορών — premium asc, limit desc (§49)."""
    return (float(q.get("premium_eur") or 1e18),
            -float(q.get("limit_eur") or 0))


def submission_markdown(room: dict[str, Any]) -> str:
    """§43 Market Submission Generator — deterministic structured draft."""
    need = room.get("need") or {}
    exp = room.get("exposure") or {}
    risk = room.get("risk_summary") or {}
    lines = [
        "## Executive Summary",
        f"- {room.get('title')}",
        f"- Απαίτηση: {need.get('summary') or '—'}"
        + (f" · εγγύηση ~€{float(need['guarantee_eur']):,.0f}"
           if need.get("guarantee_eur") else ""),
        "", "## Company Profile",
        f"- Οντότητα: **{room.get('company_name') or '—'}**"
        + (f" (ΑΦΜ {room['company_afm']})" if room.get("company_afm") else ""),
    ]
    rd = (risk.get("risk_direction") or {})
    if rd:
        lines.append(f"- Risk Direction: **{rd.get('label')}** (deterministic "
                     "flags από τα δεδομένα μας)")
    lines += [
        "", "## Exposure",
        f"- Συνολική έκθεση: €{float(exp.get('total_eur') or 0):,.0f}",
    ]
    if exp.get("notes"):
        lines.append(f"- Σημειώσεις: {exp['notes']}")
    lines.append("")
    lines.append("## Requested Structure")
    lines.append("- Ζητούμενο: εγγυητική επιστολή/κάλυψη όπως περιγράφεται "
                 "στο «Απαίτηση» — τελικοί όροι κατόπιν αγοράς.")
    lines.append("")
    lines.append("## Selected Markets")
    sel = room.get("markets") or []
    if sel:
        for mid in sel:
            m = next((x for x in MARKETS if x["id"] == mid), None)
            lines.append(f"- {m['name'] if m else mid}")
    else:
        lines.append("- Δεν έχουν επιλεγεί αγορές ακόμα.")
    ev = room.get("evidence") or []
    if ev:
        lines.append("")
        lines.append("## Evidence")
        for e in ev:
            lines.append(f"- {e.get('label')}"
                         + (f" [{e.get('ada')}]" if e.get("ada") else "")
                         + (f" — {e.get('url')}" if e.get("url") else ""))
    lines += [
        "", "## Open Questions",
        "- Πλήρες ιστορικό ζημιών/απαιτήσεων του principal",
        "- Επικαιροποιημένα οικονομικά (τελευταία εγκεκριμένη χρήση)",
        "- Λοιπές ενεργές εγγυήσεις/δεσμεύσεις",
        "", f"_{DISCLAIMER}_",
    ]
    return "\n".join(lines)
