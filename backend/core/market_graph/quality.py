"""Data-quality ελέγχου αξιών — pure, deterministic, testable.

ΓΙΑΤΙ: το ΚΗΜΔΗΣ έχει ελάχιστες (5/606.507) εγγραφές με ΔΙΕΦΘΑΡΜΕΝΑ
ποσά (π.χ. placeholder «111.111.111.111» στο object cost → ο ΦΠΑ
υπολόγισε 137.777.777.777,64). ΔΕΝ αλλοιώνουμε ποτέ τα δεδομένα πηγής —
τα σηματοδοτούμε και εξηγούμε στον χρήστη ΝΤΕΤΕΡΜΙΝΙΣΤΙΚΑ (καμία LLM
κλήση στον αριθμό: ο LLM μόνο αφηγείται ευρήματα, ποτέ δεν τα παράγει).

Ένα και μόνο σημείο αλήθειας: ``assess_amount()`` — χρησιμοποιείται από
τον γράφο, το sync, το drawer και κάθε consumer αξιών.
"""
from __future__ import annotations

import re

# Ψυχολογικό όριο: το μεγαλύτερο ελληνικό δημόσιο έργο < 2 δισ. €·
# πάνω από 5 δισ. = σίγουρα λάθος (placeholder ή parse).
EUR_SANE_MAX = 5_000_000_000.0

_PLACEHOLDER_RE = re.compile(r"^(\d)\1{8,}$")
_LEADING_ZERO_BUG_RE = re.compile(r"^0\d{9,}$")


def _fmt_eur(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:,.0f} €".replace(",", ".")


def _digits_of(value: float) -> str:
    return str(int(round(abs(value))))


def assess_amount(
    total_cost_without_vat: object = None,
    contract_budget: object = None,
) -> dict:
    """Αξιολόγηση αξίας σύμβασης — pure.

    Returns:
        suspect: το tcv είναι διεφθαρμένο (ΠΟΤΕ δεν μπαίνει σε σύνολα)
        kind: "placeholder" | "over_cap" | None
        note: ελληνική εξήγηση για τον χρήστη (ή None)
        display_eur: η αξία που ΔΙΚΑΙΟΥΤΑΙ να δει ο χρήστης
                     (sane tcv → sane budget → None)
    """
    tcv = total_cost_without_vat if isinstance(
        total_cost_without_vat, (int, float)) else None
    budget = contract_budget if isinstance(
        contract_budget, (int, float)) else None

    tcv_sane = tcv is not None and 0 < tcv <= EUR_SANE_MAX
    budget_sane = budget is not None and 0 < budget <= EUR_SANE_MAX

    if tcv_sane:
        return {"suspect": False, "kind": None, "note": None,
                "display_eur": float(tcv)}

    if tcv is None or tcv <= 0:
        return {"suspect": False, "kind": None, "note": None,
                "display_eur": float(budget) if budget_sane else None}

    # Διεφθαρμένο tcv (> EUR_SANE_MAX)
    digits = _digits_of(tcv)
    if _PLACEHOLDER_RE.match(digits):
        kind = "placeholder"
        why = "επαναλαμβανόμενα ψηφία — placeholder καταχώρησης"
    elif _LEADING_ZERO_BUG_RE.match(digits):
        kind = "over_cap"
        why = "πιθανό σφάλμα μορφής αριθμού"
    else:
        kind = "over_cap"
        why = "υπερβαίνει κάθε ρεαλιστική αξία δημόσιας σύμβασης"

    note = (
        f"⚠️ Το ποσό στην πηγή (ΚΗΜΔΗΣ) φαίνεται λανθασμένο: "
        f"{_fmt_eur(float(tcv))} — {why}."
    )
    if budget_sane:
        note += f" Εμφανίζεται το διαθέσιμο ποσό σύμβασης: {_fmt_eur(float(budget))}."
    else:
        note += " Δεν υπάρχει αξιόπιστη εναλλακτική αξία στη πηγή."

    return {
        "suspect": True, "kind": kind, "note": note,
        "display_eur": float(budget) if budget_sane else None,
    }


__all__ = ["EUR_SANE_MAX", "assess_amount"]
