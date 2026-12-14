"""Sector playbooks for onboarding, CPV scope and gate examples.

The core matcher stays catalog/CPV-driven. These playbooks provide sector
defaults for onboarding questions, CPV roots/prefixes, preferred sources and
gate examples. They are defaults, not hard restrictions: a tenant can always
override CPVs or add products outside the default roots.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SectorPlaybook:
    slug: str
    label: str
    cpv_roots: tuple[str, ...]
    cpv_prefixes: tuple[str, ...]
    sources: tuple[str, ...]
    onboarding_questions: tuple[str, ...]
    gate_examples: tuple[str, ...]
    sample_products: tuple[str, ...] = ()
    positive_terms: tuple[str, ...] = ()
    negative_terms: tuple[str, ...] = ()


SECTORS: dict[str, SectorPlaybook] = {
    "ict": SectorPlaybook(
        slug="ict",
        label="ICT / Ψηφιακή τεχνολογία",
        cpv_roots=("30", "32", "48", "72", "79"),
        cpv_prefixes=("302", "324", "482", "722", "726"),
        sources=("isupplies", "diavgeia", "kimdis", "eshdis", "ted"),
        onboarding_questions=(
            "Ποια προϊόντα/υπηρεσίες πωλείτε και με ποια CPV;",
            "Ποια brands/manufacturers υποστηρίζετε;",
            "Πού θέλετε να συμμετέχετε: hardware, software, cloud, services;",
            "Ποια certifications/άδειες απαιτούνται συνήθως;",
        ),
        gate_examples=(
            "Servers & storage for a data center vs office furniture → incompatible.",
            "Software licence renewal vs a construction works contract → incompatible.",
            "Managed network support vs supply of network switches → possible_equivalent.",
        ),
        sample_products=(
            "Enterprise servers and storage",
            "Software licences and cloud subscriptions",
            "Network design, installation and support",
        ),
        positive_terms=("software", "server", "network", "cloud", "λογισμικό", "δίκτυο"),
        negative_terms=("food", "fuel", "construction", "καύσιμα", "τρόφιμα"),
    ),
    "construction": SectorPlaybook(
        slug="construction",
        label="Κατασκευές / Έργα",
        cpv_roots=("44", "45", "71"),
        cpv_prefixes=("441", "442", "450", "452", "454", "712", "713"),
        sources=("diavgeia", "kimdis", "eshdis", "ted"),
        onboarding_questions=(
            "Ποια είδη έργων αναλαμβάνετε (κτίρια, οδοποιία, Η/Μ, αποκαταστάσεις);",
            "Ποια CPV/κατηγορίες έργων σας αφορούν;",
            "Ποια γεωγραφική κάλυψη και budget όριο έχετε;",
            "Ποιες άδειες/πιστοποιήσεις/μητρώα διαθέτετε;",
        ),
        gate_examples=(
            "Construction of a school building vs supply of medical gloves → incompatible.",
            "Road resurfacing vs supply of office laptops → incompatible.",
            "Concrete C20/25 supply vs construction of a concrete pavement → possible_equivalent.",
        ),
        sample_products=(
            "Building construction and renovation works",
            "Road and infrastructure works",
            "Electrical and mechanical installation works",
        ),
        positive_terms=("κατασκευή", "έργο", "οδοποιία", "κτίριο", "construction", "works"),
        negative_terms=("software", "λογισμικό", "medical", "ιατρικά"),
    ),
    "energy": SectorPlaybook(
        slug="energy",
        label="Ενέργεια / Καύσιμα",
        cpv_roots=("09", "31", "65"),
        cpv_prefixes=("091", "093", "311", "312", "315", "652", "653"),
        sources=("diavgeia", "kimdis", "eshdis", "ted"),
        onboarding_questions=(
            "Ποια είδη ενέργειας/καυσίμων προμηθεύετε;",
            "Ποια CPV/ισχύς/τεχνολογία σας αφορά (φωτοβολταϊκά, ΑΠΕ, δίκτυα);",
            "Ποια γεωγραφική κάλυψη και όγκος συμβάσεων;",
            "Ποιες άδειες/πιστοποιήσεις ενεργειακών εγκαταστάσεων έχετε;",
        ),
        gate_examples=(
            "Supply of heating fuel vs software development → incompatible.",
            "Solar PV installation vs supply of office furniture → incompatible.",
            "Electricity supply vs energy audit services → possible_equivalent.",
        ),
        sample_products=(
            "Electricity and natural gas supply",
            "Solar PV and energy storage installation",
            "Energy audits and efficiency services",
        ),
        positive_terms=("ενέργεια", "καύσιμα", "φωτοβολταϊκά", "energy", "fuel", "solar"),
        negative_terms=("software", "medical", "food", "τρόφιμα"),
    ),
    "medical": SectorPlaybook(
        slug="medical",
        label="Ιατρικός / Νοσοκομειακός εξοπλισμός",
        cpv_roots=("33", "38"),
        cpv_prefixes=("331", "336", "384", "385"),
        sources=("diavgeia", "kimdis", "eshdis", "ted"),
        onboarding_questions=(
            "Ποια είδη ιατρικού εξοπλισμού/αναλώσιμων διαθέτετε;",
            "Ποια CPV και κατασκευαστές καλύπτετε;",
            "Απαιτούνται CE/MDR/ISO πιστοποιητικά ή άδειες;",
            "Ποια γεωγραφική κάλυψη και service δυνατότητα έχετε;",
        ),
        gate_examples=(
            "Surgical gloves vs construction works → incompatible.",
            "Patient monitor vs office supplies → incompatible.",
            "CGM sensors vs flash glucose monitoring → possible_equivalent.",
        ),
        sample_products=(
            "Patient monitoring and diagnostic equipment",
            "Surgical consumables and sterile gloves",
            "Laboratory reagents and analysers",
        ),
        positive_terms=("ιατρ", "νοσοκομ", "χειρουργ", "medical", "surgical", "clinical"),
        negative_terms=("construction", "fuel", "software", "κατασκευή"),
    ),
    "transport": SectorPlaybook(
        slug="transport",
        label="Μεταφορές / Οχήματα",
        cpv_roots=("34", "60"),
        cpv_prefixes=("341", "342", "601", "602"),
        sources=("diavgeia", "kimdis", "eshdis"),
        onboarding_questions=(
            "Ποια μέσα/υπηρεσίες μεταφοράς παρέχετε;",
            "Ποια οχήματα/στόλο και CPV καλύπτετε;",
            "Ποια γεωγραφική κάλυψη και άδειες έχετε;",
            "Απαιτούνται ειδικές άδειες/ασφάλειες;",
        ),
        gate_examples=(
            "Student transport services vs software licence → incompatible.",
            "Vehicle maintenance vs building construction → incompatible.",
            "Bus transport vs minibus transport → possible_equivalent.",
        ),
        positive_terms=("μεταφορά", "όχημα", "λεωφορ", "transport", "vehicle"),
        negative_terms=("software", "medical", "fuel"),
    ),
    "consulting": SectorPlaybook(
        slug="consulting",
        label="Συμβουλευτικές υπηρεσίες",
        cpv_roots=("79", "72"),
        cpv_prefixes=("791", "792", "793", "794", "722"),
        sources=("diavgeia", "kimdis", "eshdis", "ted"),
        onboarding_questions=(
            "Ποιες συμβουλευτικές υπηρεσίες παρέχετε;",
            "Ποια CPV/τομείς εξειδίκευσης σας αφορούν;",
            "Ποια γεωγραφική κάλυψη και γλώσσες;",
            "Απαιτούνται άδειες/μητρώα/πιστοποιήσεις;",
        ),
        gate_examples=(
            "Strategy consulting vs supply of construction materials → incompatible.",
            "Audit services vs software development → possible_equivalent only if scope matches.",
            "EU-funded evaluation services vs general management consulting → possible_equivalent.",
        ),
        positive_terms=("συμβουλ", "μελέτη", "audit", "consulting", "evaluation"),
        negative_terms=("construction", "medical", "fuel"),
    ),
}


def get_sector(slug: str) -> SectorPlaybook | None:
    return SECTORS.get((slug or "").strip().lower())


def detect_sector(cpv_codes: list[str] | tuple[str, ...] | None,
                  text: str = "") -> SectorPlaybook | None:
    """Return the best playbook by CPV roots first, then terms."""
    roots = {
        "".join(ch for ch in str(code) if ch.isdigit())[:2]
        for code in (cpv_codes or [])
    }
    roots.discard("")
    best = None
    best_hits = 0
    for playbook in SECTORS.values():
        hits = len(roots & set(playbook.cpv_roots))
        if hits > best_hits:
            best, best_hits = playbook, hits
    if best is not None:
        return best
    folded = (text or "").casefold()
    for playbook in SECTORS.values():
        if any(term.casefold() in folded for term in playbook.positive_terms):
            return playbook
    return None


def all_playbooks() -> list[SectorPlaybook]:
    return list(SECTORS.values())
