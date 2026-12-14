"""📈 ΧΑΑ daily closes — για τις verified εισηγμένες του data/xaa_listed.json.

Πηγές: yfinance batch (1 batch request για ΟΛΟΥΣ — primary) → EODHD per-ticker
fallback (max 5 calls/run — free tier!). ΠΟΤΕ real-time, ΠΟΤΕ πρόβλεψη: μόνο
daily close + μεταβολές + z-score 20ημ. Join με τον γράφο μέσω ΑΦΜ.
"""
from __future__ import annotations

import json
import logging
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_LISTING = (Path(__file__).resolve().parents[3]
            / "data" / "xaa_listed.json")
BARS_COLLECTION = "market_price_bars"
QUOTES_COLLECTION = "market_quotes"
Z_WINDOW = 20
SPARK_BARS = 20
EODHD_FALLBACK_MAX = 5


def load_listing() -> list[dict[str, Any]]:
    """Τα verified ζεύγη ticker↔ΑΦΜ (static seed — αλλάζει σπάνια!)."""
    try:
        doc = json.loads(_LISTING.read_text(encoding="utf-8"))
        return [r for r in doc.get("listed") or [] if r.get("ticker")]
    except Exception as exc:  # noqa: BLE001 — ποτέ δεν σπάει job
        logger.warning("xaa listing load failed: %s", exc)
        return []


def compute_metrics(closes: list[float]) -> dict[str, Any] | None:
    """Pure: close + %1/5/20ημ + z-score 20ημ (χωρίς το τελευταίο bar!).

    z = (last − μέσος 20 προηγούμενων) / τυπική απόκλιση. Χρειάζονται ≥10
    bars αλλιώς z=None (τίμια αποχή — όχι εικασίες!).
    """
    vals = [float(c) for c in closes if c and float(c) > 0]
    if not vals:
        return None
    last = vals[-1]

    def _pct(n: int) -> float | None:
        if len(vals) > n and vals[-1 - n] > 0:
            return round((last / vals[-1 - n] - 1) * 100, 2)
        return None

    window = vals[-(Z_WINDOW + 1):-1]
    z = None
    avg = None
    if len(window) >= 10:
        avg = sum(window) / len(window)
        sd = statistics.pstdev(window)
        if sd > 0:
            z = round((last - avg) / sd, 2)
    return {
        "last_close": round(last, 4),
        "pct_1d": _pct(1), "pct_5d": _pct(5), "pct_20d": _pct(20),
        "z20": z, "avg20": round(avg, 4) if avg is not None else None,
        "n_bars": len(vals),
    }


def fetch_yahoo_daily(
    tickers: list[str], period: str = "3mo",
) -> dict[str, list[tuple[str, float]]]:
    """Batch κατέβασμα για ΟΛΟΥΣ (1 request!) — {ticker: [(date, close)]}."""
    out: dict[str, list[tuple[str, float]]] = {}
    if not tickers:
        return out
    try:
        import yfinance as yf
    except Exception:  # noqa: BLE001
        logger.warning("yfinance not installed — EODHD fallback only")
        return out
    syms = [t + ".AT" for t in tickers]
    try:
        df = yf.download(syms, period=period, interval="1d",
                         group_by="ticker", progress=False, threads=True,
                         auto_adjust=False)
    except Exception as exc:  # noqa: BLE001
        logger.warning("yahoo batch failed: %s", exc)
        return out
    if df is None or getattr(df, "empty", True):
        return out
    for t in tickers:
        sym = t + ".AT"
        try:
            if len(syms) == 1:
                col = df["Close"]
            else:
                col = df[sym]["Close"] if sym in df.columns.get_level_values(
                    0) else df["Close"]
            series: list[tuple[str, float]] = []
            for idx, v in col.dropna().items():
                try:
                    d = idx.date().isoformat() if hasattr(idx, "date") \
                        else str(idx)[:10]
                    series.append((d, float(v)))
                except Exception:  # noqa: BLE001
                    continue
            if series:
                out[t] = series
        except Exception:  # noqa: BLE001
            continue
    return out


async def fetch_eodhd_daily(
    tickers: list[str], limit: int = EODHD_FALLBACK_MAX,
) -> dict[str, list[tuple[str, float]]]:
    """EODHD fallback (free tier: λίγες κλήσεις! ΜΟΝΟ για αποτυχίες)."""
    out: dict[str, list[tuple[str, float]]] = {}
    try:
        from backend.config import get_settings

        key = (get_settings().eodhd_api_key or "").strip()
    except Exception:  # noqa: BLE001
        key = ""
    if not key:
        return out
    try:
        import httpx
    except Exception:  # noqa: BLE001
        return out
    frm = (date.today() - timedelta(days=120)).isoformat()
    async with httpx.AsyncClient(timeout=25) as c:
        for t in tickers[:limit]:
            try:
                r = await c.get(f"https://eodhd.com/api/eod/{t}.AT",
                                params={"api_token": key, "fmt": "json",
                                        "period": "d", "from": frm})
                rows = r.json() if r.status_code == 200 else []
                series: list[tuple[str, float]] = []
                if isinstance(rows, list):
                    for row in rows:
                        v = row.get("adjusted_close") or row.get("close")
                        d = str(row.get("date") or "")[:10]
                        if v and d:
                            series.append((d, float(v)))
                if series:
                    out[t] = series
            except Exception:  # noqa: BLE001
                continue
    return out


async def sync_daily_prices(db: Any) -> dict[str, Any]:
    """Μία φορά/ημέρα (18:10): yahoo batch → EODHD fallback (μόνο αποτυχίες)."""
    listing = load_listing()
    tickers = [r["ticker"] for r in listing]
    if not tickers:
        return {"quotes": 0, "failed": [], "skipped": "no listing"}

    fetched = fetch_yahoo_daily(tickers)
    missing = [t for t in tickers if t not in fetched]
    if missing:
        fetched.update(await fetch_eodhd_daily(missing))

    now = datetime.now(timezone.utc)
    quotes = 0
    failed: list[str] = []
    bar_ops: list[Any] = []
    try:
        from pymongo import UpdateOne
    except Exception:  # noqa: BLE001
        UpdateOne = None  # type: ignore[assignment,misc]

    for row in listing:
        t = row["ticker"]
        series = fetched.get(t)
        if not series:
            failed.append(t)
            continue
        series.sort(key=lambda x: x[0])
        closes = [c for _d, c in series]
        m = compute_metrics(closes)
        if not m:
            failed.append(t)
            continue
        quotes += 1
        last_date, last_close = series[-1]
        if UpdateOne is not None:
            for d, c in series[-SPARK_BARS * 3:]:
                bar_ops.append(UpdateOne(
                    {"ticker": t, "date": d},
                    {"$set": {"ticker": t, "date": d,
                              "close": round(c, 4),
                              "updated_at": now}}, upsert=True))
        await db[QUOTES_COLLECTION].update_one(
            {"provider_ticker": t},
            {"$set": {
                "ticker": row.get("display_ticker") or t,
                "provider_ticker": t,
                "afm": row.get("afm") or "",
                "name": row.get("name") or "",
                "matched_name": row.get("matched_name") or "",
                "isin": row.get("isin") or "",
                "last_date": last_date, "last_close": m["last_close"],
                "pct_1d": m["pct_1d"], "pct_5d": m["pct_5d"],
                "pct_20d": m["pct_20d"], "z20": m["z20"],
                "avg20": m["avg20"], "n_bars": m["n_bars"],
                "spark": [round(c, 4) for c in closes[-SPARK_BARS:]],
                "updated_at": now,
            }},
            upsert=True)

    if bar_ops:
        try:
            await db[BARS_COLLECTION].bulk_write(bar_ops, ordered=False)
        except Exception as exc:  # noqa: BLE001
            logger.warning("price bars bulk failed: %s", exc)

    return {"quotes": quotes, "failed": sorted(failed),
            "fetched": len(fetched), "at": now.isoformat()}
