"""Bid Simulation — «δεν ξέρω» → «ας προσομοιώσουμε»!

Ο ΣΥΝΟΜΗΤΗΣ: ο χρήστης δίνει ΥΠΟΘΕΣΕΙΣ (παίκτες, τιμή, κόστος!)
→ το engine δίνει: P(win), EV, break-even, σενάρια — ΚΑΘΕ νούμερο
με basis (n, μέθοδος!). Δεν πουλάμε βεβαιότητες — πουλάμε ρίσκο με νούμερα.

Το μοντέλο (διαφανές — OXI black box!):
- base_rate: η «βάση» από τις εκπτώσεις+νίκες της αγοράς (intel_market!)
- πλήθος παικτών: περισσότεροι → μικρότερο P(win)
- θέση τιμής: πόσο κάτω από το median (p25/p75!)
- EV = P*(price-cost) - (1-P)*bid_cost
"""
from __future__ import annotations

import math
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.db.mongo import get_db
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/simulate", tags=["simulate"])


class BidSimRequest(BaseModel):
    value_eur: float = Field(gt=0, description="Εκτιμώμενη αξία διαγωνισμού!")
    cpv: str | None = Field(default=None, max_length=8)
    players: int | None = Field(default=None, ge=1, le=30,
                                description="Πόσοι θα παίξουν (υπόθεση!)")
    your_price_eur: float | None = Field(default=None, gt=0)
    discount_pct: float | None = Field(default=None, ge=0, le=90,
                                       description="Πόσο κάτω από την εκτίμηση!")
    cost_pct: float | None = Field(default=None, ge=1, le=99,
                                   description="Κόστος % της τιμής σου — αν "
                                   "λείπει: από τα ΔΙΚΑ ΣΟΥ έργα (Margin!)")
    bid_cost_eur: float = Field(default=0.0, ge=0,
                                description="Κόστος συμμετοχής (εγγυήσεις, φάκελος!)")
    prep_hours: float | None = Field(default=None, gt=0,
                                     description="Ώρες προετοιμασίας → EV/ώρα!")
    authority: str | None = Field(default=None, max_length=200)


async def _user_cost_pct(db: Any, user_id: Any) -> tuple[float | None, int]:
    """Το ΠΡΑΓΜΑΤΙΚΟ κόστος% του χρήστη από τα έργα του (Margin Sentinel).

    spend/budget σταθμισμένο με budget — «τι κόστος έχεις ιστορικά», όχι
    το στερεότυπο 70%. Χωρίς έργα → None (fallback 70% με σαφή σήμανση).
    """
    projs = await db["margin_projects"].find(
        {"user_id": user_id}, {"name": 1, "budget_eur": 1}).to_list(200)
    if not projs:
        return None, 0
    costs = await db["margin_costs"].aggregate([
        {"$match": {"user_id": user_id}},
        {"$group": {"_id": "$project", "spend": {"$sum": "$total_eur"}}},
        {"$limit": 500},
    ]).to_list(500)
    spend_by = {str(c.get("_id")): float(c.get("spend") or 0) for c in costs}
    tot_b = tot_s = 0.0
    n = 0
    for p in projs:
        b = float(p.get("budget_eur") or 0)
        s = spend_by.get(str(p.get("name"))) or 0.0
        if b > 0 and s > 0:
            tot_b += b
            tot_s += s
            n += 1
    if tot_b <= 0:
        return None, 0
    return round(100.0 * tot_s / tot_b, 1), n


async def _exposure(db: Any, user_id: Any, new_value: float) -> dict[str, Any] | None:
    """Τρέχων «ανοιχτός φόρτος» (έργα Margin) + το νέο bid = νέα έκθεση."""
    projs = await db["margin_projects"].find(
        {"user_id": user_id}, {"budget_eur": 1}).to_list(300)
    if not projs:
        return None
    open_eur = sum(float(p.get("budget_eur") or 0) for p in projs)
    if open_eur <= 0:
        return None
    after = open_eur + float(new_value or 0)
    return {
        "current_open_eur": round(open_eur, -2),
        "projects_n": len(projs),
        "with_new_bid_eur": round(after, -2),
        "increase_pct": round(100.0 * (after / open_eur - 1), 1),
        "note": "Ο ανοιχτός φόρτος σου (έργα) — αν πάρεις αυτό το bid.",
    }


def _p_win(players: int, price_pos: float, base_p25: float,
           base_p75: float) -> tuple[float, list[str]]:
    """P(win) — διαφανής τύπος. Επιστρέφει (p, notes!)."""
    notes = []
    # 1) Πλήθος: το «ουδέτερο» σημείο = 4 παίκτες!
    p = {1: 0.80, 2: 0.60, 3: 0.45, 4: 0.35, 5: 0.28, 6: 0.23}.get(
        players, max(0.05, 0.35 * (4.0 / max(players, 1)) ** 0.8))
    notes.append(f"{players} παίκτες (βάση: {p:.0%})")
    # 2) Θέση τιμής vs αγορά: -20%..+20% → ±0.15!
    adj = max(-0.15, min(0.15, price_pos * 0.0075 * 100 / 100))
    # price_pos = % κάτω από median. Πιο κάτω = πιο ανταγωνιστικός!
    adj = max(-0.15, min(0.15, (price_pos / 10.0) * 0.075))
    p = max(0.03, min(0.95, p + adj))
    notes.append(f"τιμή {price_pos:+.1f}% vs αγορά (διόρθωση {adj:+.0%})")
    return p, notes


@router.get("/history")
async def history(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Το ιστορικό προσομοιώσεων — «τι έτρεξα, με τι υποθέσεις!»"""
    db = get_db()
    docs = await db["simulations"].find(
        {"user_id": user.id}).sort("at", -1).limit(30).to_list(30)
    return {"items": [{
        "id": str(d["_id"]), "at": str(d.get("at"))[:19],
        "value_eur": d.get("value_eur"), "cpv": d.get("cpv"),
        "players": d.get("players"), "price_eur": d.get("price_eur"),
        "p_win": d.get("p_win"), "ev_eur": d.get("ev_eur"),
    } for d in docs]}


@router.post("/monte-carlo")
async def monte_carlo(
    req: BidSimRequest,
    runs: int = 1000,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """🎰 Monte Carlo — 1.000 σενάρια: «πού κυμαίνεται το EV;»"""
    import random

    db = get_db()
    disc = await db["intel_market"].find_one({"_id": "discounts:overall"})
    base = disc or {"median_pct": 0.0, "n": 0}

    if req.your_price_eur:
        price0 = req.your_price_eur
    elif req.discount_pct is not None:
        price0 = req.value_eur * (1 - req.discount_pct / 100)
    else:
        price0 = req.value_eur * (1 + float(base.get("median_pct") or 0) / 100)

    evs: list[float] = []
    wins = 0
    for _ in range(runs):
        # Παίκτες ~ 2-8 (weighted προς το base!)
        players = req.players or random.choices(
            [2, 3, 4, 5, 6, 8], weights=[15, 25, 25, 18, 12, 5])[0]
        if req.players:
            players = max(1, players + random.choice([-1, 0, 0, 1]))
        # Τιμή: ±5% γύρω από τη δική σου (οι άλλοι παίζουν!)
        price = price0 * (1 + random.uniform(-0.05, 0.05))
        price_pos = (price / req.value_eur - 1) * 100
        p, _ = _p_win(max(1, players), price_pos,
                      base.get("p25_pct") or -15, base.get("p75_pct") or 10)
        cost = price * req.cost_pct / 100.0
        ev = p * (price - cost) - (1 - p) * req.bid_cost_eur
        evs.append(ev)
        if random.random() < p:
            wins += 1
    evs.sort()
    n = len(evs)
    return {
        "runs": n,
        "value_eur": req.value_eur,
        "price_base_eur": round(price0, 2),
        "win_rate_pct": round(100.0 * wins / n, 1),
        "ev_p10_eur": round(evs[n // 10], 0),
        "ev_p50_eur": round(evs[n // 2], 0),
        "ev_p90_eur": round(evs[9 * n // 10], 0),
        "ev_loss_prob_pct": round(100.0 * sum(1 for e in evs if e < 0) / n, 1),
        "notes": [
            f"{n} σενάρια: παίκτες 2-8 (σταθμισμένα!), τιμή σου ±5%, "
            f"κόστος {req.cost_pct}%!",
            "p10/p50/p90 = το εύρος του EV — όχι σημείο, χώρος!",
            "Δεν είναι πρόβλεψη — είναι ο ΧΑΡΤΗΣ του ρίσκου σου!",
        ],
    }


@router.post("/bid")
async def simulate_bid(
    req: BidSimRequest,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """🎲 «Ας προσομοιώσουμε» — P(win), EV, break-even, σενάρια!"""
    db = get_db()
    notes: list[str] = []
    disc = await db["intel_market"].find_one({"_id": "discounts:overall"})
    base = disc or {"median_pct": 0.0, "p25_pct": -15.0, "p75_pct": 10.0,
                    "n": 0}
    notes.append(f"βάση εκπτώσεων: n={base.get('n')}, median "
                 f"{base.get('median_pct')}%, p25 {base.get('p25_pct')}%!")

    market = None
    if req.cpv:
        fam = "".join(ch for ch in req.cpv if ch.isdigit())[:2]
        market = await db["intel_market"].find_one({"_id": f"cpv:{fam}"})
        if market:
            notes.append(f"αγορά CPV-{fam}: {market.get('awards_n')} αναθέσεις, "
                         f"{market.get('orgs_n')} φορείς!")

    # 🤖 ML: expected έκπτωση ΓΙΑ ΑΥΤΟΝ τον διαγωνισμό (quantile GBM, ΚΗΜΔΗΣ).
    # Additive — αν λείπει μοντέλο/δεδομένα: None (τίμια αποχή, όχι εικασίες).
    ml_disc = None
    try:
        from backend.core.ml.discount import predict_discount

        ml_disc = await predict_discount(db, cpv=req.cpv,
                                         budget_eur=req.value_eur)
    except Exception:  # noqa: BLE001 — ποτέ δεν σπάει το simulate
        ml_disc = None
    if ml_disc:
        notes.append(
            f"ML έκπτωση v{ml_disc['version']} (n={ml_disc['n_train']}, "
            f"κάλυψη {ml_disc['coverage_pct']}%): p25 {ml_disc['p25_pct']}% · "
            f"median {ml_disc['p50_pct']}% · p75 {ml_disc['p75_pct']}%")

    # Τιμή σου!
    if req.your_price_eur:
        price = req.your_price_eur
    elif req.discount_pct is not None:
        price = req.value_eur * (1 - req.discount_pct / 100)
    else:
        # Default: το median της αγοράς!
        price = req.value_eur * (1 + float(base.get("median_pct") or 0) / 100)
    price_pos = (price / req.value_eur - 1) * 100  # % από την εκτίμηση

    players = req.players or 4

    # 💼 MARGIN→EV: αν δεν δόθηκε cost% → ΤΟ ΠΡΑΓΜΑΤΙΚΟ του χρήστη!
    cost_pct = req.cost_pct
    cost_basis: str | None = None
    if cost_pct is None:
        hist_pct, hist_n = await _user_cost_pct(db, user.id)
        if hist_pct is not None:
            cost_pct = hist_pct
            cost_basis = f"τα {hist_n} έργα σου (Margin Sentinel)"
            notes.append(f"κόστος {hist_pct}% = βάση {cost_basis}!")
        else:
            cost_pct = 70.0
            cost_basis = "default 70% — δήλωσε έργα στο Margin για ακρίβεια"
            notes.append("κόστος default 70% — δήλωσε έργα στο Margin!")
    cost = price * cost_pct / 100.0

    def _case(pl: int) -> dict[str, Any]:
        p, _ = _p_win(pl, price_pos, base.get("p25_pct") or -15,
                      base.get("p75_pct") or 10)
        ev = p * (price - cost) - (1 - p) * req.bid_cost_eur
        return {"players": pl, "p_win": round(p, 3),
                "ev_eur": round(ev, 0),
                "gross_margin_eur": round(price - cost, 0)}

    cases = [_case(pl) for pl in sorted({1, 2, 3, 4, 6, 8, players})]
    main = _case(players)

    # ⏱️ EV/ώρα προετοιμασίας: «αξίζει τον κόπο;» (αν δόθηκαν ώρες)
    ev_per_hour = (round(main["ev_eur"] / req.prep_hours, 1)
                   if req.prep_hours else None)
    if ev_per_hour is not None:
        notes.append(f"EV/ώρα προετοιμασίας: €{ev_per_hour:,.0f} "
                     f"({req.prep_hours:.0f} ώρες)!")

    # 📊 Έκθεση φόρτου: τρέχοντα έργα + αυτό το bid
    exposure = await _exposure(db, user.id, req.value_eur)

    # Break-even: σε ποιο πλήθος παικτών το EV γίνεται 0;
    be_players = None
    for pl in range(1, 21):
        c = _case(pl)
        if c["ev_eur"] <= 0:
            be_players = pl
            break

    # 💾 Αποθήκευση (ιστορικό — «πού θα το δω»!)
    try:
        from datetime import datetime, timezone
        ins = await db["simulations"].insert_one({
            "user_id": user.id, "at": datetime.now(timezone.utc),
            "value_eur": req.value_eur, "cpv": req.cpv,
            "players": players, "price_eur": round(price, 2),
            "p_win": main["p_win"], "ev_eur": main["ev_eur"],
        })
        sim_id = str(ins.inserted_id)
    except Exception:  # noqa: BLE001
        sim_id = None

    return {
        "id": sim_id,
        "assumptions": {
            "value_eur": req.value_eur,
            "your_price_eur": round(price, 2),
            "price_vs_estimate_pct": round(price_pos, 1),
            "cost_pct": cost_pct,
            "cost_basis": cost_basis,
            "bid_cost_eur": req.bid_cost_eur,
            "players": players,
            "prep_hours": req.prep_hours,
        },
        "result": main,
        "ev_per_hour_eur": ev_per_hour,
        "exposure": exposure,
        "scenarios": cases,
        "breakeven_players": be_players,
        "market": {"top_contractors": (market or {}).get("top_contractors", [])[:5],
                   "awards_n": (market or {}).get("awards_n")},
        "ml_discount": ml_disc,
        "notes": notes + [
            "Το μοντέλο = ΔΙΑΦΑΝΕΣ (όχι black box!) — άλλαξε ΥΠΟΘΕΣΕΙΣ και "
            "δες πώς κινείται το EV!",
            "Δεν είναι πρόβλεψη νίκης — είναι χάρτης του ρίσκου σου!",
        ],
    }


class PipelineSimRequest(BaseModel):
    value_eur: float = Field(gt=0, description="Αξία υποψήφιου έργου!")
    cpv: str | None = Field(default=None, max_length=8)
    players: int = Field(default=4, ge=1, le=30,
                         description="Πόσοι αναμένεται να παίξουν!")
    discount_pct: float | None = Field(default=None, ge=0, le=90,
                                       description="Θέση τιμής (κενό = ML/αγορά!)")
    decayed_eur: float = Field(default=0.0, ge=0,
                               description="Ιστορικό pipeline εταιρείας (impact%!)")


@router.post("/pipeline")
async def simulate_pipeline(
    req: PipelineSimRequest,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """📈 Invest-native: «αν η εταιρεία διεκδικήσει — expected award;»

    Ίδια formula P(award) με το /bid (_p_win!) αλλά τα metrics είναι του
    ΕΠΕΝΔΥΤΗ: expected νέα σύμβαση + % επίπτωση — ΟΧΙ margin/cost bidder!
    """
    from backend.core.investsense.pipeline_sim import pipeline_sim_for

    out = await pipeline_sim_for(
        get_db(), value_eur=req.value_eur, cpv=req.cpv,
        players=req.players, discount_pct=req.discount_pct,
        decayed_eur=req.decayed_eur)
    out["notes"] = (out.get("notes") or []) + [
        "Invest view: expected award = P(ανάθεση) × αξία — το margin/cost "
        "του bidder ΔΕΝ έχουν νόημα εδώ!",
        "Σενάριο, όχι βεβαιότητα!",
    ]
    return out
