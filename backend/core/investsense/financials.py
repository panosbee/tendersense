"""InvestSense — Financial Statement Intelligence (V2 §14–16, §22).

**Pipeline** (όλα deterministic εκτός του extraction):
```
ΓΕΜΗ documents → οικονομικά decisions (ισολογισμοί!) → download PDF (4MB!)
  → extract_pdf_text (pdfplumber→pypdf→OCR — ΥΠΑΡΧΕΙ!)
  → «οικονομικές σελίδες» (keyword filter — κόβει τον θόρυβο!)
  → LLM structured extraction (ΔΟΓΜΑ: ΜΟΝΟ από το κείμενο, null αλλιώς!)
  → deterministic ratios (V2 §15 — κάθε τύπος με formula version!)
  → persist (invest_financials — ποτέ δεύτερο download!)
```

**V2 ΚΑΝΟΝΕΣ**:
- §15: «Το LLM δεν κάνει κρίσιμους υπολογισμούς» — οι λόγοι ΥΠΟΛΟΓΙΖΟΝΤΑΙ
  στο Python από τα extracted πεδία, με formula+version καταγεγραμμένα.
- Abstention: άγνωστο πεδίο → null (ΠΟΤΕ εκτίμηση) + ``missing`` λίστα.
- Scale: «ποσά σε χιλιάδες» → μετατροπή σε € **στο Python** (deterministic).
- Disclaimer παντού — extraction από δημόσιο ΓΕΜΗ, ΟΧΙ επενδυτική ανάλυση.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import orjson
from loguru import logger

from backend.core.ai.llm_client import NO_THINKING, get_llm_client
from backend.models.base import utcnow

FINANCIALS_COLLECTION = "invest_financials"
FORMULA_VERSION = "1.1"  # 1.1: interest_coverage με |interest| + min guard
EXTRACTOR_VERSION = "fin-v1"
MIN_INTEREST_EUR = 500.0  # κάτω από αυτό η κάλυψη τόκων = άνευ νοήματος
SCAN_REASON = ("Το έγγραφο της χρήσης δεν περιέχει εξαγώγιμους πίνακες "
               "(πιθανόν σαρωμένο χωρίς text layer) — δοκίμασε άλλη χρήση.")


def _fresh(doc: dict[str, Any], *, days: int = 7) -> bool:
    """Το cached financials doc είναι φρέσκο (extracted_at < days)?"""
    from datetime import datetime, timezone

    ts = doc.get("extracted_at")
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
    elif isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
        except ValueError:
            return False
    else:
        return False
    return (datetime.now(timezone.utc) - ts).days < days

DISCLAIMER = ("AI extraction από δημόσια έγγραφα ΓΕΜΗ — απαιτείται έλεγχος "
              "αναλυτή. ΔΕΝ αποτελεί οικονομική ανάλυση ή επενδυτική συμβουλή.")

# Keywords σελίδων ισολογισμού (φίλτρο θορύβου — 96 σελίδες PDF → λίγες!)
_FIN_KEYWORDS = (
    "ισολογισμ", "κατάσταση αποτελεσμάτων", "αποτελέσματα χρήσεως",
    "σύνολο ενεργητικού", "ίδια κεφάλαια", "κύκλος εργασιών",
    "καθαρή θέση", "υποχρεώσεις", "παθητικό", "ενεργητικό",
    "ταμειακές ροές", "ebitda", "αποθέματα", "απαιτήσεις",
    "σύνολο ιδίων κεφαλαίων", "βραχυπρόθεσμες", "μακροπρόθεσμες",
)

# Formula registry — ΚΑΘΕ λόγος με τύπο + version (V2 §15 / §149).
FORMULAS: dict[str, str] = {
    "gross_margin": "gross_profit / revenue",
    "ebitda_margin": "ebitda / revenue",
    "net_margin": "net_income / revenue",
    "current_ratio": "current_assets / current_liabilities",
    "working_capital": "current_assets - current_liabilities",
    "net_debt": "total_debt - cash",
    "net_debt_ebitda": "(total_debt - cash) / ebitda",
    "debt_equity": "total_debt / equity",
    "interest_coverage": "ebit / interest_expense",
    "roe": "net_income / equity",
    "roa": "net_income / total_assets",
    "free_cash_flow": "operating_cf - capex",
    "receivable_days": "receivables / revenue * 365",
}

SYSTEM_PROMPT = """Είσαι ορκωτός λογιστής-αναλυτής. Σου δίνεται το κείμενο σελίδων από δημόσια έγγραφα ΓΕΜΗ (ενδέχεται να περιέχουν τις οικονομικές καταστάσεις εταιρείας).

ΕΞΑΓΑΓΕ ΑΥΣΤΗΡΑ σε JSON:
{
  "is_financial": bool,
  "year": <έτος χρήσης int ή null>,
  "scale": "EUR" | "thousands" | "millions" | null,
  "company_name": <επωνυμία ή null>,
  "auditor": <ελεγκτική εταιρεία ή null>,
  "income": {"revenue": n|null, "gross_profit": n|null, "ebitda": n|null, "ebit": n|null, "net_income": n|null, "interest_expense": n|null},
  "balance": {"total_assets": n|null, "current_assets": n|null, "inventory": n|null, "receivables": n|null, "cash": n|null, "equity": n|null, "total_debt": n|null, "long_term_debt": n|null, "current_liabilities": n|null},
  "cashflow": {"operating_cf": n|null, "investing_cf": n|null, "financing_cf": n|null, "capex": n|null},
  "evidence": {"revenue": "<αυτούσιο απόσπασμα>", ...}
}

ΚΑΝΟΝΕΣ (αυστηροί):
- ΜΟΝΟ ό,τι αναφέρεται ΡΗΤΑ στο κείμενο — null αλλιώς. ΠΟΤΕ εκτίμηση, ΠΟΤΕ υπολογισμός (οι λόγοι υπολογίζονται αλλού!).
- Αν το έγγραφο ΔΕΝ περιέχει οικονομικές καταστάσεις: {"is_financial": false} και τίποτα άλλο.
- "scale": ψάξε «ποσά σε €», «σε χιλιάδες ευρώ» κ.λπ. — δήλωσέ το, ΜΗΝ κάνεις τη μετατροπή.
- Αρνητικά πρόσημα όπως στο έγγραφο (π.χ. ζημιές αρνητικά).
- "evidence": σύντομο αυτούσιο απόσπασμα (≤120 χαρ.) για κάθε πεδίο που βρήκες.
- Επιστρέφεις ΜΟΝΟ το JSON."""


def _safe_parse_json(content: str) -> dict:
    content = (content or "").strip()
    if content.startswith("```"):
        content = content.strip("`")
        if content.lower().startswith("json"):
            content = content[4:].strip()
    try:
        return orjson.loads(content)
    except Exception:
        return json.loads(content)


def _num(v: Any) -> float | None:
    """Αυστηρή μετατροπή σε αριθμό — ΠΟΤΕ μαντεψιά.

    Guard: strings με ';' = σκουπίδια από πίνακες (π.χ. «61369,3%;;;;»)
    → None. (live artifact: πίνακας της πηγής μπήκε ως τιμή στο extraction!)
    """
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, str) and ";" in v:
        return None
    try:
        f = float(str(v).replace("€", "").replace(".", "")
                  .replace(",", ".").strip()) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


_YEAR_RX = re.compile(r"(20\d\d)")


def find_financial_decisions(documents: dict[str, Any]) -> list[dict[str, Any]]:
    """Οι αποφάσεις που αφορούν οικονομικές καταστάσεις/ισολογισμούς.

    Επιστρέφει ταξινομημένες κατά έτος (νεότερο πρώτο). Deterministic.
    """
    rows: list[dict[str, Any]] = []
    for d in (documents or {}).get("decision") or []:
        blob = " ".join(str(d.get(k) or "") for k in
                        ("summary", "decisionSubject", "assembly"))
        low = blob.lower()
        if not any(k in low for k in ("ισολογισμ", "οικονομικ", "καταστάσ",
                                      "χρήσε", "χρησε")):
            continue
        url = d.get("assemblyDecisionUrl")
        if not url:
            continue
        years = [int(y) for y in _YEAR_RX.findall(blob)]
        year = max(years) if years else None
        rows.append({"year": year, "url": url,
                     "summary": (d.get("summary") or "")[:200],
                     "date": d.get("dateAnnounced")})
    rows.sort(key=lambda r: (r.get("year") or 0), reverse=True)
    if not rows:
        # FALLBACK: decisions ΧΩΡΙΣ τίτλους (ΠΛΑΙΣΙΟ: 68 docs, συχνό στο ΓΕΜΗ!)
        # → τα 3 πιο πρόσφατα υποψήφια· το LLM is_financial φιλτράρει —
        # ΠΟΤΕ τυφλό extraction, ΠΟΤΕ εικασία!
        cands: list[dict[str, Any]] = []
        for d in (documents or {}).get("decision") or []:
            url = d.get("assemblyDecisionUrl")
            if not url:
                continue
            cands.append({"year": None, "url": url,
                          "summary": str(d.get("summary") or "")[:200],
                          "date": d.get("dateAnnounced")})
        cands.sort(key=lambda r: str(r.get("date") or ""), reverse=True)
        rows = cands[:8]
    return rows


def _financial_pages(result: Any, *, max_pages: int = 12,
                     max_chars: int = 60_000) -> str:
    """Κείμενο ΜΟΝΟ από «οικονομικές» σελίδες (φίλτρο θορύβου)."""
    picked: list[str] = []
    total = 0
    for p in getattr(result, "pages", []) or []:
        text = (p.text or "")
        low = text.lower()
        if any(k in low for k in _FIN_KEYWORDS):
            picked.append(f"[ΣΕΛ {getattr(p, 'page_number', '?')}]\n{text}")
            total += len(text)
            if len(picked) >= max_pages or total >= max_chars:
                break
    if not picked:  # fallback: οι πρώτες σελίδες (μπορεί να είναι σαρωμένο)
        for p in (getattr(result, "pages", []) or [])[:6]:
            picked.append(f"[ΣΕΛ {getattr(p, 'page_number', '?')}]\n{p.text}")
            total += len(p.text or "")
            if total >= max_chars:
                break
    return "\n\n".join(picked)[:max_chars]


async def extract_financials_llm(text: str) -> dict[str, Any]:
    """LLM extraction (η ΜΟΝΗ AI κλήση — ΜΟΝΟ εξαγωγή, ποτέ υπολογισμός!)."""
    from backend.config import get_settings

    client = get_llm_client()
    resp = await asyncio.wait_for(
        client.chat.completions.create(
            model=get_settings().llm_model_flash,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "ΚΕΙΜΕΝΟ ΕΓΓΡΑΦΟΥ:\n\n" + text},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
            max_tokens=3000,
            extra_body=NO_THINKING,
        ),
        timeout=180.0,
    )
    return _safe_parse_json(resp.choices[0].message.content or "{}")


_SCALE_MULT = {"EUR": 1.0, "€": 1.0, "euro": 1.0, "euros": 1.0,
               "thousands": 1000.0, "χιλιαδες": 1000.0, "χιλιάδες": 1000.0,
               "thousand": 1000.0, "millions": 1_000_000.0,
               "εκατομμυρια": 1_000_000.0, "εκατομμύρια": 1_000_000.0}


def _metric(value: Any, mult: float) -> float | None:
    n = _num(value)
    return round(n * mult, 2) if n is not None else None


def normalize_statements(payload: dict[str, Any]) -> dict[str, Any]:
    """Καθαρισμός + scale → € (deterministic — §15)."""
    scale_raw = str(payload.get("scale") or "").strip().lower()
    mult = _SCALE_MULT.get(scale_raw, 1.0)
    out: dict[str, Any] = {
        "year": int(payload["year"]) if str(payload.get("year") or "").isdigit()
        else (payload.get("year") if isinstance(payload.get("year"), int)
              else None),
        "scale": scale_raw or "EUR",
        "company_name": (str(payload.get("company_name") or "").strip() or None),
        "auditor": (str(payload.get("auditor") or "").strip() or None),
        "evidence": payload.get("evidence") if isinstance(
            payload.get("evidence"), dict) else {},
    }
    for group in ("income", "balance", "cashflow"):
        src = payload.get(group) if isinstance(payload.get(group), dict) else {}
        out[group] = {k: _metric(v, mult) for k, v in src.items()}
    return out


def correct_year(st: dict[str, Any], src_year: int | None) -> dict[str, Any]:
    """Το έτος της ΠΗΓΗΣ (απόφαση ΓΕΜΗ) υπερισχύει του LLM (pure).

    Live bug: doc «Ισολογισμός Χρήσης 2019» → LLM έβγαλε year=2025!
    """
    extracted = st.get("year")
    if src_year and extracted and int(extracted) != int(src_year):
        st["year"] = int(src_year)
        st["year_extracted"] = extracted
        st["year_corrected"] = True
    elif not extracted and src_year:
        st["year"] = int(src_year)
    return st


def _key_year(key: str | None) -> int | None:
    tail = str(key or "").split(":")[-1]
    return int(tail) if tail.isdigit() else None


def compute_ratios(st: dict[str, Any]) -> dict[str, Any]:
    """Deterministic ratios (V2 §15) — κάθε αποτέλεσμα με formula+inputs."""
    inc = st.get("income") or {}
    bal = st.get("balance") or {}
    cf = st.get("cashflow") or {}

    def g(*vals: Any) -> list[float] | None:
        nums = [v for v in vals]
        return None if any(v is None for v in nums) else [float(v) for v in nums]

    ratios: dict[str, Any] = {}

    def add(name: str, fn, *vals: Any) -> None:
        cleaned = g(*vals)
        if cleaned is None:
            return
        try:
            value = fn(*cleaned)
        except ZeroDivisionError:
            return
        if value is None:
            return
        ratios[name] = {
            "value": round(float(value), 3),
            "formula": FORMULAS[name],
            "formula_version": FORMULA_VERSION,
            "inputs": {str(i): v for i, v in enumerate(cleaned)},
        }

    rev = inc.get("revenue")
    add("gross_margin", lambda a, b: a / b, inc.get("gross_profit"), rev)
    add("ebitda_margin", lambda a, b: a / b, inc.get("ebitda"), rev)
    add("net_margin", lambda a, b: a / b, inc.get("net_income"), rev)
    add("current_ratio", lambda a, b: a / b,
        bal.get("current_assets"), bal.get("current_liabilities"))
    add("working_capital", lambda a, b: a - b,
        bal.get("current_assets"), bal.get("current_liabilities"))
    add("net_debt", lambda a, b: a - b, bal.get("total_debt"), bal.get("cash"))
    if bal.get("total_debt") is not None and bal.get("cash") is not None \
            and inc.get("ebitda") not in (None, 0):
        add("net_debt_ebitda", lambda d, c, e: (d - c) / e,
            bal.get("total_debt"), bal.get("cash"), inc.get("ebitda"))
    add("debt_equity", lambda a, b: a / b, bal.get("total_debt"),
        bal.get("equity"))
    # v1.1: ΚΑΛΥΨΗ ΤΟΚΩΝ με |τόκους| — χωρίς αυτό «-29.4M / -47.9K» έβγαινε
    # ΘΕΤΙΚΟ «61369%» (δύο αρνητικά!). Κάτω από 500€ τόκοι = άνευ νοήματος.
    int_exp = inc.get("interest_expense")
    if int_exp is not None and abs(int_exp) >= MIN_INTEREST_EUR:
        add("interest_coverage", lambda a, b: a / abs(b),
            inc.get("ebit"), int_exp)
    add("roe", lambda a, b: a / b, inc.get("net_income"), bal.get("equity"))
    add("roa", lambda a, b: a / b, inc.get("net_income"),
        bal.get("total_assets"))
    add("free_cash_flow", lambda a, b: a - b, cf.get("operating_cf"),
        cf.get("capex"))
    add("receivable_days", lambda a, b: a / b * 365,
        bal.get("receivables"), rev)

    missing = [name for name in FORMULAS if name not in ratios]
    return {"ratios": ratios, "missing": missing,
            "computed": len(ratios), "available": len(FORMULAS)}


async def analyze_company_financials(db: Any, afm: str, *,
                                     force: bool = False) -> dict[str, Any]:
    """Πλήρης ανάλυση: ΓΕΜΗ → PDF → extraction → ratios (+cache)."""
    from backend.core.investsense import gemi

    afm = str(afm).strip()
    base: dict[str, Any] = {"afm": afm, "disclaimer": DISCLAIMER}

    try:
        from backend.core.investsense.financial_filings import fetch_for_vat

        fr = await fetch_for_vat(db, afm)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Financials] FinancialFilings {} failed: {}", afm, exc)
        fr = None
    if fr:
        st = fr.get("statements") or {}
        calc = compute_ratios(st)
        doc = {
            "key": f"{afm}:{fr.get('year') or 'na'}",
            "afm": afm,
            "found": True,
            "has_financials": True,
            "company_name": fr.get("company_name"),
            "ar_gemi": None,
            "year": fr.get("year"),
            "scale": st.get("scale"),
            "auditor": st.get("auditor"),
            "statements": st,
            "ratios": calc["ratios"],
            "missing": calc["missing"],
            "computed": calc["computed"],
            "available": calc["available"],
            "source": "financialreports",
            "provider": fr.get("provider"),
            "source_url": fr.get("source_url"),
            "source_summary": " ".join(str(x) for x in (
                fr.get("source_filing_type"), fr.get("period_end")) if x),
            "as_of": fr.get("as_of"),
            "period": fr.get("period"),
            "provider_company_id": fr.get("provider_company_id"),
            "provider_isin": fr.get("provider_isin"),
            "extractor_version": "fr-v1",
            "extracted_at": utcnow().isoformat(),
            "disclaimer": fr.get("disclaimer") or DISCLAIMER,
        }
        await db[FINANCIALS_COLLECTION].update_one(
            {"key": doc["key"]}, {"$set": doc}, upsert=True)
        return {**base, **doc}

    # ⚡ CACHE-FIRST ΑΝΑ ΑΦΜ — ΠΡΙΝ από ΚΑΘΕ GEMI κλήση!
    # Live bug: το cache check γινόταν ΜΕΤΑ το gemi.get_company_by_afm
    # (throttle 7/min!) → «cache hit» έπαιρνε 19″+! Οι ισολογισμοί είναι
    # ΕΤΗΣΙΟΙ → 30 μέρες TTL· refresh on demand με force («↻ Ξανά»).
    if not force:
        cached0 = await db[FINANCIALS_COLLECTION].find_one(
            {"afm": afm}, sort=[("extracted_at", -1)])
        if cached0 and _fresh(cached0, days=30):
            st = correct_year(cached0.get("statements") or {},
                              _key_year(cached0.get("key")))
            stale = any((r or {}).get("formula_version") != FORMULA_VERSION
                        for r in (cached0.get("ratios") or {}).values())
            if stale:
                calc = compute_ratios(st)
                await db[FINANCIALS_COLLECTION].update_one(
                    {"_id": cached0["_id"]},
                    {"$set": {"statements": st, "year": st.get("year"),
                              "ratios": calc["ratios"],
                              "missing": calc["missing"],
                              "computed": calc["computed"],
                              "available": calc["available"]}})
                cached0.update({"statements": st, "year": st.get("year"),
                                "ratios": calc["ratios"]})
            base["company_name"] = cached0.get("company_name")
            base["ar_gemi"] = cached0.get("ar_gemi")
            cached0["year"] = st.get("year") or cached0.get("year")
            if (cached0.get("computed") or 0) == 0:
                cached0["reason"] = SCAN_REASON
            cached0["id"] = str(cached0.pop("_id", ""))
            return {**base, **{k: v for k, v in cached0.items()
                               if k != "key"}}

    company = await gemi.get_company_by_afm(afm)
    if not company:
        return {**base, "found": False, "reason": "Δεν βρέθηκε στο ΓΕΜΗ."}
    ar = str(company.get("arGemi") or "")
    base["company_name"] = company.get("coNameEl")
    base["ar_gemi"] = ar

    docs = await gemi.get_documents(ar)
    decisions = find_financial_decisions(docs or {})
    if not decisions:
        return {**base, "found": True, "has_financials": False,
                "reason": "Δεν εντοπίστηκαν οικονομικές καταστάσεις στη μερίδα."}

    # Δοκίμασε έως 3 υποψήφια PDF (fallback decisions χωρίς τίτλους!) —
    # το is_financial του LLM φιλτράρει· ΠΟΤΕ τυφλό extraction/εικασία.
    from backend.core.ingestion.pdf_extractor import extract_pdf_text

    latest = None
    payload = None
    for cand in decisions[:8]:
        pdf = await gemi.download_document(cand["url"])
        if not pdf:
            continue
        res = extract_pdf_text(pdf, max_pages=80)
        text = _financial_pages(res)
        got = await extract_financials_llm(text)
        if got.get("is_financial"):
            latest = cand
            payload = got
            break
    if latest is None or payload is None:
        return {**base, "found": True, "has_financials": True,
                "reason": "Κανένα από τα τελευταία έγγραφα δεν "
                          "αναγνωρίστηκε ως οικονομικές καταστάσεις."}

    cache_key = f"{afm}:{latest.get('year') or 'na'}"
    st = normalize_statements(payload)
    st = correct_year(st, latest.get("year"))
    calc = compute_ratios(st)
    if not calc["computed"]:
        base["reason"] = SCAN_REASON
    doc = {
        "key": cache_key,
        "afm": afm,
        "found": True,
        "has_financials": True,
        "company_name": base.get("company_name") or st.get("company_name"),
        "ar_gemi": ar,
        "year": st.get("year"),
        "scale": st.get("scale"),
        "auditor": st.get("auditor"),
        "statements": st,
        "ratios": calc["ratios"],
        "missing": calc["missing"],
        "computed": calc["computed"],
        "available": calc["available"],
        "source_url": latest["url"],
        "source_summary": latest.get("summary"),
        "extractor_version": EXTRACTOR_VERSION,
        "extracted_at": utcnow().isoformat(),
        "disclaimer": DISCLAIMER,
    }
    await db[FINANCIALS_COLLECTION].update_one(
        {"key": cache_key}, {"$set": doc}, upsert=True)
    out = dict(doc)
    out.pop("key", None)
    return {**base, **out}
