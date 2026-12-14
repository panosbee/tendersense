"""📐 Merton Distance-to-Default — για εισηγμένες με διαθέσιμο debt.

Μοντέλο Merton (1974): η μετοχή = call option στα assets της εταιρείας
(strike = debt, λήξη = ορίζοντας). Λύνουμε 2 εξισώσεις για 2 αγνώστους
(V asset value, σ_V asset volatility):

    E = V·N(d1) − D·e^(−rT)·N(d2)
    σ_E = (V/E)·N(d1)·σ_V

    d1 = [ln(V/D) + (r + σ_V²/2)·T] / (σ_V·√T)
    d2 = d1 − σ_V·√T

    DD = [ln(V/D) + (r − σ_V²/2)·T] / (σ_V·√T)
    PD = N(−DD)   ← risk-neutral πιθανότητα, ΟΧΙ credit rating!

Pure, χωρίς εξαρτήσεις (Newton-Raphson, math.erf). Fail-honest: όταν
λείπουν shares/debt/τιμές → None με αιτία, ΠΟΤΕ εικασία.
"""
from __future__ import annotations

import math
from statistics import pstdev
from typing import Any

TRADING_DAYS = 252
MIN_BARS = 20
VOL_WINDOW = 60


def _norm_cdf(x: float) -> float:
    """Τυπική κανονική CDF — math.erf, χωρίς scipy."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def annualized_volatility(closes: list[float],
                          window: int = VOL_WINDOW) -> float | None:
    """Ετησιοποιημένη μεταβλητότητα από daily closes (log returns)."""
    vals = [float(c) for c in closes if c and float(c) > 0]
    if len(vals) < MIN_BARS:
        return None
    vals = vals[-(window + 1):]
    rets: list[float] = []
    for prev, cur in zip(vals, vals[1:], strict=False):
        rets.append(math.log(cur / prev))
    if len(rets) < MIN_BARS - 1:
        return None
    sd = pstdev(rets)
    return sd * math.sqrt(TRADING_DAYS) if sd > 0 else None


def merton_dd(
    equity_value: float,
    equity_vol: float,
    debt: float,
    *,
    risk_free: float = 0.03,
    horizon: float = 1.0,
    max_iter: int = 200,
    tol: float = 1e-8,
) -> dict[str, Any] | None:
    """Distance to Default + PD (risk-neutral). None αν δεν έχει νόημα."""
    E = float(equity_value or 0)
    D = float(debt or 0)
    sE = float(equity_vol or 0)
    T = float(horizon or 1.0)
    if E <= 0 or D <= 0 or sE <= 0 or T <= 0:
        return None
    r = float(risk_free)
    disc = math.exp(-r * T)
    V = E + D * disc  # αρχική εκτίμηση
    sV = sE * E / (E + D)  # αρχική εκτίμηση (levered vol)
    sqrt_t = math.sqrt(T)
    converged = False
    for _ in range(max_iter):
        if V <= 0 or sV <= 0:
            return None
        d1 = (math.log(V / D) + (r + 0.5 * sV * sV) * T) / (sV * sqrt_t)
        d2 = d1 - sV * sqrt_t
        n_d1 = _norm_cdf(d1)
        if n_d1 < 1e-12:
            return None
        e_calc = V * n_d1 - D * disc * _norm_cdf(d2)
        sV_new = sE * E / (V * n_d1)
        v_new = V - (e_calc - E) / n_d1
        if v_new <= 0 or sV_new <= 0:
            return None
        if abs(v_new - V) / max(V, 1e-9) < tol:
            V, sV = v_new, sV_new
            converged = True
            break
        V, sV = v_new, sV_new
    if not converged:
        return None
    d1 = (math.log(V / D) + (r + 0.5 * sV * sV) * T) / (sV * sqrt_t)
    d2 = d1 - sV * sqrt_t
    dd = (math.log(V / D) + (r - 0.5 * sV * sV) * T) / (sV * sqrt_t)
    pd_ = _norm_cdf(-dd)
    if not math.isfinite(dd) or not math.isfinite(pd_):
        return None
    return {
        "equity_value": round(E, 2),
        "debt": round(D, 2),
        "asset_value": round(V, 2),
        "equity_vol": round(sE, 4),
        "asset_vol": round(sV, 4),
        "risk_free": r,
        "horizon_years": T,
        "d1": round(d1, 4),
        "d2": round(d2, 4),
        "distance_to_default": round(dd, 2),
        "probability_of_default": round(pd_, 4),
    }


def merton_from_market(
    price: float | None,
    shares: int | None,
    closes: list[float],
    total_debt: float | None,
    *,
    risk_free: float = 0.03,
    horizon: float = 1.0,
) -> dict[str, Any]:
    """Wrapper για production data: None-λόγοι αντί σιωπής."""
    if not price or float(price) <= 0:
        return {"available": False, "reason": "λείπει τιμή μετοχής"}
    if not shares or int(shares) <= 0:
        return {"available": False,
                "reason": "λείπουν μετοχές σε κυκλοφορία (shares)"}
    if not closes or len(closes) < MIN_BARS:
        return {"available": False,
                "reason": f"λιγότερα από {MIN_BARS} bars"}
    vol = annualized_volatility(closes)
    if vol is None:
        return {"available": False, "reason": "μη υπολογίσιμη μεταβλητότητα"}
    equity = float(price) * int(shares)
    if total_debt is None:
        return {"available": False, "reason": "λείπει debt (ισολογισμός ΓΕΜΗ)",
                "equity_value": round(equity, 2)}
    out = merton_dd(equity, vol, float(total_debt),
                    risk_free=risk_free, horizon=horizon)
    if out is None:
        return {"available": False, "reason": "το μοντέλο δεν συνέκλινε",
                "equity_value": round(equity, 2)}
    out["available"] = True
    out["is_deterministic"] = True
    out["note"] = ("Risk-neutral πιθανότητα (Merton 1974) — ΔΕΝ είναι "
                   "πιστοληπτική αξιολόγηση· βασίζεται σε τιμή/μεταβλητότητα/"
                   "debt και ορίζοντα 1 έτους.")
    return out

async def merton_for_company(db: Any, afm: str) -> dict[str, Any]:
    """Production gatherer: listing(share/price) + bars + financials(debt).

    Fail-honest: κάθε έλλειψη επιστρέφεται με ρητή αιτία.
    """
    from backend.core.market.prices import load_listing

    vat = str(afm or "").strip()
    row = next((r for r in load_listing() if str(r.get("afm")) == vat), {})
    ticker = row.get("ticker")
    shares = row.get("shares")
    quote = await db["market_quotes"].find_one({"afm": vat}) if vat else None
    if not quote and ticker:
        quote = await db["market_quotes"].find_one({"ticker": ticker})
    quote = quote or {}
    price = quote.get("last_close")
    ticker = ticker or quote.get("ticker")
    closes: list[float] = []
    if ticker:
        async for b in db["market_price_bars"].find(
                {"ticker": ticker}, {"_id": 0, "close": 1}
        ).sort("date", -1).limit(VOL_WINDOW + 1):
            if b.get("close"):
                closes.append(float(b["close"]))
    closes.reverse()
    fin = None
    if vat:
        fin = await db["invest_financials"].find_one(
            {"afm": vat}, sort=[("year", -1)])
    bal = ((fin or {}).get("statements") or {}).get("balance") or {}
    # Debt fallback hierarchy (fail-honest με ρητή πηγή):
    # total_debt → long_term_debt → total liabilities (total_assets − equity)
    debt = bal.get("total_debt")
    debt_source = "total_debt"
    if debt is None and bal.get("long_term_debt") is not None:
        debt = bal.get("long_term_debt")
        debt_source = "long_term_debt"
    if debt is None:
        ta, eq = bal.get("total_assets"), bal.get("equity")
        if ta is not None and eq is not None and float(ta) > float(eq):
            debt = float(ta) - float(eq)
            debt_source = "total_liabilities (proxy)"
    out = merton_from_market(price, shares, closes, debt)
    out.update({
        "afm": vat, "ticker": ticker, "shares": shares,
        "price": price, "debt": debt, "debt_source": debt_source,
        "financial_year": (fin or {}).get("year"),
        "bars": len(closes),
    })
    return out
