"""core/investsense/financials_history.py — 4ετής σειρά (yfinance, cache 7d)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

HISTORY = "invest_financials_history"
CACHE_DAYS = 7
HISTORY_VERSION = 1

DISCLAIMER = ("Ιστορικά δημοσιευμένων οικονομικών καταστάσεων (ενοποιημένα "
              "όπου υπάρχουν) — όχι πρόβλεψη. Επιβεβαίωση με τις επίσημες "
              "καταστάσεις της εταιρείας.")


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out:  # NaN
        return None
    return out


def _pick(frame: Any, names: tuple[str, ...]) -> dict[Any, float]:
    """Πρώτη διαθέσιμη γραμμή από το DataFrame → {column: value}."""
    if frame is None or getattr(frame, "empty", True):
        return {}
    index = {str(i): i for i in frame.index}
    for name in names:
        key = index.get(name)
        if key is None:
            continue
        row = frame.loc[key]
        return {col: _num(val) for col, val in row.items()
                if _num(val) is not None}
    return {}


def fetch_annual(ticker: str) -> dict[str, Any]:
    """yfinance annual statements (income 4y + balance 5y) — blocking."""
    import yfinance as yf

    t = yf.Ticker(ticker)
    income = t.income_stmt
    balance = t.balance_sheet
    revenue = _pick(income, ("Total Revenue", "Operating Revenue"))
    ebitda = _pick(income, ("EBITDA", "Normalized EBITDA"))
    net_income = _pick(income, ("Net Income", "Net Income Common Stockholders"))
    debt = _pick(balance, ("Total Debt",))
    cash = _pick(balance, (
        "Cash And Cash Equivalents",
        "Cash Cash Equivalents And Short Term Investments"))
    years = sorted({getattr(c, "year", None) or str(c)[:4]
                    for c in income.columns}, reverse=True)
    rows: list[dict[str, Any]] = []
    for year in years:
        col = next((c for c in income.columns
                    if (getattr(c, "year", None) or str(c)[:4]) == year), None)
        if col is None:
            continue
        rows.append({
            "year": int(year),
            "revenue": revenue.get(col),
            "ebitda": ebitda.get(col),
            "net_income": net_income.get(col),
            "total_debt": debt.get(col),
            "cash": cash.get(col),
        })
    return {"ticker": ticker, "rows": rows}


def compute_series(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure: margins, YoY growth, CAGR (παλαιότερο→νεότερο)."""
    clean = [r for r in rows if r.get("year") and any(
        _num(r.get(k)) is not None for k in (
            "revenue", "ebitda", "net_income", "total_debt", "cash"))]
    clean.sort(key=lambda r: r["year"])
    series = []
    prev_rev = None
    for row in clean:
        rev = _num(row.get("revenue"))
        ebitda = _num(row.get("ebitda"))
        net = _num(row.get("net_income"))
        series.append({
            "year": int(row["year"]),
            "revenue": rev,
            "ebitda": ebitda,
            "net_income": net,
            "total_debt": _num(row.get("total_debt")),
            "cash": _num(row.get("cash")),
            "ebitda_margin": (round(ebitda / rev, 4)
                              if rev and ebitda is not None and rev > 0
                              else None),
            "net_margin": (round(net / rev, 4)
                           if rev and net is not None and rev > 0 else None),
            "revenue_growth": (round((rev - prev_rev) / prev_rev, 4)
                               if rev and prev_rev and prev_rev > 0 and
                               prev_rev != 0 else None),
        })
        if rev:
            prev_rev = rev
    with_rev = [s for s in series if s.get("revenue")]
    cagr = None
    if len(with_rev) >= 2:
        first, last = with_rev[0], with_rev[-1]
        years = last["year"] - first["year"]
        if years > 0 and first["revenue"] > 0 and last["revenue"] > 0:
            cagr = round((last["revenue"] / first["revenue"]) ** (1 / years) - 1, 4)
    return {
        "years": [s["year"] for s in series],
        "series": series,
        "cagr": cagr,
        "span_years": (series[-1]["year"] - series[0]["year"] + 1
                       if series else 0),
    }


def _as_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


async def get_history(db: Any, afm: str, *, force: bool = False) -> dict[str, Any]:
    from backend.core.market.prices import load_listing

    vat = str(afm or "").strip()
    base: dict[str, Any] = {"afm": vat, "version": HISTORY_VERSION,
                            "disclaimer": DISCLAIMER}
    if not vat:
        return {**base, "found": False, "reason": "Κενό ΑΦΜ."}
    row = next((r for r in load_listing() if str(r.get("afm")) == vat), {})
    ticker = row.get("ticker")
    if not ticker:
        return {**base, "found": False, "listed": False,
                "reason": "Η εταιρεία δεν είναι στο μητρώο εισηγμένων — "
                          "ιστορικά διαθέσιμα μόνο για εισηγμένες."}
    if not force:
        cached = await db[HISTORY].find_one({"afm": vat})
        fetched = _as_dt((cached or {}).get("fetched_at"))
        if (cached and fetched
                and cached.get("version") == HISTORY_VERSION
                and datetime.now(timezone.utc) - fetched <
                timedelta(days=CACHE_DAYS)):
            return {**base, **{k: v for k, v in cached.items()
                               if k not in ("_id", "afm")}}
    symbol = ticker if "." in ticker else f"{ticker}.AT"
    try:
        fetched_data = await asyncio.to_thread(fetch_annual, symbol)
    except Exception as exc:  # noqa: BLE001
        return {**base, "found": False, "listed": True, "ticker": ticker,
                "error": type(exc).__name__,
                "reason": "Αποτυχία ανάκτησης ιστορικών — δοκίμασε ξανά."}
    calc = compute_series(fetched_data.get("rows") or [])
    if not calc["series"]:
        return {**base, "found": False, "listed": True, "ticker": ticker,
                "reason": "Δεν επιστράφηκαν ετήσιες καταστάσεις."}
    doc = {
        "afm": vat, "ticker": ticker, "symbol": symbol, "found": True,
        "version": HISTORY_VERSION, **calc,
        "note": ("Έτη από δημοσιευμένες ετήσιες καταστάσεις (έως 5). "
                 "Κενά όπου δεν δημοσιεύονται."),
        "fetched_at": datetime.now(timezone.utc),
    }
    await db[HISTORY].update_one({"afm": vat}, {"$set": doc}, upsert=True)
    return {**base, **{k: v for k, v in doc.items() if k != "afm"}}
