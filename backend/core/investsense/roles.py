"""Configurable Roles v1 — οι 5 θέσεις συνεργασίας (enterprise).

OFF-BY-DEFAULT: χρήστης ΧΩΡΙΣ business role → βλέπει ΟΛΑ, μιλάει όπως πάντα
(μηδέν επίπτωση στους υπάρχοντες!). Ο μηχανισμός ενεργοποιείται μόλις
αποδοθεί ρόλος (org_members.role) — τα LABELS είναι config (ο πελάτης
θα ορίσει «πώς θέλει να λέγονται» — role_labels()).
"""

from __future__ import annotations

BUSINESS_ROLES: dict[str, dict] = {
    "executive": {
        "label": "Executive",
        "sections": ["Σήμερα", "Pipeline", "Χρηματοδότηση", "Intelligence"],
        "addendum": (
            "## ΡΟΛΟΣ ΧΡΗΣΤΗ — Executive\n"
            "Μιλάς σε στέλεχος (στρατηγική/αποφάσεις). Δώσε: σύνοψη, αριθμούς, "
            "ρίσκα, trade-offs και τη σύστασή σου — ΟΧΙ τεχνικές λεπτομέρειες. "
            "Σύντομα, αποφασιστικά."),
    },
    "commercial": {
        "label": "Commercial",
        "sections": ["Σήμερα", "Pipeline", "Intelligence", "Χρηματοδότηση"],
        "addendum": (
            "## ΡΟΛΟΣ ΧΡΗΣΤΗ — Commercial\n"
            "Μιλάς σε στέλεχος ανάπτυξης. Δώσε: ευκαιρίες, pipeline, "
            "ανταγωνισμό, win themes, προτεραιότητες με επόμενη ενέργεια."),
    },
    "bid": {
        "label": "Bid",
        "sections": ["Σήμερα", "Pipeline", "Workspaces"],
        "addendum": (
            "## ΡΟΛΟΣ ΧΡΗΣΤΗ — Bid\n"
            "Μιλάς σε bid manager. Δώσε: προθεσμίες, απαιτήσεις/δικαιολογητικά/"
            "συμμόρφωση, εκκρεμότητες draft, επόμενο βήμα."),
    },
    "technical": {
        "label": "Technical",
        "sections": ["Pipeline", "Company Knowledge", "Intelligence"],
        "addendum": (
            "## ΡΟΛΟΣ ΧΡΗΣΤΗ — Technical\n"
            "Μιλάς σε τεχνικό στέλεχος. Δώσε: τεχνικές απαιτήσεις, "
            "πιστοποιητικά, capabilities και χάσματα — συγκεκριμένα, όχι γενικά."),
    },
    "analyst": {
        "label": "Analyst",
        "sections": None,
        "addendum": (
            "## ΡΟΛΟΣ ΧΡΗΣΤΗ — Analyst\n"
            "Μιλάς σε αναλυτή. Δώσε: πλήρη δεδομένα, μεθοδολογία, πηγές, "
            "όρια ακρίβειας — μεγαλύτερη λεπτομέρεια και εξαγωγές."),
    },
}


def is_business_role(role: str | None) -> bool:
    return bool(role) and role in BUSINESS_ROLES


def nav_sections_for(role: str | None) -> list[str] | None:
    """Τα labels των ενοτήτων που βλέπει ο ρόλος — None = ΟΛΑ."""
    cfg = BUSINESS_ROLES.get(role or "")
    return cfg.get("sections") if cfg else None


def role_has_section(role: str | None, section: str) -> bool:
    """Server-side guard: επιτρέπει ο ρόλος την ενότητα;

    OFF-BY-DEFAULT: χωρίς ρόλο (ή άγνωστος ρόλος) → True — μηδέν επίπτωση
    σε υπάρχοντες χρήστες. Analyst (sections=None) → ΟΛΑ.
    """
    sections = nav_sections_for(role)
    if sections is None:
        return True
    return section in sections


def role_addendum(role: str | None) -> str | None:
    """System-prompt addendum για τον Κάλχα — None = χωρίς ρόλο (όπως πριν)."""
    cfg = BUSINESS_ROLES.get(role or "")
    return cfg.get("addendum") if cfg else None


def role_labels() -> dict[str, str]:
    """Config: code -> τρέχον label (θα οριστεί από τον πελάτη!)."""
    return {code: cfg["label"] for code, cfg in BUSINESS_ROLES.items()}
