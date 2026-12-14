"""Γεωγραφικές περιφέρειες — ντετερμινιστικό mapping (ΟΧΙ LLM).

Ο φορέας («ΝΟΜ.ΓΕΝ. ΝΟΣΟΚΟΜΕΙΟ ΚΟΖΑΝΗΣ») → περιφέρεια είναι ακριβές
ταίριασμα ονομάτων, όχι γλωσσικό πρόβλημα. Πρώτα NUTS κωδικός (αν
υπάρχει), μετά λέξεις-κλειδιά πόλεων/νομών/περιφερειών. Άγνωστο →
None (fail-open: το match ΔΕΝ κόβεται).
"""
from __future__ import annotations

import re
import unicodedata

# 13 περιφέρειες: NUTS2 κωδικός + keywords (πόλεις, νομοί, περιφέρειες)
REGIONS: dict[str, dict] = {
    "Ανατολική Μακεδονία & Θράκη": {
        "nuts": ["EL51"],
        "keywords": ["ΔΡΑΜΑ", "ΚΑΒΑΛΑ", "ΞΑΝΘΗ", "ΚΟΜΟΤΗΝΗ", "ΑΛΕΞΑΝΔΡΟΥΠΟΛΗ",
                     "ΟΡΕΣΤΙΑΔΑ", "ΘΑΣΟΣ", "ΑΝΑΤΟΛΙΚΗ ΜΑΚΕΔΟΝΙΑ", "ΘΡΑΚΗ", "ΘΡΑΚΗΣ"],
    },
    "Κεντρική Μακεδονία": {
        "nuts": ["EL52"],
        "keywords": ["ΘΕΣΣΑΛΟΝΙΚΗ", "ΘΕΣΣΑΛΟΝΙΚΗΣ", "ΣΕΡΡΕΣ", "ΣΕΡΡΩΝ", "ΚΙΛΚΙΣ",
                     "ΧΑΛΚΙΔΙΚΗ", "ΠΟΛΥΓΥΡΟ", "ΕΔΕΣΣΑ", "ΒΕΡΟΙΑ", "ΚΑΤΕΡΙΝΗ",
                     "ΠΕΛΛΑ", "ΠΙΕΡΙΑ", "ΗΜΑΘΙΑ", "ΚΕΝΤΡΙΚΗ ΜΑΚΕΔΟΝΙΑ"],
    },
    "Δυτική Μακεδονία": {
        "nuts": ["EL53"],
        "keywords": ["ΚΟΖΑΝΗ", "ΚΟΖΑΝΗΣ", "ΦΛΩΡΙΝΑ", "ΚΑΣΤΟΡΙΑ", "ΓΡΕΒΕΝΑ",
                     "ΠΤΟΛΕΜΑΪΔΑ", "ΠΤΟΛΕΜΑΙΔΑ", "ΔΥΤΙΚΗ ΜΑΚΕΔΟΝΙΑ"],
    },
    "Ήπειρος": {
        "nuts": ["EL54"],
        "keywords": ["ΙΩΑΝΝΙΝΑ", "ΙΩΑΝΝΙΝΩΝ", "ΑΡΤΑ", "ΑΡΤΑΣ", "ΠΡΕΒΕΖΑ", "ΗΓΟΥΜΕΝΙΤΣΑ"],
    },
    "Θεσσαλία": {
        "nuts": ["EL61"],
        "keywords": ["ΛΑΡΙΣΑ", "ΛΑΡΙΣΑΣ", "ΒΟΛΟ", "ΒΟΛΟΥ", "ΤΡΙΚΑΛΑ", "ΤΡΙΚΑΛΩΝ",
                     "ΚΑΡΔΙΤΣΑ", "ΘΕΣΣΑΛΙΑ"],
    },
    "Ιόνια Νησιά": {
        "nuts": ["EL62"],
        "keywords": ["ΚΕΡΚΥΡΑ", "ΛΕΥΚΑΔΑ", "ΚΕΦΑΛΟΝΙΑ", "ΚΕΦΑΛΛΗΝΙΑ", "ΖΑΚΥΝΘΟΣ",
                     "ΑΡΓΟΣΤΟΛΙ", "ΙΟΝΙΟ", "ΙΟΝΙΩΝ"],
    },
    "Δυτική Ελλάδα": {
        "nuts": ["EL63"],
        "keywords": ["ΠΑΤΡΑ", "ΠΑΤΡΩΝ", "ΠΥΡΓΟΣ", "ΑΓΡΙΝΙΟ", "ΜΕΣΟΛΟΓΓΙ", "ΑΜΑΛΙΑΔΑ",
                     "ΝΑΥΠΑΚΤΟ", "ΑΙΓΙΟ", "ΔΥΤΙΚΗ ΕΛΛΑΔΑ", "ΑΧΑΪΑ", "ΑΙΤΩΛΟΑΚΑΡΝΑΝΙΑ", "ΗΛΕΙΑ"],
    },
    "Στερεά Ελλάδα": {
        "nuts": ["EL64"],
        "keywords": ["ΛΑΜΙΑ", "ΛΑΜΙΑΣ", "ΧΑΛΚΙΔΑ", "ΧΑΛΚΙΔΑΣ", "ΛΙΒΑΔΕΙΑ", "ΑΜΦΙΣΣΑ",
                     "ΚΑΡΠΕΝΗΣΙ", "ΘΗΒΑ", "ΣΤΕΡΕΑ ΕΛΛΑΔΑ", "ΦΘΙΩΤΙΔΑ", "ΕΥΒΟΙΑ", "ΒΟΙΩΤΙΑ",
                     "ΦΩΚΙΔΑ", "ΕΥΡΥΤΑΝΙΑ"],
    },
    "Πελοπόννησος": {
        "nuts": ["EL65"],
        "keywords": ["ΤΡΙΠΟΛΗ", "ΚΑΛΑΜΑΤΑ", "ΚΟΡΙΝΘΟ", "ΣΠΑΡΤΗ", "ΝΑΥΠΛΙΟ", "ΑΡΓΟΣ",
                     "ΜΕΣΣΗΝΙΑ", "ΛΑΚΩΝΙΑ", "ΑΡΚΑΔΙΑ", "ΑΡΓΟΛΙΔΑ", "ΠΕΛΟΠΟΝΝΗΣ"],
    },
    "Αττική": {
        "nuts": ["EL30", "EL3"],
        "keywords": ["ΑΘΗΝΑ", "ΑΘΗΝΩΝ", "ΠΕΙΡΑΙΑ", "ΠΕΙΡΑΙΩΣ", "ΠΕΙΡΑΙΑΣ", "ΑΤΤΙΚΗ",
                     "ΚΗΦΙΣΙΑ", "ΑΜΑΡΟΥΣΙΟ", "ΓΑΛΑΤΣΙ", "ΧΑΛΑΝΔΡΙ", "ΠΕΡΙΣΤΕΡΙ",
                     "ΚΑΛΛΙΘΕΑ", "ΝΙΚΑΙΑ", "ΓΛΥΦΑΔΑ", "ΑΧΑΡΝΩΝ", "ΖΩΓΡΑΦΟΥ",
                     "ΗΛΙΟΥΠΟΛΗ", "ΑΓΙΑ ΠΑΡΑΣΚΕΥΗ", "ΠΑΠΑΓΟΥ", "ΧΟΛΑΡΓΟΣ",
                     "ΝΕΑ ΙΩΝΙΑ", "ΠΑΛΛΗΝΗ", "ΜΑΡΚΟΠΟΥΛΟ", "ΚΕΡΑΤΣΙΝΙ", "ΑΙΓΑΛΕΩ",
                     "ΙΛΙΟΝ", "ΠΕΤΡΟΥΠΟΛΗ", "ΑΓΙΟΙ ΑΝΑΡΓΥΡΟΙ", "ΕΛΛΗΝΙΚΟ",
                     "ΑΡΓΥΡΟΥΠΟΛΗ", "ΑΛΙΜΟΣ", "ΒΟΥΛΑ", "ΒΟΥΛΙΑΓΜΕΝΗ", "ΣΠΑΤΑ",
                     "ΚΟΡΩΠΙ", "ΕΛΕΥΣΙΝΑ", "ΜΕΓΑΡΑ", "ΣΑΛΑΜΙΝΑ", "ΑΙΓΙΝΑ"],
    },
    "Βόρειο Αιγαίο": {
        "nuts": ["EL41"],
        "keywords": ["ΜΥΤΙΛΗΝΗ", "ΧΙΟΣ", "ΧΙΟΥ", "ΣΑΜΟΣ", "ΣΑΜΟΥ", "ΛΗΜΝΟΣ", "ΙΚΑΡΙΑ",
                     "ΛΕΣΒΟΣ", "ΛΕΣΒΟΥ", "ΒΟΡΕΙΟ ΑΙΓΑΙΟ"],
    },
    "Νότιο Αιγαίο": {
        "nuts": ["EL42"],
        "keywords": ["ΕΡΜΟΥΠΟΛΗ", "ΡΟΔΟ", "ΡΟΔΟΥ", "ΣΥΡΟΣ", "ΣΥΡΟΥ", "ΚΑΛΥΜΝΟΣ",
                     "ΝΑΞΟΣ", "ΜΥΚΟΝΟΣ", "ΘΗΡΑ", "ΣΑΝΤΟΡΙΝΗ", "ΠΑΡΟΣ", "ΤΗΝΟΣ",
                     "ΚΥΚΛΑΔ", "ΔΩΔΕΚΑΝΗΣ", "ΝΟΤΙΟ ΑΙΓΑΙΟ"],
    },
    "Κρήτη": {
        "nuts": ["EL43"],
        "keywords": ["ΗΡΑΚΛΕΙΟ", "ΗΡΑΚΛΕΙΟΥ", "ΧΑΝΙΑ", "ΧΑΝΙΩΝ", "ΡΕΘΥΜΝΟ", "ΡΕΘΥΜΝΟΥ",
                     "ΑΓΙΟΣ ΝΙΚΟΛΑΟΣ", "ΙΕΡΑΠΕΤΡΑ", "ΣΗΤΕΙΑ", "ΚΡΗΤΗ"],
    },
}

_ALL_REGIONS = list(REGIONS.keys())


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[\s.\-()/]+", " ", s).strip().upper()


def region_from_nuts(nuts_code: str | None) -> str | None:
    if not nuts_code:
        return None
    code = (nuts_code or "").strip().upper()
    for region, info in REGIONS.items():
        if code in info["nuts"]:
            return region
    # NUTS3: EL531 κλπ → πρώτα 4 ψηφία = NUTS2
    if code.startswith("EL") and len(code) >= 4:
        for region, info in REGIONS.items():
            if code[:4] in info["nuts"]:
                return region
    return None


def region_from_organization(organization_name: str | None) -> str | None:
    if not organization_name:
        return None
    hay = _fold(organization_name)
    # Longest-first substring matching: το μεγαλύτερο keyword κερδίζει —
    # λύνει «ΑΡΓΟΣΤΟΛΙ» vs «ΑΡΓΟΣ» και «ΞΑΝΘΗΣ» vs «ΞΑΝΘΗ» χωρίς \b
    # (το \b σπάει με ελληνικές κλίσεις).
    best: str | None = None
    best_len = -1
    for region, info in REGIONS.items():
        for kw in info["keywords"]:
            folded_kw = _fold(kw)
            if folded_kw and folded_kw in hay and len(folded_kw) > best_len:
                best = region
                best_len = len(folded_kw)
    return best


async def user_regions(user_id: object) -> list[str]:
    """Οι περιφέρειες που έχει δηλώσει ο χρήστης (κενό = όλες)."""
    from backend.db.mongo import get_db

    doc = await get_db().supplier_profile.find_one({"user_id": user_id}, {"regions": 1})
    regions = (doc or {}).get("regions") or []
    return [r for r in regions if r in _ALL_REGIONS]


def tender_passes_region(tender_authority_name: str | None, regions: list[str]) -> bool:
    """Fail-open: χωρίς δηλωμένες περιφέρειες, ή χωρίς ανιχνεύσιμη
    περιφέρεια, το tender ΜΕΝΕΙ. Μόνο ΣΙΓΟΥΡΑ εκτός-περιοχής κόβεται."""
    if not regions:
        return True
    region = region_from_organization(tender_authority_name)
    if region is None:
        return True
    return region in regions
