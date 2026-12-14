"""NACE Rev.2 ↔ KAD / CPV mapping and deterministic sector sensitivities.

The mapping is explicit and auditable. The sensitivity coefficients are
assumption-based v1 profiles, not fitted elasticities; every response carries
`method="assumption_v1"` and the caller must not present them as observed
betas.
"""
from __future__ import annotations

from typing import Any

SECTIONS: dict[str, str] = {
    "A": "Γεωργία, δασοκομία, αλιεία",
    "B": "Ορυχεία και λατομεία",
    "C": "Μεταποίηση",
    "D": "Ηλεκτρισμός, φυσικό αέριο",
    "E": "Ύδρευση, αποχέτευση, απόβλητα",
    "F": "Κατασκευές",
    "G": "Χονδρικό/λιανικό εμπόριο",
    "H": "Μεταφορές και αποθήκευση",
    "I": "Ξενοδοχεία και εστίαση",
    "J": "Πληροφορία και επικοινωνία",
    "K": "Χρηματοοικονομικά και ασφάλειες",
    "L": "Διαχείριση ακίνητης περιουσίας",
    "M": "Επαγγελματικές, επιστημονικές, τεχνικές",
    "N": "Διοικητικές και υποστηρικτικές",
    "O": "Δημόσια διοίκηση",
    "P": "Εκπαίδευση",
    "Q": "Υγεία και κοινωνική μέριμνα",
    "R": "Τέχνες, ψυχαγωγία",
    "S": "Άλλες υπηρεσίες",
    "T": "Νοικοκυριά",
    "U": "Εξωχώριες οργανώσεις",
}

# NACE divisions (first two digits of KAD / NACE code).
_DIVISION_SECTION: dict[int, str] = {}
for _start, _end, _section in (
    (1, 3, "A"), (5, 9, "B"), (10, 33, "C"), (35, 35, "D"),
    (36, 39, "E"), (41, 43, "F"), (45, 47, "G"), (49, 53, "H"),
    (55, 56, "I"), (58, 63, "J"), (64, 66, "K"), (68, 68, "L"),
    (69, 75, "M"), (77, 82, "N"), (84, 84, "O"), (85, 85, "P"),
    (86, 88, "Q"), (90, 93, "R"), (94, 96, "S"), (97, 98, "T"),
    (99, 99, "U"),
):
    for _division in range(_start, _end + 1):
        _DIVISION_SECTION[_division] = _section

# CPV division -> NACE section (common divisions; unknown stays unknown).
CPV2_SECTION: dict[str, str] = {
    "03": "A", "09": "B", "14": "B",
    "15": "C", "16": "C", "17": "C", "18": "C", "19": "C",
    "22": "C", "24": "C", "30": "C", "31": "C", "32": "C",
    "33": "C", "34": "C", "35": "C", "37": "C", "38": "C",
    "39": "C", "40": "F", "41": "F", "42": "F", "43": "F",
    "44": "F", "45": "F", "48": "J", "50": "S", "51": "F",
    "55": "I", "60": "H", "61": "H", "62": "H", "63": "H",
    "64": "H", "65": "D", "66": "E", "70": "L", "71": "M",
    "72": "J", "73": "M", "75": "O", "79": "M", "80": "P",
    "85": "Q", "90": "E", "91": "O", "92": "R", "93": "R",
    "98": "S",
}

# Coefficients are v1 planning assumptions (0..1 exposure weights), not OLS.
_SENS: dict[str, dict[str, float]] = {
    "A": {"energy_cost": 0.10, "industrial_cycle": 0.20, "construction_cycle": 0.05, "rates": 0.10},
    "B": {"energy_cost": 0.20, "industrial_cycle": 0.55, "construction_cycle": 0.10, "rates": 0.10},
    "C": {"energy_cost": 0.14, "industrial_cycle": 0.60, "construction_cycle": 0.20, "rates": 0.10},
    "D": {"energy_cost": 0.30, "industrial_cycle": 0.35, "construction_cycle": 0.10, "rates": 0.15},
    "E": {"energy_cost": 0.12, "industrial_cycle": 0.30, "construction_cycle": 0.15, "rates": 0.10},
    "F": {"energy_cost": 0.08, "industrial_cycle": 0.40, "construction_cycle": 0.70, "rates": 0.20},
    "G": {"energy_cost": 0.05, "industrial_cycle": 0.45, "construction_cycle": 0.15, "rates": 0.10},
    "H": {"energy_cost": 0.16, "industrial_cycle": 0.55, "construction_cycle": 0.10, "rates": 0.10},
    "I": {"energy_cost": 0.10, "industrial_cycle": 0.35, "construction_cycle": 0.10, "rates": 0.10},
    "J": {"energy_cost": 0.03, "industrial_cycle": 0.40, "construction_cycle": 0.10, "rates": 0.05},
    "K": {"energy_cost": 0.02, "industrial_cycle": 0.20, "construction_cycle": 0.10, "rates": 0.25},
    "L": {"energy_cost": 0.04, "industrial_cycle": 0.30, "construction_cycle": 0.25, "rates": 0.25},
    "M": {"energy_cost": 0.03, "industrial_cycle": 0.25, "construction_cycle": 0.15, "rates": 0.05},
    "N": {"energy_cost": 0.05, "industrial_cycle": 0.40, "construction_cycle": 0.10, "rates": 0.08},
    "O": {"energy_cost": 0.03, "industrial_cycle": 0.05, "construction_cycle": 0.05, "rates": 0.05},
    "P": {"energy_cost": 0.04, "industrial_cycle": 0.10, "construction_cycle": 0.05, "rates": 0.05},
    "Q": {"energy_cost": 0.06, "industrial_cycle": 0.15, "construction_cycle": 0.05, "rates": 0.05},
    "R": {"energy_cost": 0.05, "industrial_cycle": 0.25, "construction_cycle": 0.10, "rates": 0.05},
    "S": {"energy_cost": 0.05, "industrial_cycle": 0.30, "construction_cycle": 0.10, "rates": 0.08},
}

_MACRO_DATASET = {
    "A": "sts_intvnd_m", "B": "sts_inpr_m", "C": "sts_inpr_m",
    "D": "sts_inpr_m", "E": "sts_inpr_m", "F": "sts_copr_m",
    "G": "sts_intvnd_m", "H": "sts_intvnd_m", "I": "sts_intvnd_m",
    "J": "sts_intvnd_m", "K": "sts_intvnd_m", "L": "sts_copr_m",
    "M": "sts_intvnd_m", "N": "sts_intvnd_m", "O": "sts_intvnd_m",
    "P": "sts_intvnd_m", "Q": "sts_intvnd_m", "R": "sts_intvnd_m",
    "S": "sts_intvnd_m",
}


def section_for_division(value: Any) -> str | None:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) < 2:
        return None
    try:
        return _DIVISION_SECTION.get(int(digits[:2]))
    except ValueError:
        return None


def section_for_cpv(cpv: Any) -> str | None:
    digits = "".join(ch for ch in str(cpv or "") if ch.isdigit())
    if len(digits) < 2:
        return None
    return CPV2_SECTION.get(digits[:2])


def company_sector(company: dict[str, Any]) -> dict[str, Any]:
    """Prefer GEMI KAD, then CPV2; return source + confidence + divisions."""
    gemi = company.get("gemi") or {}
    kads = [str(k) for k in (gemi.get("kad") or []) if str(k).strip()]
    sections: dict[str, int] = {}
    divisions: set[str] = set()
    for kad in kads:
        section = section_for_division(kad)
        if section:
            sections[section] = sections.get(section, 0) + 1
            digits = "".join(ch for ch in kad if ch.isdigit())
            if len(digits) >= 2:
                divisions.add(digits[:2])
    cpv2 = str(company.get("cpv2") or "").strip()
    cpv_section = section_for_cpv(cpv2)
    kad_section = None
    if sections:
        best = max(sections.values())
        tied = sorted(s for s, count in sections.items() if count == best)
        kad_section = tied[0]
    section = cpv_section or kad_section or "UNKNOWN"
    if cpv_section and kad_section:
        source = ("cpv2+gemi_kad" if cpv_section == kad_section else "cpv2")
        confidence = 1.0 if cpv_section == kad_section else 0.8
    elif cpv_section:
        source, confidence = "cpv2", 0.8
    elif kad_section:
        source, confidence = "gemi_kad", 1.0
    else:
        source, confidence = "none", 0.0
    return {
        "section": section,
        "section_label": SECTIONS.get(section, "Άγνωστος κλάδος"),
        "source": source,
        "confidence": confidence,
        "gemi_section": kad_section,
        "gemi_sections": [
            {"section": s, "count": n} for s, n in sorted(sections.items())
        ],
        "cpv_section": cpv_section,
        "divisions": sorted(set(divisions) | ({cpv2} if cpv2 else set())),
        "kad": kads,
    }


def sensitivity_profile(section: str) -> dict[str, Any]:
    section = str(section or "UNKNOWN").upper()
    coeffs = _SENS.get(section)
    if coeffs is None:
        return {
            "section": section, "available": False,
            "method": "assumption_v1",
            "coefficients": {},
            "note": "Δεν υπάρχει calibrated προφίλ για τον κλάδο.",
        }
    return {
        "section": section,
        "section_label": SECTIONS.get(section, section),
        "available": True,
        "method": "assumption_v1",
        "coefficients": dict(coeffs),
        "macro_dataset": _MACRO_DATASET.get(section),
        "note": ("Συντελεστές έκθεσης v1 (planning assumptions), ΟΧΙ "
                 "fitted betas/elasticities. Απαιτούν calibration με "
                 "εταιρικά ή κλαδικά outcomes."),
    }


def sector_catalog() -> list[dict[str, Any]]:
    return [sensitivity_profile(section) for section in SECTIONS]


__all__ = [
    "CPV2_SECTION", "SECTIONS", "company_sector", "section_for_cpv",
    "section_for_division", "sector_catalog", "sensitivity_profile",
]
