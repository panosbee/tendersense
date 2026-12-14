"""Trade Credit / Receivables Intelligence (V2 §27-30, Phase D).

Ο broker/advisor ανεβάζει **aged receivables** (χιτώνιο/χαρτοφυλάκιο απαιτήσεων)
και το σύστημα:
1. **Parse** (deterministic): CSV/XLSX με ελληνικούς/αγγλικούς τίτλους στηλών
2. **Buyer resolution**: όνομα/ΑΦΜ → company index (exact) → LLM pick (θόρυβος)
3. **Enrichment** (bounded!): sanctions FISMA + risk direction (TOP-N μόνο) +
   δημόσιες αναθέσεις 24μήνου (γρήγορο, deterministic)
4. **Portfolio analytics** (§30, §33): totals, top1/top3/top5, HHI, flags
5. **Report** (§29): markdown → Word — advisory indication, ΠΟΤΕ απόφαση!
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timedelta, timezone
from typing import Any

PORTFOLIO_COLLECTION = "invest_trade_portfolios"

DISCLAIMER = ("Ανάλυση εκθέσεων από τα δεδομένα του χαρτοφυλακίου + δημόσια "
              "δεδομένα (ΔΙΑΥΓΕΙΑ, FISMA). ΔΕΝ αποτελεί πιστωτική απόφαση, "
              "όριο ασφάλισης ή επενδυτική σύσταση — human decision required.")

_DEEP_ENRICH_TOP = 10  # sanctions/risk-direction μόνο για τους τοπ-10 buyers

_COL_PATTERNS: dict[str, tuple[str, ...]] = {
    "name": ("buyer", "πελατ", "επωνυμ", "ονομα", "ονόμα", "name", "customer",
             "χρεωστ", "οφειλετ", "αντισυμβαλ"),
    "afm": ("αφμ", "afm", "vat", "tax"),
    "balance": ("υπολοιπ", "ποσο", "balance", "amount", "αξια", "αξία",
                "συνολο", "total"),
    "overdue": ("ληξιπρ", "καθυστερ", "overdue", "past due", "ληγμ"),
    "terms": ("ορους", "όρο", "ημερ", "terms", "days", "προθεσμ"),
    "country": ("χωρα", "country"),
    "sector": ("κλαδο", "sector", "δραστηριο"),
}


def _norm_header(s: Any) -> str:
    from backend.utils.greek_text import normalize

    return normalize(str(s or "")).strip()


def detect_columns(headers: list[Any]) -> dict[str, int]:
    """Καθαρή: headers → {logical_name: index} (testable)."""
    out: dict[str, int] = {}
    for i, h in enumerate(headers):
        hn = _norm_header(h)
        if not hn:
            continue
        for key, pats in _COL_PATTERNS.items():
            if key in out:
                continue
            if any(p in hn for p in pats):
                out[key] = i
                break
    return out


def parse_number(v: Any) -> float | None:
    """Ελληνικά/αγγλικά νούμερα: «1.234,56» → 1234.56 · «€1,234.56» → 1234.56."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("€", "").replace(" ", "").replace("\u00a0", "")
    if not s:
        return None
    if "," in s and "." in s:
        # το τελευταίο σύμβολο = decimal separator
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(re.sub(r"[^\d.\-]", "", s))
    except ValueError:
        return None


def parse_aged_receivables(data: bytes, filename: str) -> list[dict[str, Any]]:
    """CSV/XLSX → rows [{name, afm, balance_eur, overdue_eur, terms_days,
    country, sector}]. Raise ValueError με μήνυμα για τον χρήστη."""
    rows_raw: list[list[Any]] = []
    fn = (filename or "").lower()
    if fn.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.active
        for r in ws.iter_rows(values_only=True):
            rows_raw.append(list(r))
    else:
        text = data.decode("utf-8-sig", "replace")
        delim = ";" if text.count(";") > text.count(",") else ","
        rows_raw = [r for r in csv.reader(io.StringIO(text), delimiter=delim)]

    # header = πρώτη γραμμή με >=2 αναγνωρισμένες στήλες
    header_idx = None
    cols: dict[str, int] = {}
    for i, r in enumerate(rows_raw[:10]):
        c = detect_columns(r)
        if "name" in c and ("balance" in c or "overdue" in c):
            header_idx, cols = i, c
            break
    if header_idx is None:
        raise ValueError("Δεν βρήκα στήλες «Πελάτης» και «Υπόλοιπο» — έλεγξε "
                         "τους τίτλους ή στείλε δείγμα μορφής.")

    out: list[dict[str, Any]] = []
    for r in rows_raw[header_idx + 1:]:
        if not r or not str(r[cols["name"]] or "").strip():
            continue
        rec: dict[str, Any] = {
            "name": str(r[cols["name"]]).strip()[:200],
            "afm": (str(r[cols["afm"]]).strip()
                    if "afm" in cols and r[cols["afm"]] else None),
            "balance_eur": (parse_number(r[cols["balance"]])
                            if "balance" in cols else None) or 0.0,
            "overdue_eur": (parse_number(r[cols["overdue"]])
                            if "overdue" in cols else None) or 0.0,
            "terms_days": (parse_number(r[cols["terms"]])
                           if "terms" in cols else None),
            "country": (str(r[cols["country"]]).strip()[:60]
                        if "country" in cols and r[cols["country"]] else None),
            "sector": (str(r[cols["sector"]]).strip()[:80]
                       if "sector" in cols and r[cols["sector"]] else None),
        }
        if rec["afm"] and not re.fullmatch(r"\d{9}", rec["afm"]):
            rec["afm"] = None  # μη έγκυρο → μόνο όνομα
        if rec["balance_eur"] or rec["overdue_eur"]:
            out.append(rec)
    if not out:
        raise ValueError("Δεν βρήκα γραμμές με ποσά στο αρχείο.")
    return out


# ── Buyer resolution (exact → LLM pick, όπως παντού!) ────────────────────────

async def resolve_buyer(db: Any, name: str, afm: str | None = None,
                        *, use_llm: bool = True) -> dict[str, Any]:
    """Όνομα/ΑΦΜ → company_key. Exact πρώτα, LLM pick στον θόρυβο."""
    from backend.core.investsense.companies import (company_key,
                                                    list_companies)

    afm = (afm or "").strip()
    if len(afm) == 9:
        comp = await db["invest_companies"].find_one(
            {"contractor_afm": afm}, {"key": 1, "name": 1})
        if comp:
            return {"company_key": comp["key"], "matched_name": comp["name"],
                    "matched_by": "afm"}
    k = company_key(name)
    if k:
        doc = await db["invest_companies"].find_one(
            {"key": k}, {"key": 1, "name": 1})
        if doc:
            return {"company_key": doc["key"], "matched_name": doc["name"],
                    "matched_by": "key"}
    cands = await list_companies(db, q=name, limit=10)
    # Λατινικά ονόματα (ERP exports): «MYTILINEOS» ≠ «μυτιληναιος» στο index!
    # → ΓΕΜΗ fallback: βρες το ελληνικό όνομα και ξαναψάξε στο index.
    if not cands and name.isascii() and any(c.isalpha() for c in name):
        try:
            from backend.core.investsense import gemi

            for r in await gemi.search_companies(name=name, limit=5):
                greek = str(r.get("coNameEl") or "")
                if not greek:
                    continue
                # Ξαναψάξε στο index με το ΕΛΛΗΝΙΚΟ όνομα (fallback AND-tokens)
                hits = await list_companies(db, q=greek, limit=3)
                if hits:
                    return {"company_key": hits[0]["key"],
                            "matched_name": hits[0]["name"],
                            "matched_by": "gemi_fallback"}
        except Exception:  # noqa: BLE001 — fail-safe
            pass
    if not cands:
        return {"company_key": None, "matched_by": "none"}
    if len(cands) == 1:
        return {"company_key": cands[0]["key"],
                "matched_name": cands[0]["name"], "matched_by": "single"}
    if use_llm:
        from backend.core.investsense.intel import llm_pick

        items = [{"name": c.get("name"),
                  "hint": f"{c.get('signals_count') or 0} σήματα · ρόλοι: "
                          + ", ".join((c.get("roles") or {}).keys())}
                 for c in cands]
        res = await llm_pick(f"Αγοραστής (χαρτοφυλάκιο απαιτήσεων): {name}",
                             items, task="gemi")
        if res is not None:
            if res.get("pick_index") is not None:
                c = cands[res["pick_index"]]
                return {"company_key": c["key"], "matched_name": c["name"],
                        "matched_by": "llm", "reason": res.get("reason")}
            return {"company_key": None, "matched_by": "llm_none",
                    "reason": res.get("reason")}
    return {"company_key": None, "matched_by": "none"}


async def enrich_buyers(db: Any, buyers: list[dict[str, Any]]) -> dict[str, int]:
    """Sanctions/risk-direction ΜΟΝΟ στους top-N (bounded!) + awards παντού."""
    from backend.core.investsense.companies import get_company

    order = sorted(range(len(buyers)),
                   key=lambda i: -(float(buyers[i].get("balance_eur") or 0)))
    deep_ids = set(order[:_DEEP_ENRICH_TOP])
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=730)
    deep_done = 0
    for i, b in enumerate(buyers):
        key = b.get("company_key")
        if not key:
            continue
        doc = await get_company(db, key)
        if not doc:
            continue
        afm = str(doc.get("contractor_afm") or "").strip()
        if len(afm) == 9:
            b["public_awards_24m"] = {
                "count": int(await db["awards"].count_documents(
                    {"contractor_afm": afm, "issue_date": {"$gte": since}})),
                "total_eur": None,
            }
        if i not in deep_ids:
            continue
        try:
            from backend.core.investsense.sanctions import screen_name

            hits = await screen_name(db, b["name"], limit=3)
            strong = [h for h in (hits or [])
                      if float(h.get("score") or 0) >= 90]
            b["sanctions"] = ({"hit": True, "name": strong[0].get("name"),
                               "score": strong[0].get("score")}
                              if strong else {"hit": False})
        except Exception:  # noqa: BLE001
            b["sanctions"] = {"hit": None}
        try:
            from backend.core.investsense.risk_direction import \
                company_risk_direction

            rd = await company_risk_direction(db, key)
            if rd:
                b["risk_direction"] = {"level": rd.get("level"),
                                       "label": rd.get("level_label")}
        except Exception:  # noqa: BLE001
            pass
        deep_done += 1
    return {"deep_enriched": deep_done, "total": len(buyers)}


# ── Portfolio analytics (§30, §33) — ΚΑΘΑΡΗ συνάρτηση ────────────────────────

def portfolio_analytics(buyers: list[dict[str, Any]]) -> dict[str, Any]:
    """Totals + concentration (top1/3/5, HHI) + flags. Deterministic."""
    total = sum(float(b.get("balance_eur") or 0) for b in buyers)
    overdue = sum(float(b.get("overdue_eur") or 0) for b in buyers)
    balances = sorted((float(b.get("balance_eur") or 0) for b in buyers),
                      reverse=True)
    top1 = (balances[0] / total) if total and balances else 0.0
    top3 = (sum(balances[:3]) / total) if total else 0.0
    top5 = (sum(balances[:5]) / total) if total else 0.0
    hhi = int(sum((v / total) ** 2 for v in balances) * 10000) if total else 0

    flags: list[dict[str, Any]] = []
    sanc = [b for b in buyers if (b.get("sanctions") or {}).get("hit") is True]
    if sanc:
        flags.append({"code": "sanctions", "severity": "critical",
                      "label": f"🚨 Πιθανό ταίριασμα κυρώσεων: "
                               f"{sanc[0].get('name')} — ΑΜΕΣΟΣ ΕΛΕΓΧΟΣ"})
    if top1 > 0.20:
        flags.append({"code": "concentration_top1", "severity": "warn",
                      "label": f"Συγκέντρωση top-1: {top1 * 100:.0f}% του "
                               "χαρτοφυλακίου (>20%)"})
    if top3 > 0.50:
        flags.append({"code": "concentration_top3", "severity": "warn",
                      "label": f"Συγκέντρωση top-3: {top3 * 100:.0f}% (>50%)"})
    if total and overdue / total > 0.30:
        flags.append({"code": "overdue", "severity": "warn",
                      "label": f"Ληξιπρόθεσμα: {overdue / total * 100:.0f}% "
                               "των απαιτήσεων (>30%)"})
    det = [b for b in buyers
           if (b.get("risk_direction") or {}).get("level") in
           ("deteriorating", "material_deterioration")]
    if det:
        flags.append({"code": "risk_direction", "severity": "warn",
                      "label": f"{len(det)} buyer(s) με επιδεινούμενη/σοβαρή "
                               "κατάσταση (Risk Direction)"})
    return {
        "total_balance_eur": round(total, 2),
        "total_overdue_eur": round(overdue, 2),
        "buyers_count": len(buyers),
        "top1_pct": round(top1 * 100, 1),
        "top3_pct": round(top3 * 100, 1),
        "top5_pct": round(top5 * 100, 1),
        "hhi": hhi,
        "flags": flags,
    }


def portfolio_to_markdown(portfolio: dict[str, Any]) -> str:
    """Deterministic markdown report (→ Word μέσω brief_to_docx)."""
    a = portfolio.get("analytics") or {}
    lines = [
        f"## Σύνοψη", 
        f"- Σύνολο απαιτήσεων: **€{a.get('total_balance_eur', 0):,.0f}** σε "
        f"**{a.get('buyers_count', 0)}** αγοραστές",
        f"- Ληξιπρόθεσμα: €{a.get('total_overdue_eur', 0):,.0f}",
        f"- Συγκέντρωση: top-1 {a.get('top1_pct')}% · top-3 {a.get('top3_pct')}% · "
        f"HHI {a.get('hhi')}",
        "", "## Σημάνσεις",
    ]
    flags = a.get("flags") or []
    lines += [f"- {f['label']}" for f in flags] or ["- Καμία σήμανση."]
    lines += ["", "## Top αγοραστές", ""]
    buyers = sorted(portfolio.get("buyers") or [],
                    key=lambda b: -(float(b.get("balance_eur") or 0)))[:10]
    for b in buyers:
        badges = []
        if (b.get("sanctions") or {}).get("hit"):
            badges.append("🚨ΚΥΡΩΣΕΙΣ")
        if b.get("risk_direction"):
            badges.append(str(b["risk_direction"].get("label")))
        if b.get("public_awards_24m"):
            badges.append(f"δημόσιες αναθέσεις: "
                          f"{b['public_awards_24m'].get('count')}")
        ln = b.get("matched_name") or b.get("name")
        lines.append(f"- **{ln}** — €{float(b.get('balance_eur') or 0):,.0f}"
                     + (f" · {' · '.join(badges)}" if badges else ""))
    lines += ["", f"_{DISCLAIMER}_"]
    return "\n".join(lines)
