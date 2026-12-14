"""Domain lexicons — keyword→CPV-root χάρτες ανά κλάδο.

Χρησιμοποιούνται για domain φιλτράρισμα κειμένων ΧΩΡΙΣ CPV (σήματα
Διαύγειας, διαβουλεύσεις, γράφος). Κάθε lexicon δηλώνει:
- ``roots``: τα 2ψήφια CPV roots του κλάδου
- ``keywords``: ελληνικές λέξεις-κλειδιά (χωρίς τόνους, folded)

Κανόνας τίμιας αποχής: αν το κείμενο δεν έχει ούτε CPV ούτε keyword
hit, ΔΕΝ το κρίνουμε — μένει στο ραντάρ. Κόβουμε μόνο ό,τι έχει
ΑΠΟΔΕΙΞΗ ότι είναι εκτός του domain του χρήστη.
"""
from __future__ import annotations

import re
import unicodedata

ICT_KEYWORDS: dict[str, str] = {}  # το ICT μένει στο ict_taxonomy.py

MEDICAL = {
    "roots": {"33"},
    "guard_roots": {"33", "38"},
    "keywords": [
        "νοσοκομ", "ιατρ", "χειρουργ", "υγεια", "φαρμακ", "αναλωσιμ", "καθετηρ",
        "συριγγ", "γαντι", "επιδεσμ", "ορθοπεδ", "καρδιο", "οφθαλμ", "ακτινολογ",
        "εργαστηριακ", "βιοχημικ", "αιματολογ", "αναισθησ", "χημειοθεραπ", "εμβολι",
        "αντισηπτ", "ασηπτ", "διαγνωστικ", "υγειονομικ", "οδοντιατρ", "κλινικ",
        "θεραπει", "ασθεν", "ιατροτεχνολογ", "απεικονισ", "υπερηχογραφ", "ενδοσκοπ",
        "απινιδωτ", "οξυγονο", "φαρμακευτ", "παραϊατρικ", "ψυχιατρ", "μικροβιολογ",
        "παθολογοανατομ", "κυτταροστατ", "ανοσολογ", "παιδιατρ",
        "υπερηχο", "τομογραφ", "μαγνητικ", "αναβατορ", "κλιμακοστασ",
        "point-of-care", "πολυκλινικ", "ιατρικων μηχανηματων", "εξοπλισμου υγειονομικησ",
        "υγειονομικησ περιθαλψησ", "νοσοκομειακοσ", "χειρουργικη τραπεζα",
    ],
}

WORKS = {
    "roots": {"45"},
    "guard_roots": {"44", "45", "71"},
    "keywords": [
        "κατασκευ", "οικοδομ", "ανακαινισ", "αποκαταστασ", "συντηρησ", "οδοποι",
        "κτιρι", "δομικ", "επισκευ", "κτιριακ", "δομηση", "αναπλασ", "περιφραξ",
        "στεγανοποιησ", "χρωματισμ", "ασφαλτ", "πεζοδρομ", "γεφυρ", "σχολικων κτιριων",
        "εργολαβ", "σκυροδεμ", "τοιχοποι", "κτιριοδομ", "ηλεκτρομηχανολογικων εργασιων",
        "αποβλητ", "υδρευσ", "αποχετευσ", "ομβριων", "υδραγωγει", "αγωγων", "δικτυων υδατων",
    ],
}

ENERGY = {
    "roots": {"09", "31", "65"},
    "guard_roots": {"09", "31", "50", "65"},
    "keywords": [
        "ενεργειακ", "φωτοβολταικ", "αντλιοστασ", "δικτυο διανομησ", "υποσταθμ",
        "ηλεκτροφωτισμ", "led", "ανανεωσιμ", "θερμοπροσοψ", "ψυξησ θερμανσησ",
        "γεωθερμ", "αιολικ",
    ],
}

FOOD = {
    "roots": {"15", "55"},
    "guard_roots": {"15", "55"},
    "keywords": [
        "τροφιμ", "σιτισ", "εστιασ", "γαλακτοκομ", "αρτο", "κρεατ", "ψαρ", "λαδι",
        "οπωροκηπευτ", "κατεψυγμεν", "μαγειρ", "παντοπωλ", "ιχθυ",
    ],
}

OFFICE = {
    "roots": {"30", "39"},
    "guard_roots": {"22", "30", "39"},
    "keywords": [
        "γραφικη υλη", "χαρτικ", "μελαν", "τονερ", "γραφειου", "εργαλεια γραφειου",
        "επιπλ", "αναλωσιμα γραφειου",
    ],
}

DOMAIN_LEXICONS: dict[str, dict] = {
    "medical": MEDICAL,
    "works": WORKS,
    "energy": ENERGY,
    "food": FOOD,
    "office": OFFICE,
}


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower()


def lexicons_for_roots(roots: set[str]) -> dict[str, dict]:
    """Επιστρέφει τα lexicons που αφορούν τα roots του χρήστη."""
    out: dict[str, dict] = {}
    for name, lex in DOMAIN_LEXICONS.items():
        if lex["roots"] & roots:
            out[name] = lex
    return out


def classify_domain_text(text: str, lexicons: dict[str, dict]) -> str | None:
    """Επιστρέφει το domain name αν το κείμενο έχει keyword hits —
    αλλιώς None (τίμια αποχή — δεν κρίνουμε)."""
    hay = _fold(text)
    if not hay:
        return None
    for name, lex in lexicons.items():
        for kw in lex["keywords"]:
            if _fold(kw) in hay:
                return name
    return None


def classify_other_domain(text: str, user_roots: set[str]) -> str | None:
    """Επιστρέφει domain ΑΛΛΟΥ κλάδου αν το κείμενο έχει μόνο ξένα
    keywords (απόδειξη ασχετότητας) — αλλιώς None."""
    hay = _fold(text)
    if not hay:
        return None
    for name, lex in DOMAIN_LEXICONS.items():
        if lex["roots"] & user_roots:
            continue  # δικός του κλάδος — δεν είναι «ξένος»
        for kw in lex["keywords"]:
            if _fold(kw) in hay:
                return name
    return None


_CPV_IN_TEXT_RE = re.compile(r"(?<!\d)(\d{8})(?:-\d)?(?!\d)")


def cpv_roots_in_text(text: str) -> set[str]:
    """Εξάγει 2ψήφια CPV roots από 8ψήφια codes μέσα σε κείμενο
    (με φίλτρο ημερομηνιών: τα 20xxxxxxxx είναι έτη, όχι CPV)."""
    out: set[str] = set()
    for m in _CPV_IN_TEXT_RE.finditer(text or ""):
        code = m.group(1)
        if code.startswith(("19", "20")):
            continue
        out.add(code[:2])
    return out
