"""FDI screening engine — ν.5202/2025 (ΦΕΚ Α΄ 84/23.05.2025) + Κίνητρα ΑΞΕ.

**STRUCTURED PRE-CHECK — ΔΕΝ ΑΠΟΤΕΛΕΙ ΝΟΜΙΚΗ ΣΥΜΒΟΥΛΗ** (πλάνο #35).
Κάθε κανόνας τεκμηριωμένος από το επίσημο ΦΕΚ:
- Παράρτημα Α΄ (ευαίσθητοι τομείς): έλεγχος σε ποσοστό ≥25% (escalations 30/40/50/75)
- Παράρτημα Β΄ (ιδιαίτερα ευαίσθητοι): έλεγχος σε ≥10% (escalations 20/25/30/40/50/60/70/75)
- Ξένος επενδυτής = εκτός ΕΕ/ΕΟΧ ή ΕΕ-επενδυτής ελεγχόμενος από τρίτη χώρα
Κίνητρα ΑΞΕ (νομοσχέδιο 2026): 8 τομείς, επιλέξιμο κόστος 10-50M€, ίδια κεφάλαια ≥40%.
"""
from __future__ import annotations

import re
from typing import Any

from backend.utils.greek_text import strip_accents

DISCLAIMER = ("Structured pre-check βάσει ν.5202/2025 (ΦΕΚ Α΄ 84/23.05.2025) — "
              "ΔΕΝ αποτελεί νομική συμβουλή. Απαιτείται νομικός έλεγχος πριν "
              "οποιαδήποτε ενέργεια.")

# ── Παράρτημα Α΄ — ευαίσθητοι τομείς (έλεγχος ≥25%) ────────────────────────
SENSITIVE_SECTORS: dict[str, tuple[str, str]] = {
    "energy": ("ενέργεια", r"ενεργει|ηλεκτρ|φυσικ\w+ αερι|πετρελαι|αγωγ|ανανεωσιμ"),
    "transport": ("μεταφορές", r"μεταφορ|σιδηροδρ|αεροπορ|οδικ\w+ υποδομ|λιμενικ\w+ εξοπλ"),
    "health": ("υγεία", r"υγει|νοσοκομ|κλινικ|φαρμακ|ιατροτεχνολογ"),
    "ict": ("ΤΠΕ / ψηφιακή υποδομή",
            r"πληροφορικ|επικοινωνι|ψηφιακ|τηλεπικοινωνι|data ?cent|"
            r"κεντρ\w+ δεδομεν|υπολογιστ\w+ συστημ|λογισμικ|δικτυ\w+"),
}
SENSITIVE_MIN_PCT = 25
SENSITIVE_ESCALATIONS = (30, 40, 50, 75)

# ── Παράρτημα Β΄ — ιδιαίτερα ευαίσθητοι (έλεγχος ≥10%) ─────────────────────
CRITICAL_SECTORS: dict[str, tuple[str, str]] = {
    "defence": ("άμυνα / είδη διπλής χρήσης",
                r"αμυν|αμυντικ|στρατιωτικ|\bοπλ|διπλ\w+ χρησ|αεροναυπηγικ"),
    "cyber": ("κυβερνοασφάλεια", r"κυβερνοασφάλ|cyber"),
    "ai": ("τεχνητή νοημοσύνη",
           r"τεχνητ\w+ νοημοσυν|μηχανικ\w+ μαθησ|αλγοριθμ|\bai\b"),
    "ports": ("λιμενικές υποδομές", r"λιμεν|λιμαν|\bport"),
    "subsea": ("κρίσιμες υποθαλάσσιες υποδομές",
               r"υποθαλάσσι|υποβρύχι\w+ καλώδι|subsea"),
    "border_tourism": ("τουριστικές υποδομές σε παραμεθόριες περιοχές",
                       r"τουριστικ"),
}
CRITICAL_MIN_PCT = 10
CRITICAL_ESCALATIONS = (20, 25, 30, 40, 50, 60, 70, 75)

_EU_RX = re.compile(
    r"ελλάδ|greece|\beu\b|ευρωπ|γερμαν|γαλλ|ιταλ|ισπαν|ολλανδ|βελγ|"
    r"κύπρ|λουξεμβ|ιρλανδ|πορτογ|αυστρ|φινλανδ|σουηδ|δανί|πολων|"
    r"τσεχ|ουγγαρ|ρουμαν|βουλγαρ|κροατ|σλοβεν|σλοβακ|εσθον|λιθουαν|"
    r"λετον|μαλτ|νορβηγ|ισλανδ|λιχτενστάιν",
    re.I)


def _match_sector(text: str | None, table: dict[str, tuple[str, str]],
                  ) -> tuple[str | None, str | None]:
    # Ατάνωτο text (τα patterns είναι γραμμένα χωρίς τόνους) — κλασικό
    # ελληνικό θέμα: «ενέργει» ≠ «ενεργειακές».
    norm = strip_accents(text or "").lower()
    for key, (label, rx) in table.items():
        if re.search(strip_accents(rx), norm, re.I):
            return key, label
    return None, None


def classify_fdi(
    *,
    target_sector: str | None,
    stake_pct: float | None,
    investor_country: str | None,
    investor_controlled_by_third_country: bool = False,
) -> dict[str, Any]:
    """Screening pre-check → LIKELY REVIEW | POSSIBLE REVIEW | NOT IN SCOPE | INSUFFICIENT DATA."""
    if not (target_sector or "").strip():
        return {"classification": "INSUFFICIENT DATA",
                "reasons": ["Λείπει ο τομέας δραστηριότητας της επιχείρησης-στόχου."],
                "disclaimer": DISCLAIMER}
    if stake_pct is None:
        return {"classification": "INSUFFICIENT DATA",
                "reasons": ["Λείπει το ποσοστό συμμετοχής."],
                "disclaimer": DISCLAIMER}
    if investor_country is None:
        return {"classification": "INSUFFICIENT DATA",
                "reasons": ["Λείπει η χώρα του επενδυτή."],
                "disclaimer": DISCLAIMER}
    stake = float(stake_pct)
    is_eu = bool(_EU_RX.search(investor_country))
    if is_eu and not investor_controlled_by_third_country:
        return {"classification": "NOT IN SCOPE (CLEAR)",
                "reasons": ["Επενδυτής ΕΕ/ΕΟΧ χωρίς έλεγχο από τρίτη χώρα — "
                            "εκτός πεδίου του εθνικού μηχανισμού."],
                "disclaimer": DISCLAIMER}

    ckey, clabel = _match_sector(target_sector, CRITICAL_SECTORS)
    skey, slabel = _match_sector(target_sector, SENSITIVE_SECTORS)

    if ckey:
        if stake >= CRITICAL_MIN_PCT:
            reasons = [
                f"Ιδιαίτερα ευαίσθητος τομέας: {clabel} (Παράρτημα Β΄ ν.5202/2025).",
                f"Ποσοστό {stake:g}% ≥ {CRITICAL_MIN_PCT}% — υπόκειται σε έλεγχο.",
            ]
            nxt = [p for p in CRITICAL_ESCALATIONS if p > stake]
            if nxt:
                reasons.append(f"Νέος έλεγχος σε αύξηση της συμμετοχής ≥{nxt[0]}%.")
            return {"classification": "LIKELY REVIEW", "sector": clabel,
                    "threshold_pct": CRITICAL_MIN_PCT, "reasons": reasons,
                    "disclaimer": DISCLAIMER}
        return {"classification": "NOT IN SCOPE (CLEAR)", "sector": clabel,
                "reasons": [f"Ποσοστό {stake:g}% κάτω από το κατώφλι "
                            f"{CRITICAL_MIN_PCT}% του Παραρτήματος Β΄ ({clabel})."],
                "disclaimer": DISCLAIMER}

    if skey:
        if stake >= SENSITIVE_MIN_PCT:
            reasons = [
                f"Ευαίσθητος τομέας: {slabel} (Παράρτημα Α΄ ν.5202/2025).",
                f"Ποσοστό {stake:g}% ≥ {SENSITIVE_MIN_PCT}% — υπόκειται σε έλεγχο.",
            ]
            nxt = [p for p in SENSITIVE_ESCALATIONS if p > stake]
            if nxt:
                reasons.append(f"Νέος έλεγχος σε αύξηση της συμμετοχής ≥{nxt[0]}%.")
            return {"classification": "POSSIBLE REVIEW", "sector": slabel,
                    "threshold_pct": SENSITIVE_MIN_PCT, "reasons": reasons,
                    "disclaimer": DISCLAIMER}
        return {"classification": "NOT IN SCOPE (CLEAR)", "sector": slabel,
                "reasons": [f"Ποσοστό {stake:g}% κάτω από το κατώφλι "
                            f"{SENSITIVE_MIN_PCT}% του Παραρτήματος Α΄ ({slabel})."],
                "disclaimer": DISCLAIMER}

    return {"classification": "NOT IN SCOPE (βάσει διαθέσιμων στοιχείων)",
            "reasons": ["Ο τομέας δεν ταυτοποιήθηκε ως ευαίσθητος — συνιστάται "
                        "ταξινόμηση δραστηριότητας (ΚΑΔ/NACE) πριν από συμπέρασμα."],
            "disclaimer": DISCLAIMER}


# ── Κίνητρα ΑΞΕ (νομοσχέδιο Υπ. Ανάπτυξης 2026) ────────────────────────────
AXE_SECTORS: dict[str, str] = {
    "manufacturing": r"μεταποιησ|βιομηχανικ\w+ παραγωγ",
    "research_ai": r"ερευνα|καινοτομ|τεχνητ\w+ νοημοσυν|τεχνολογικ\w+ μετασχηματ",
    "primary": r"πρωτογεν\w+ παραγωγ|βιομηχανοποιημεν\w+ πρωτογεν",
    "biotech": r"βιοτεχνολογ",
    "defence_aero": r"αμυντικ\w+ βιομηχαν|αεροναυπηγικ",
    "logistics": r"logistics|εφοδιαστικ\w+ αλυσιδ|αποθηκευσ",
    "health_care": r"υγει|αποθεραπεια|αποκαταστασ",
    "welfare": r"κοινωνικ\w+ προνοι|οικ\w+ ευγηρια|ευγηρια",
}
AXE_MIN_EUR = 10_000_000
AXE_MAX_EUR = 50_000_000
AXE_EQUITY_MIN_PCT = 40


def check_axe_incentives(*, sector_text: str | None,
                         amount_eur: float | None,
                         equity_pct: float | None = None) -> dict[str, Any]:
    """Pre-check καθεστώτος Κινήτρων ΑΞΕ (10-50M€, ≥40% ίδια κεφάλαια, 8 τομείς)."""
    if not (sector_text or "").strip():
        return {"classification": "INSUFFICIENT DATA",
                "reasons": ["Λείπει ο τομέας του επενδυτικού σχεδίου."],
                "disclaimer": DISCLAIMER}
    if amount_eur is None:
        return {"classification": "INSUFFICIENT DATA",
                "reasons": ["Λείπει το ύψος του επιλέξιμου κόστους."],
                "disclaimer": DISCLAIMER}
    label = next((k for k, rx in AXE_SECTORS.items()
                  if re.search(strip_accents(rx),
                               strip_accents(sector_text).lower(), re.I)), None)
    if label is None:
        return {"classification": "NOT ELIGIBLE",
                "reasons": ["Ο τομέας δεν περιλαμβάνεται στους 8 τομείς του "
                            "καθεστώτος Κινήτρων ΑΞΕ."],
                "disclaimer": DISCLAIMER}
    reasons = [f"Τομέας: {label} — περιλαμβάνεται στο καθεστώς."]
    cls = "ELIGIBLE"
    amount = float(amount_eur)
    if amount < AXE_MIN_EUR:
        cls = "POSSIBLE"
        reasons.append(f"Επιλέξιμο κόστος {amount:,.0f}€ < ελάχιστο "
                       f"{AXE_MIN_EUR:,.0f}€ — εκτός ορίων (εκτός αν αυξηθεί).")
    elif amount > AXE_MAX_EUR:
        cls = "POSSIBLE"
        reasons.append(f"Επιλέξιμο κόστος {amount:,.0f}€ > μέγιστο "
                       f"{AXE_MAX_EUR:,.0f}€ — απαιτείται διάσπαση/έλεγχος.")
    else:
        reasons.append(f"Επιλέξιμο κόστος εντός ορίων "
                       f"{AXE_MIN_EUR:,.0f}-{AXE_MAX_EUR:,.0f}€.")
    if equity_pct is not None and float(equity_pct) < AXE_EQUITY_MIN_PCT:
        cls = "POSSIBLE"
        reasons.append(f"Ίδια κεφάλαια {equity_pct:g}% < {AXE_EQUITY_MIN_PCT}% "
                       "— δεν πληρούται ο κανόνας χρηματοδοτικού σχήματος.")
    return {"classification": cls, "sector": label, "reasons": reasons,
            "disclaimer": DISCLAIMER}
