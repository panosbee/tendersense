"""Indicative Opportunity Value — το τίμιο μοντέλο αξίας μιας ευκαιρίας.

ΣΧΕΔΙΑΣΤΙΚΟΙ ΚΑΝΟΝΕΣ (production):
1. Κανένα γυμνό ποσοστό. Κάθε αριθμός έχει n, πηγή ΚΑΙ αβεβαιότητα.
2. Το P(επιλεξιμότητας) ΔΕΝ είναι readiness. Είναι ταξινόμηση τριών
   επιπέδων από πραγματικούς blockers (compliance), με ξεχωριστά
   evidence coverage και operational readiness.
3. Το P(νίκης) είναι posterior με prior αγνωσίας (Beta(1,1)) + συχνότητες
   νικών της οικογένειας CPV — shrinkage, 95% CI. Μέχρι n≥5: κλειστό.
4. Τα οικονομικά μπαίνουν ΑΠΟ ΤΟΝ ΧΡΗΣΤΗ (κόστη, περιθώριο, χρηματοδότηση,
   ρίσκο εκτέλεσης). Defaults επιτρέπονται ΜΟΝΟ με ρητή σήμανση
   «δεν έχει οριστεί από τον χρήστη».
5. Το αποτέλεσμα ονομάζεται Indicative Opportunity Value — βαθμονομούμενο,
   όχι στατιστική βεβαιότητα.

Φόρμουλα:
  EV = P(publication) × E[P(win|eligible, scenario)] × gross_profit
       − bid_cost − financing_cost − execution_risk
"""
from __future__ import annotations

import math
from typing import Any

PRIOR_ALPHA = 1.0
PRIOR_BETA = 1.0
MIN_BENCHMARK_N = 5


# ── Στατιστική ─────────────────────────────────────────────────────────

def wilson_interval(p: float, n: float, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval — σωστό CI για μικρά n (χωρίς scipy)."""
    if n <= 0:
        return 0.0, 1.0
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom
    return max(0.0, centre - margin), min(1.0, centre + margin)


def posterior_win_probability(wins: int, trials: int) -> dict[str, float]:
    """Beta-binomial posterior με prior αγνωσίας Beta(1,1).

    Επιστρέφει: mean (posterior), ci95_low, ci95_high, shrinkage —
    διαφανές: «σε N παρόμοιες, K νίκες» + εύρος αβεβαιότητας.
    """
    alpha = PRIOR_ALPHA + wins
    beta = PRIOR_BETA + trials - wins
    mean = alpha / (alpha + beta)
    # Wilson πάνω στο posterior (n_eff = trials + prior mass) για το CI
    n_eff = trials + PRIOR_ALPHA + PRIOR_BETA
    lo, hi = wilson_interval(mean, n_eff)
    return {
        "mean": round(mean, 3),
        "ci95_low": round(lo, 3),
        "ci95_high": round(hi, 3),
        "prior": f"Beta({PRIOR_ALPHA:g},{PRIOR_BETA:g})",
        "wins": int(wins),
        "trials": int(trials),
    }


# ── Επιλεξιμότητα ──────────────────────────────────────────────────────

ELIGIBILITY_LEVELS = ("eligible", "uncertain", "ineligible")


def classify_eligibility(
    blockers: list[dict[str, str]],
    compliance_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Ταξινόμηση επιλεξιμότητας από πραγματικά ευρήματα — ΟΧΙ από readiness.

    - mandatory gap στο compliance matrix → ineligible
    - άλλα compliance gaps / έλλειψη πιστοποιητικών → uncertain
    - κανένα σχετικό blocker → eligible
    """
    reasons: list[str] = []
    level = "eligible"

    mandatory_gaps = 0
    other_gaps = 0
    for r in compliance_rows or []:
        status = str(r.get("status", "")).lower()
        # ΜΟΝΟ «missing» = ρητά υποχρεωτική απαίτηση χωρίς τεκμηρίωση.
        # «needs_review»/legacy «gap/fail» = ατεκμηρίωτο, όχι απόρριψη.
        if status == "missing":
            severity = str(r.get("severity") or r.get("kind") or "").lower()
            if severity in ("mandatory", "υποχρεωτικό", "critical") or not severity:
                mandatory_gaps += 1
            else:
                other_gaps += 1

    if mandatory_gaps > 0:
        level = "ineligible"
        reasons.append(f"{mandatory_gaps} αποκλειστική(ές) απαίτηση(εις) στο compliance matrix")
    else:
        for b in blockers:
            if b.get("kind") == "no_certifications":
                level = "uncertain"
                reasons.append("κανένα συνδεδεμένο πιστοποιητικό (CE/ISO) στα σχετικά προϊόντα")
        if other_gaps > 0:
            if level != "ineligible":
                level = "uncertain"
            reasons.append(f"{other_gaps} κενά συμμόρφωσης στη διακήρυξη")

    return {
        "status": level,
        "reasons": reasons,
        "basis": "compliance matrix + πιστοποιητικά καταλόγου — ΟΧΙ πληρότητα KB",
    }


# ── Οικονομικά ─────────────────────────────────────────────────────────

DEFAULT_MARGIN_PCT = 10.0
DEFAULT_BID_COST_PCT = 2.0
DEFAULT_EXECUTION_RISK_PCT = 2.0
DEFAULT_FINANCING_RATE_PCT = 8.0  # ετήσιο κόστος κεφαλαίου
FINANCING_GRACE_DAYS = 60  # πληρωμή πριν από αυτό: μηδενικό κόστος χρηματοδότησης


def _user_value(economics: dict[str, Any] | None, key: str, default: float) -> tuple[float, bool]:
    """Επιστρέφει (value, user_set). Defaults σημαίνονται ρητά μέσω του flag."""
    if not economics:
        return default, False
    if not economics.get(f"{key}_user_set", False):
        return default, False
    try:
        return float(economics[key]), True
    except (TypeError, ValueError, KeyError):
        return default, False


def compute_economics(
    *,
    median_value_eur: float,
    payment_days: float | None,
    economics: dict[str, Any] | None,
) -> dict[str, Any]:
    margin_pct, margin_set = _user_value(economics, "margin_pct", DEFAULT_MARGIN_PCT)
    bid_pct, bid_set = _user_value(economics, "bid_cost_pct", DEFAULT_BID_COST_PCT)
    exec_pct, exec_set = _user_value(economics, "execution_risk_pct", DEFAULT_EXECUTION_RISK_PCT)
    fin_rate_pct, fin_set = _user_value(economics, "financing_rate_pct", DEFAULT_FINANCING_RATE_PCT)

    gross_profit = median_value_eur * margin_pct / 100.0
    bid_cost = median_value_eur * bid_pct / 100.0
    execution_risk = median_value_eur * exec_pct / 100.0
    financing_cost = 0.0
    financing_days = 0
    if payment_days and payment_days > FINANCING_GRACE_DAYS:
        financing_days = payment_days - FINANCING_GRACE_DAYS
        financing_cost = median_value_eur * (fin_rate_pct / 100.0) * (financing_days / 365.0)

    def _field(value: float, pct: float, user_set: bool) -> dict[str, Any]:
        return {
            "value_eur": round(value, 2),
            "pct": round(pct, 2),
            "user_set": user_set,
            "note": None if user_set else "DEFAULT — δεν έχει οριστεί από τον χρήστη",
        }

    return {
        "margin_pct": margin_pct,
        "margin_user_set": margin_set,
        "gross_profit_eur": round(gross_profit, 2),
        "bid_cost": _field(bid_cost, bid_pct, bid_set),
        "execution_risk": _field(execution_risk, exec_pct, exec_set),
        "financing_cost": {
            "value_eur": round(financing_cost, 2),
            "days_over_grace": round(financing_days, 0),
            "rate_pct_annual": fin_rate_pct,
            "user_set": fin_set,
            "note": (
                f"χρηματοδότηση {financing_days:.0f} ημερών πέραν των {FINANCING_GRACE_DAYS} "
                f"(από τη μέση καθυστέρηση πληρωμής του φορέα)"
            )
            if financing_days > 0
            else f"μηδενικό — ο φορέας πληρώνει εντός {FINANCING_GRACE_DAYS} ημερών (ή άγνωστο)",
        },
    }


# ── Σύνθεση EV ─────────────────────────────────────────────────────────

def compute_indicative_ev(
    *,
    p_publication: float | None,
    eligibility_status: str,
    p_win_posterior: dict[str, float] | None,
    economics: dict[str, Any],
    p_win_note: str | None = None,
) -> dict[str, Any]:
    """EV = P(publication) × E[P(win)] × gross_profit − bid − financing − execution."""
    ev: dict[str, Any] = {"value_eur": None, "note": ""}
    costs_total = (
        economics["bid_cost"]["value_eur"]
        + economics["financing_cost"]["value_eur"]
        + economics["execution_risk"]["value_eur"]
    )

    if p_publication is None:
        ev["note"] = "Δεν υπολογίζεται: λείπει η P(δημοσίευσης)."
        return ev
    if eligibility_status == "ineligible":
        ev["note"] = "Δεν υπολογίζεται: υπάρχει αποκλειστική απαίτηση — η εταιρεία είναι ineligible. Η σωστή κίνηση είναι να λυθεί ο blocker πρώτα."
        return ev
    if eligibility_status == "uncertain":
        ev["note"] = "Δεν υπολογίζεται: η επιλεξιμότητα είναι αβέβαιη (κενά συμμόρφωσης/πιστοποιητικά). Επίλυσε τους blockers για να ξεκλειδώσει."
        return ev
    if not p_win_posterior:
        ev["note"] = p_win_note or "Δεν υπολογίζεται: ανεπαρκή δεδομένα P(νίκης) — ο σφόνδυλος χρειάζεται ≥5 αποτελέσματα στην οικογένεια CPV."
        return ev

    gross = economics["gross_profit_eur"]
    e_pwin = p_win_posterior["mean"]
    value = p_publication * e_pwin * gross - costs_total
    ev = {
        "value_eur": round(value, 0),
        "note": (
            f"EV = {p_publication} × {e_pwin:.3f} × {round(gross)} "
            f"− {round(costs_total)} "
            f"[P(νίκης) 95% CI: {p_win_posterior['ci95_low']:.2f}–{p_win_posterior['ci95_high']:.2f}]"
        ),
        "range_eur": {
            "low": round(p_publication * p_win_posterior["ci95_low"] * gross - costs_total, 0),
            "high": round(p_publication * p_win_posterior["ci95_high"] * gross - costs_total, 0),
        },
    }
    return ev
