"""Ταξινόμηση catalog entries: «προϊόν» ή «υπηρεσία» (Φ2.2).

Χρησιμοποιείται για migration παλιών καταλόγων (πριν το πεδίο kind) και
για τον seed. Ντετερμινιστικό — ΌΧΙ LLM:
1. CPV: αν όλα τα CPV ανήκουν σε divisions υπηρεσιών → service.
2. Αλλιώς, keywords στον τίτλο/κατηγορία (Υπηρεσίες/Συντήρηση/Υποστήριξη…).
3. Κανένα σήμα → product (συντηρητικά).
"""
from __future__ import annotations

import re
import unicodedata

# CPV divisions που είναι (κατά βάση) υπηρεσίες
SERVICE_CPV_DIVISIONS = {
    "50",  # επισκευή/συντήρηση
    "51",  # εγκατάσταση
    "55",  # ξενοδοχεία/εστίαση
    "60",  # μεταφορές
    "63",  # υποστηρικτικές μεταφορών
    "64",  # ταχυδρομεία/τηλεπικοινωνίες
    "70",  # ακίνητα
    "71",  # αρχιτεκτονικές/μηχανικών μελέτες
    "72",  # IT υπηρεσίες
    "73",  # Ε&Α
    "74",  # επιχειρηματικές υπηρεσίες
    "75",  # δημόσια διοίκηση
    "76",  # πετρέλαιο/φυσικό αέριο
    "77",  # γεωργικές υπηρεσίες
    "79",  # επιχειρηματικές/λογιστικές
    "80",  # εκπαίδευση
    "85",  # υγεία/κοινωνικές
    "90",  # περιβάλλον
    "92",  # ψυχαγωγία
    "98",  # άλλες υπηρεσίες
}

_SERVICE_NAME_RE = re.compile(
    r"υπηρεσι|παροχη|συντηρησ|συντηρηση|υποστηριξ|υποστήριξ|μελετη|μελετες|"
    r"εκπαιδευσ|καθαρισμ|φυλαξ|φύλαξ|τεχνικη υποστηριξη|τεχνικ.ς υποστ|"
    r"διαχειρισ|λειτουργικ|εγκαταστασ|εγκατάστασ|service|support|maintenance|"
    r"consulting|helpdesk|managed|as a service|saas|hosting"
)


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).lower().strip()


def classify_kind(
    *,
    name: str | None,
    category: str | None = None,
    cpv_codes: list[str] | None = None,
) -> str:
    """Επιστρέφει 'service' ή 'product' (συντηρητικό default: product)."""
    divisions: list[str] = []
    for code in cpv_codes or []:
        digits = "".join(ch for ch in str(code) if ch.isdigit())
        if len(digits) >= 2:
            divisions.append(digits[:2])
    if divisions and all(div in SERVICE_CPV_DIVISIONS for div in divisions):
        return "service"
    hay = _fold(f"{name or ''} {category or ''}")
    if hay and _SERVICE_NAME_RE.search(hay):
        return "service"
    return "product"
