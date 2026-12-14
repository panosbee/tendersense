"""Semantic layer — deterministic κανόνες (pure, χωρίς βαριές εξαρτήσεις).

Εδώ ζουν ΟΛΟΙ οι ντετερμινιστικοί κανόνες του entity extraction:
normalization, συγχώνευση spans (token classifiers), ποσά, ημερομηνίες, CPV.
Το worker (`scripts/ner_extract_worker.py`) προσθέτει το GLiNER πάνω σε
αυτά — και οι δύο πλευρές μοιράζονται αυτό το module.
"""
from __future__ import annotations

import html
import re
import unicodedata
from typing import Any


def unescape_text(value: Any) -> str:
    """HTML entities → πραγματικοί χαρακτήρες («&Gamma;&epsilon;…» → «Γε…»).

    Ιστορικό bug: μέρος του corpus (iSupplies enrich) είχε entity-encoded
    κείμενο — το NER έβλεπε σκουπίδια. Εφαρμόζεται σε ΟΛΟ το text path.
    """
    text = str(value or "")
    if "&" in text:
        return html.unescape(text)
    return text


# Εμπειρικά blocklists (από benchmark failures) — εξαιρούνται από edges/API.
TYPE_BLOCKLIST: dict[str, set[str]] = {
    "technology": {
        "ηλεκτρονικη διαδικασια", "ψηφιακος μετασχηματισμος", "ψηφιακη διακυβερνηση",
        "διαδικτυο", "διαδικτυακη πυλη", "ηλεκτρονικου ταχυδρομειου",
        "υφισταμενου συστηματος", "ηλεκτρονικες επικοινωνιες", "ηλεκτρονικη επικοινωνια",
        "γλωσσα", "social media", "εφαρμογης διαχειρισης", "μη ηλεκτρονικη διαδικασια",
        "συστηματος", "συστημα", "ηλεκτρονικη πλατφορμα", "απαιτουμενες καλωδιωσεις",
        "ηδυκα", "εσηδης", "ψηφιακων υπηρεσιων και καινοτομων εκπαιδευτικ",
        "cyber-range και cps", "πλαστικοποιηση ματ", "συστημα σκιασης",
        "συσταση σκιασης", "ν. 5314/2026", "isupplies",
        "ηλεκτρονικου δημοσιου διαγωνισμου", "ανταλλακτικη κασετα με δυο κυρτεσ αλληλοκαλυπτ",
        "μονωση σωληνωσεων", "laser jet enterpr", "αλε", "ηλεκτρ.πλατφορμας",
        "υφισταμενων μηχανογραφημενων εφαρμογων", "υποσταθμους", "e-εφκα",
    },
    "product": {
        "large", "balkan", "ελλην προιοντων", "χρωματων και υλικων", "ειδων μαγειρειου",
        "προσφερομενα ειδη", "πινακιδων", "υφισταμενου εξοπλισμου",
        "διαφορα ανταλλακτικα", "ειδη", "all-in one", "τεμ 1", "ωκεανις",
        "προμηθεια ντουλαπας", "αναρτηση κουρτινων", "κηη9737 αποριιμματοφορου οχηματος",
        "εα-28931", "isupplies", "ειδων", "διαφορα ειδη", "αυτοκινητων και μηχανηματων",
        "φαρμακειου & υγειονομικου υλικου", "τοποθετησης παγιδων επιβλαβων εντομων",
        "high sensitive", "τυπου απορριμματοφορο",
    },
    "service": {
        "υπηρεσιες", "υπηρεσια", "παροχη υπηρεσιων", "επικοινωνια", "δειγματοληψιες",
        "προγραμματικης συμβασης παροχης υποστηρικτ", "διαγωνισμοι μικροπρομηθειων",
        "υπηρεσιων", "τεχνικης υπηρεσιας", "διαχειριση αποκτησεων", "παροχη",
        "παροχης υπηρεσιων", "προμηθεια υλικων", "προμηθεια ανταλλακτικων",
        "προμηθεια λαμπτηρων", "προφιλτρο κλιματισμου", "σακοφιλτρο",
        "φωτοτυπικου υλικου", "μουσικη συναυλια", "πληρη εντερικη σιτιση",
        "κουστουμια", "ειδη κρεοπωλειου", "συμβασης", "εσωτερικης υπηρεσιας",
        "τοπικη αναισθησια", "προωθητικου υλικου",
    },
    "funding program": {
        "προγραμμα", "προγραμματα", "προγραμματων", "ετησιων προγραμματων",
        "χρηματοδοτικα προγραμματα", "χρηματοδοτικο προγραμμα",
        "τομεακα και περιφερειακα προγραμματα", "αναπτυξιακα προγραμματα",
        "νεο εθνικο προγραμμα αναπτυξης", "προγραμμα διαυγεια",
        "προγραμμα καλλικρατης", "κτιριολογικο προγραμμα",
        "κτιριολογικου προγραμματος",
        "προγραμματος αδεσποτων ζωων συντροφιας",
        "προγραμμα software assurance - sa",
        "ταμειο", "προγραμμα 2026", "υποπρογραμμα α",
        "προγραμματος οικονομικης προσαρμογης", "ψηφιακη διαφανεια",
    },
}

# Deterministic patterns — κωδικοί/ποσότητες/νομικές αναφορές ως λάθος τύποι.
TYPE_EXCLUDE_PATTERNS: dict[str, tuple[str, ...]] = {
    "technology": (r"^ν\.?\s*\d", r"^μη\s+ηλεκτρονικ"),
    "product": (r"^τεμ\s*\d+$", r"^[α-ωa-z]{0,3}\d{3,}$", r"^[α-ω]{2,4}[-\s]?\d{4,}$"),
    "service": (r"^προμηθεια (?!υπηρεσι)",),
    "funding program": (
        r"προγραμματικ",             # προγραμματική σύμβαση/περίοδος
        r"^κτιριολογικ",
        r"software assurance",
        r"αδεσποτων ζωων",
        r"^ετησι.{0,6}προγραμματων?$",
        r"προγραμμα διαυγ",
        r"λιμενικ.{0,12}ταμει",
        r"^προγραμμα \d{4}$",
        r"^υποπρογραμμα [α-ω]$",
        r"παρακολουθησ.{0,12}συμμορφωσ",
    ),
}


def is_blocked(entity_type: str, normalized: str) -> bool:
    """Blocklist + pattern έλεγχος για λάθος-τυποποιημένες οντότητες."""
    text = " ".join((normalized or "").split())
    if not text:
        return True
    if text in TYPE_BLOCKLIST.get(entity_type, set()):
        return True
    patterns = TYPE_EXCLUDE_PATTERNS.get(entity_type, ())
    if isinstance(patterns, str):  # guard: μη-tuple θα έκανε iterate σε ΧΑΡΑΚΤΗΡΕΣ
        patterns = (patterns,)
    for pattern in patterns:
        if re.search(pattern, text):
            return True
    return False

# ── Entity & relation taxonomy — ΠΛΗΡΗΣ κάλυψη B2G αγοράς ────────────────
# Καμία ICT προκατάληψη: ένας integrator (Space/Nova) και ένας όμιλος
# τροφίμων, υγείας ή κατασκευών χρησιμοποιούν το ΙΔΙΟ schema.
DEFAULT_LABELS: tuple[str, ...] = (
    # Δρώντες
    "organization",      # φορείς, ανάδοχοι, κοινοπραξίες, θυγατρικές
    "person",            # πρόσωπα (υπογράφοντες, εκπρόσωποι)
    "location",          # τόποι/περιφέρειες/εγκαταστάσεις
    # Αντικείμενο αγοράς
    "technology",        # τεχνολογίες/λύσεις (SIEM, δίκτυα, κλιματισμός…)
    "product",           # προϊόντα/υλικά/εξοπλισμός
    "service",           # υπηρεσίες (συντήρηση, μελέτη, φύλαξη…)
    "project",           # έργα/πράξεις (με κωδικό ή τίτλο)
    "facility",          # υποδομές/κτίρια/δίκτυα/εγκαταστάσεις
    # Πλαίσιο δημόσιας αγοράς
    "funding program",   # ΕΣΠΑ/Ταμείο Ανάκαμψης/EDF/ΠΕΠ…
    "regulation",        # νόμοι/κανονισμοί (NIS2, GDPR, ΚΑΝΑΚ…)
    "standard",          # πρότυπα (ISO, EN, ASTM…)
    "certification",     # πιστοποιητικά/άδειες/εγκρίσεις
    "contract",          # συμβάσεις/συμφωνητικά/παρατάσεις
    "sector",            # κλάδος (υγεία, άμυνα, ενέργεια, κατασκευές…)
    # Ποσότητες/χρόνος
    "amount",            # ποσά/προϋπολογισμοί
    "date",              # ημερομηνίες/προθεσμίες
    "cpv",               # κωδικοί CPV
)

# Σχέσεις (relation extraction — Φάση 3). Επίσης sector-neutral.
RELATION_TYPES: tuple[str, ...] = (
    "PROCURES",        # buyer → product/service/technology
    "SUPPLIES",        # supplier → product/service
    "COMPETES_WITH",   # supplier ↔ supplier
    "FUNDED_BY",       # project → funding program
    "REGULATED_BY",    # sector/technology → regulation
    "CERTIFIED_BY",    # organization → certification/standard
    "LOCATED_IN",      # organization/facility → location
    "EXPIRES_AT",      # contract → date
    "PART_OF",         # project/facility → project/program
    "PARTNERS_WITH",   # organization ↔ organization (κοινοπραξίες)
)

# ── CPV division → κλάδος (ΚΑΙ οι 45 divisions, όχι μόνο ICT) ─────────────
# Χρησιμοποιείται για sector entity + sector-aware φίλτρα/αναφορές.
CPV_DIVISION_SECTORS: dict[str, str] = {
    "01": "Γεωργία & Κτηνοτροφία", "03": "Αλιεία & Δασοκομία",
    "09": "Ενέργεια & Καύσιμα", "14": "Μεταλλεία",
    "15": "Τρόφιμα & Ποτά", "16": "Γεωργικά Μηχανήματα",
    "18": "Ένδυση & Υπόδηση", "19": "Δέρμα & Υφάσματα",
    "20": "Ξυλεία", "21": "Χαρτί & Εκτυπώσεις", "22": "Έντυπα & Γραφική ύλη",
    "24": "Χημικά", "25": "Πλαστικά & Ελαστικά", "26": "Ορυκτά & Μάρμαρα",
    "27": "Είδη Καθαρισμού", "28": "Φαρμακευτικά & Προσωπική φροντίδα",
    "30": "Εξοπλισμός Γραφείου & Πληροφορικής", "31": "Ηλεκτρολογικός Εξοπλισμός",
    "32": "Τηλεπικοινωνίες & Δίκτυα", "33": "Ιατρικά & Νοσοκομειακά",
    "34": "Μεταφορικά Μέσα", "35": "Ασφάλεια & Άμυνα",
    "37": "Μουσικά Όργανα", "38": "Εργαστηριακός Εξοπλισμός",
    "39": "Έπιπλα & Εξοπλισμός Χώρων", "40": "Μηχανήματα Παραγωγής",
    "41": "Υδραυλικός & Θερμικός Εξοπλισμός", "42": "Βιομηχανικά Μηχανήματα",
    "43": "Εξοπλισμός Εξόρυξης", "44": "Κατασκευαστικά Υλικά",
    "45": "Κατασκευές & Δομικά Έργα", "48": "Λογισμικό & Συστήματα",
    "50": "Επισκευές & Συντήρηση", "51": "Εγκαταστάσεις & Εξοπλισμός",
    "55": "Φιλοξενία & Εστίαση", "60": "Μεταφορικές Υπηρεσίες",
    "63": "Ταξιδιωτικές Υπηρεσίες", "64": "Ταχυδρομικές & Τηλεπικ. Υπηρεσίες",
    "65": "Κοινής Ωφέλειας (νερό/αποχέτευση)", "66": "Χρηματοοικονομικές Υπηρεσίες",
    "70": "Ακίνητα", "71": "Αρχιτεκτονικές & Μηχανικές Μελέτες",
    "72": "Υπηρεσίες Πληροφορικής", "73": "Έρευνα & Ανάπτυξη",
    "75": "Δημόσια Διοίκηση", "76": "Πετρελαϊκές Υπηρεσίες",
    "77": "Γεωργικές & Περιβαλλοντικές Υπηρεσίες", "79": "Επαγγελματικές Υπηρεσίες",
    "80": "Εκπαίδευση", "85": "Υγεία & Κοινωνική Μέριμνα",
    "90": "Περιβάλλον & Απορρίμματα", "92": "Πολιτισμός & Αθλητισμός",
    "98": "Άλλες Υπηρεσίες",
}


def infer_sector_from_cpv(cpv_code: str) -> str | None:
    digits = "".join(ch for ch in str(cpv_code or "") if ch.isdigit())
    if len(digits) >= 2:
        return CPV_DIVISION_SECTORS.get(digits[:2])
    return None

# ── Normalization ─────────────────────────────────────────────────────────
_PUNCT_EDGE = " \t\n\r«»\"'“”‘’()[]{}<>.,;:!?·—–-"


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_entity(text: str, *, lower: bool = True) -> str:
    """Καθαρισμένη μορφή για dedup/joining: χωρίς τόνους, στίξη άκρων, κενά."""
    clean = " ".join((text or "").split()).strip(_PUNCT_EDGE)
    clean = strip_accents(clean)
    if lower:
        clean = clean.lower()
    return clean


# ── Span merging (token-classifier έξοδοι, π.χ. NuNER) ────────────────────
def merge_token_entities(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """IOBES/IOB tokens ή απλά spans → ενιαία entities.

    Δέχεται [{text, label, start, end, score?}] και ενώνει διαδοχικά ίδιου
    label όταν τα όρια εφάπτονται (ή καλύπτουν 1 χαρακτήρα κενού).
    """
    merged: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for tok in sorted(tokens, key=lambda t: (t.get("start") or 0)):
        if not tok.get("text"):
            continue
        if (current is not None
                and tok.get("label") == current["label"]
                and (tok.get("start") or 0) <= (current["end"] or 0) + 1):
            current["text"] = (current["text"] + " " + tok["text"]).strip()
            current["end"] = tok.get("end") or current["end"]
            if tok.get("score"):
                current["score"] = min(current.get("score") or 1.0, float(tok["score"]))
        else:
            if current is not None:
                merged.append(current)
            current = {
                "text": tok["text"],
                "label": tok["label"],
                "start": tok.get("start"),
                "end": tok.get("end"),
                "score": float(tok.get("score") or 0.0),
            }
    if current is not None:
        merged.append(current)
    return merged


def dedupe_entities(entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ίδιο (label, normalized) → κρατάμε το μεγαλύτερο span/best score."""
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for ent in entities:
        key = (str(ent.get("label") or ""), normalize_entity(str(ent.get("text") or "")))
        if not key[1]:
            continue
        prev = best.get(key)
        if prev is None:
            best[key] = ent
            continue
        better = ((ent.get("end") or 0) - (ent.get("start") or 0)
                  > (prev.get("end") or 0) - (prev.get("start") or 0))
        if better or float(ent.get("score") or 0) > float(prev.get("score") or 0):
            best[key] = ent
    return list(best.values())


def sanity_filter(entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Απορρίπτει προφανή σκουπίδια του zero-shot μοντέλου:

    - σκέτοι αριθμοί/σύμβολα με label άλλο από amount/date/cpv
    - GLiNER «cpv/amount/date» (τα καλύπτουν ντετερμινιστικά, με ακρίβεια)
    - υπερβολικά μικρά ονόματα (<3 χαρακτήρες normalized) για semantic labels
    """
    out: list[dict[str, Any]] = []
    for ent in entities:
        label = str(ent.get("label") or "")
        text = str(ent.get("text") or "").strip()
        if not text:
            continue
        if ent.get("source") == "gliner":
            if label in ("cpv", "amount", "date"):
                continue
            if not any(ch.isalpha() for ch in text):
                continue
            if len(normalize_entity(text)) < 3:
                continue
            if is_blocked(label, normalize_entity(text)):
                continue
        out.append(ent)
    return out


# ── Ποσά ──────────────────────────────────────────────────────────────────
_MONEY_PATTERNS = (
    re.compile(r"(?P<sym>€|EUR|ευρώ|ΕΥΡΩ)\s?(?P<num>\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})?|\d+(?:,\d{1,2})?)"),
    re.compile(r"(?P<num>\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})?|\d+(?:,\d{1,2})?)\s?(?P<sym>€|EUR|ευρώ|ΕΥΡΩ)"),
)


def parse_greek_amount(raw: str) -> float | None:
    """«850.000,00» → 850000.0 · «1,250.75» → 1250.75 (ευέλικτο)."""
    text = (raw or "").strip().replace(" ", "")
    if not text:
        return None
    has_comma, has_dot = "," in text, "." in text
    if has_comma and has_dot:
        if text.rfind(",") > text.rfind("."):     # 1.250.000,75
            text = text.replace(".", "").replace(",", ".")
        else:                                      # 1,250,000.75
            text = text.replace(",", "")
    elif has_comma:
        head, _, tail = text.rpartition(",")
        text = (head + "." + tail) if len(tail) <= 2 else text.replace(",", "")
    elif has_dot:
        parts = text.split(".")
        if len(parts) > 2 or len(parts[-1]) == 3:  # 1.250.000 → χιλιάδες
            text = "".join(parts)
    try:
        return float(text)
    except ValueError:
        return None


def extract_amounts(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for pattern in _MONEY_PATTERNS:
        for match in pattern.finditer(text or ""):
            raw = match.group("num")
            value = parse_greek_amount(raw)
            if value is None:
                continue
            out.append({
                "label": "amount",
                "text": match.group(0),
                "value": value,
                "start": match.start(),
                "end": match.end(),
                "score": 0.95,
                "source": "deterministic",
            })
    return out


# ── Ημερομηνίες ───────────────────────────────────────────────────────────
_GREEK_MONTHS = {
    # accent-free keys — το lookup γίνεται με strip_accents
    "ιανουαριου": 1, "φεβρουαριου": 2, "μαρτιου": 3, "απριλιου": 4,
    "μαιου": 5, "ιουνιου": 6, "ιουλιου": 7, "αυγουστου": 8,
    "σεπτεμβριου": 9, "οκτωβριου": 10, "νοεμβριου": 11, "δεκεμβριου": 12,
}
_DATE_PATTERNS = (
    re.compile(r"\b(?P<d>\d{1,2})[/\-\.](?P<m>\d{1,2})[/\-\.](?P<y>(?:19|20)\d{2})\b"),
    re.compile(r"\b(?P<y>(?:19|20)\d{2})-(?P<m>\d{2})-(?P<d>\d{2})\b"),
    re.compile(
        r"\b(?P<d>\d{1,2})\s+(?P<month>ιανουαρίου|φεβρουαρίου|μαρτίου|απριλίου|μαΐου|μαιου|"
        r"ιουνίου|ιουλίου|αυγούστου|σεπτεμβρίου|οκτωβρίου|νοεμβρίου|δεκεμβρίου)\s+(?P<y>(?:19|20)\d{2})\b",
        re.IGNORECASE,
    ),
)


def extract_dates(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    source = text or ""
    for pattern in _DATE_PATTERNS:
        for match in pattern.finditer(source):
            groups = match.groupdict()
            try:
                if groups.get("month"):
                    month = _GREEK_MONTHS[strip_accents(groups["month"].lower())]
                else:
                    month = int(groups["m"])
                day, year = int(groups["d"]), int(groups["y"])
                if not (1 <= day <= 31 and 1 <= month <= 12):
                    continue
                iso = f"{year:04d}-{month:02d}-{day:02d}"
            except (KeyError, TypeError, ValueError):
                continue
            out.append({
                "label": "date",
                "text": match.group(0),
                "value": iso,
                "start": match.start(),
                "end": match.end(),
                "score": 0.95,
                "source": "deterministic",
            })
    return out


# ── CPV ───────────────────────────────────────────────────────────────────
_CPV_RE = re.compile(r"\b(\d{8})(?:-\d)?\b")


def extract_cpvs(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for match in _CPV_RE.finditer(text or ""):
        code = match.group(1)
        # Validation με τον ΠΛΗΡΗ χάρτη divisions (όχι εύρος) — πιάνει
        # μόνο πραγματικές οικογένειες CPV, για κάθε τομέα.
        if code[:2] not in CPV_DIVISION_SECTORS:
            continue
        out.append({
            "label": "cpv",
            "text": match.group(0),
            "value": code,
            "start": match.start(),
            "end": match.end(),
            "score": 0.99,
            "source": "deterministic",
        })
    return out


def extract_deterministic(text: str) -> list[dict[str, Any]]:
    """Όλοι οι deterministic extractors μαζί (amount/date/cpv)."""
    return [*extract_amounts(text), *extract_dates(text), *extract_cpvs(text)]
