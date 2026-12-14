"""Entity resolution / canonicalization — Phase 3 (deterministic, production).

Το πρόβλημα: το NER βγάζει «Γ.Ν. Άρτας», «Γενικό Νοσοκομείο Άρτας»,
«Νοσοκομείου Άρτας» ως τρεις ξεχωριστές οντότητες. Χωρίς canonicalization
τα edges δεν ενοποιούνται και το «ποιος αγοράζει τι» γίνεται θόρυβος.

Λύση (ντετερμινιστική, χωρίς LLM):
1. Καθαρισμός νομικών μορφών (Α.Ε./Ε.Π.Ε./Ο.Ε./Ι.Κ.Ε./Ν.Π.Δ.Δ. …).
2. Επέκταση συνηθισμένων δημόσιων συντομογραφιών (Γ.Ν.→ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ…).
3. Ταίριασμα με τους ΚΑΤΑΛΟΓΟΥΣ ΜΑΣ (αναθέτουσες αρχές από ΚΗΜΔΗΣ,
   ανάδοχοι/competitors) — τα επίσημα ονόματα είναι ο κανόνας.
4. Συντηρητικό token-containment για υπολοιπόμενες παραλλαγές.
"""
from __future__ import annotations

import re
from typing import Any

from backend.core.semantic.rules import normalize_entity, strip_accents

# Νομικές μορφές που κόβονται από το τέλος (δεν αλλάζουν την ταυτότητα).
_LEGAL_FORM_TOKENS = {
    "αε", "αεπ", "αει", "επε", "οε", "εε", "ικε",
    "ανωνυμη", "εταιρεια", "ιδιωτικη", "κεφαλαιουχικη", "μονοπροσωπη",
    "περιορισμενης", "ευθυνης",
    "νπδδ", "νπιδ", "δημοσιο", "ιδρυμα", "φορέας", "φορεας",
}
_TRAILING_RE = re.compile(
    r"[\s,.\-–&]+$|[\s,.\-–&]+(α\.?ε\.?|ε\.?π\.?ε\.?|ο\.?ε\.?|ε\.?ε\.?|ι\.?κ\.?ε\.?|"
    r"α\.?ε\.?π\.?|ν\.?π\.?δ\.?δ\.?|ν\.?π\.?ι\.?δ\.?|ltd|s\.?a\.?|gmbh|inc|co)$",
    re.IGNORECASE,
)

# Δημόσιες συντομογραφίες → πλήρεις λέξεις (ελληνικά).
_ABBREVIATIONS: tuple[tuple[str, str], ...] = (
    ("γ.ν.", "γενικο νοσοκομειο"),
    ("γ ν", "γενικο νοσοκομειο"),
    ("γ.ν.α.", "γενικο νοσοκομειο αθηνων"),
    ("π.α.γ.ν.ι.", "πανεπιστημιακο γενικο νοσοκομειο ιωαννινων"),
    ("π.γ.ν.", "πανεπιστημιακο γενικο νοσοκομειο"),
    ("κ.υ.", "κεντρο υγειας"),
    ("δ.ε.η.", "δημοσια επιχειρηση ηλεκτρισμου"),
    ("δεη", "δημοσια επιχειρηση ηλεκτρισμου"),
    ("ο.τ.ε.", "οργανισμος τηλεπικοινωνιων ελλαδος"),
    ("οτε", "οργανισμος τηλεπικοινωνιων ελλαδος"),
    ("ε.υ.δ.α.π.", "εταιρεια υδρευσης αποχετευσης"),
    ("ευδαπ", "εταιρεια υδρευσης αποχετευσης"),
    ("α.δ.μ.η.ε.", "ανεξαρτητος διαχειριστης μεταφορας ηλεκτρικης ενεργειας"),
    ("αδμηε", "ανεξαρτητος διαχειριστης μεταφορας ηλεκτρικης ενεργειας"),
    ("δ.ε.δ.δ.η.ε.", "δημοσια επιχειρηση δικτυων διανομης ηλεκτρικης ενεργειας"),
    ("ε.κ.α.β.", "ενιαιο κεντρο αποθεματοποιησης υγειονομικου υλικου"),
    ("εκαβ", "ενιαιο κεντρο αποθεματοποιησης υγειονομικου υλικου"),
    ("δ.ο.υ.", "δημοσια οικονομικη υπηρεσια"),
    ("δου", "δημοσια οικονομικη υπηρεσια"),
    ("ε.φ.κ.α.", "ηλεκτρονικος εθνικος φορεας κοινωνικης ασφαλισης"),
    ("εφκα", "ηλεκτρονικος εθνικος φορεας κοινωνικης ασφαλισης"),
)

# Entity types που συμμετέχουν στην canonicalization (τα υπόλοιπα μένουν ως έχουν).
CANONICAL_TYPES = ("organization", "location", "technology", "product", "service",
                   "funding program", "regulation", "certification", "standard",
                   "project", "facility", "sector", "date",
                   "person", "amount", "cpv", "contract")


def expand_abbreviations(text: str) -> str:
    low = f" {(text or '').lower()} "
    for abbr, full in _ABBREVIATIONS:
        low = low.replace(f" {abbr} ", f" {full} ")
    return low.strip()


_GENERIC_LEAD_TOKENS = {
    "ανωνυμη", "εταιρεια", "εταιρεία", "ιδιωτικη", "κεφαλαιουχικη", "μονοπροσωπη",
    "περιορισμενης", "ευθυνης", "οργανισμος", "οργανισμοσ",
}


# ── Technology: μόνο ΟΝΟΜΑΣΤΙΚΕΣ τεχνολογίες/λύσεις ───────────────────────
# Το zero-shot «technology» γεμίζει με γενικόλογα («συστήματος», «πλατφόρμα»).
# Production κανόνας: δεκτό ΜΟΝΟ αν (α) υπάρχει λατινικό/ακρωνυμικό όνομα
# (TETRA, SIEM, LCD, JavaScript) ή (β) ταιριάζει σε curated λεξικό λύσεων.
_TECH_SOLUTION_RE = re.compile(
    r"(τηλεϊατρικ|τηλεματικ|βιντεοεπιτηρ|βιντεοπαρακολουθ|κυβερνοασφαλ|"
    r"data center|cloud\b|τηλεπικοινων|ασφαλει.{0,10}δεδομενων|"
    r"internet of things|iot\b|scada|plc\b|crm\b|erp\b|gis\b|sap\b|siem\b|"
    r"soc\b|edr\b|xdr\b|firewall|vpn\b|voip\b|5g\b|4g\b|tetra\b|galileo|"
    r"rfid|machine learning|blockchain|\bapi\b|saas|iaas|paas|"
    r"data warehouse|\bbi\b|etl\b|virtualiz|kubernetes|docker|linux|windows|"
    r"oracle|sql|mysql|javascript|python|\bjava\b|php\b|\.net\b)",
    re.IGNORECASE,
)
# Γνωστά ακρωνύμια τεχνολογίας — το zero-shot φέρνει σκουπίδια με Latin tokens
# (DNase, website, READER KIT), άρα ΔΕΝ δεχόμαστε «ό,τι έχει λατινικά»:
# μόνο whitelist + λεξικό λύσεων.
_TECH_ACRONYMS = {
    "siem", "soc", "edr", "xdr", "soar", "tetra", "gps", "gis", "rfid", "bms",
    "scada", "plc", "cms", "dms", "erp", "crm", "lms", "his", "lis", "pacs",
    "voip", "vpn", "api", "saas", "iaas", "paas", "nvr", "dvr", "ups", "lan",
    "wan", "wifi", "5g", "4g", "vdsl", "led", "lcd", "oled", "iot", "ai", "ml",
    "bi", "etl", "sql", "php", "sap", "cmm", "cnc", "hvac", "gws", "scs",
}


def is_named_technology(normalized: str) -> bool:
    text = " ".join((normalized or "").split())
    if not text:
        return False
    if isinstance(_TECH_SOLUTION_RE.search(text), re.Match):
        return True
    words = set(text.replace("-", " ").replace(".", " ").split())
    if words & _TECH_ACRONYMS:
        return True
    return False


def canonical_key(entity_type: str, text: str) -> str:
    """Κλειδί ταυτότητας: normalized + νομικές μορφές έξω + συντομογραφίες μέσα."""
    base = expand_abbreviations(normalize_entity(text))
    prev = None
    while prev != base:
        prev = base
        base = _TRAILING_RE.sub("", base).strip()
        tokens = [t for t in base.split() if t and t not in _LEGAL_FORM_TOKENS]
        while len(tokens) > 2 and tokens[0] in _GENERIC_LEAD_TOKENS:
            tokens.pop(0)
        base = " ".join(tokens)
    return base


def _stems(key: str) -> set[str]:
    """Στελέχη tokens (clip 4) — πιάνει κλίσεις: νοσοκομείου/νοσοκομείο."""
    return {t[:4] for t in (key or "").split() if len(t) >= 4}


def same_entity(entity_type: str, key_a: str, key_b: str) -> bool:
    """Συντηρητικός έλεγχος ταυτότητας: exact ή containment με ≥2 κοινά στελέχη."""
    if not key_a or not key_b:
        return False
    if key_a == key_b:
        return True
    a, b = _stems(key_a), _stems(key_b)
    if len(a) < 2 or len(b) < 2:
        return False
    common = a & b
    if len(common) < 2:
        return False
    return a.issubset(b) or b.issubset(a)


def resolve_against_registry(
    entity_type: str,
    text: str,
    registry: dict[str, str],
) -> tuple[str, str, str] | None:
    """Ταίριασμα με επίσημο κατάλογο (αναθέτουσες/ανάδοχοι).

    registry: {canonical_key: official_name}
    Επιστρέφει (canonical_key, canonical_name, method) ή None.
    """
    if entity_type not in ("organization", "location"):
        return None
    key = canonical_key(entity_type, text)
    if not key:
        return None
    if key in registry:
        return key, registry[key], "registry_exact"
    for reg_key, official in registry.items():
        if same_entity(entity_type, key, reg_key):
            return reg_key, official, "registry_contains"
    return None


def canonical_for(
    entity_type: str,
    text: str,
    registry: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Πλήρης απόφαση canonicalization για μια οντότητα (χωρίς LLM)."""
    key = canonical_key(entity_type, text)
    if entity_type in ("organization", "location") and registry:
        match = resolve_against_registry(entity_type, text, registry)
        if match:
            reg_key, official, method = match
            return {"canonical_key": reg_key, "canonical_name": official,
                    "method": method}
    display = " ".join(w.capitalize() for w in key.split()) if key else normalize_entity(text)
    return {"canonical_key": key, "canonical_name": display, "method": "normalized"}


# ── Boilerplate / generic ονόματα που ΔΕΝ είναι πραγματικοί οργανισμοί ────
# «ΕΛΛΗΝΙΚΗ ΔΗΜΟΚΡΑΤΙΑ», «ΕΣΗΔΗΣ», «Τμήμα Προμηθειών»… — letterhead fragments
# που μολύνουν τα edges αν τα αφήσουμε (π.χ. «Νοσοκομείου LOCATED_IN ΑΡΤΑΣ»).
_GENERIC_ORG_PHRASES = {
    "ελληνικη δημοκρατια", "εσηδης", "εθνικο συστημα ηλεκτρονικων δημοσιων συμβασεων",
    "κυβερνησης", "επιτελικο κρατος", "αναθετουσα αρχη", "αναθετουσα αρχες",
    "τμημα προμηθειων", "υπηρεσια προμηθειων", "γραφειο προμηθειων",
    "κεντρικης δημοσιας διοικησης", "δημοσια διοικηση", "δημοσιο",
    "νομαρχια", "περιφερεια", "δημος", "υπουργειο", "νοσοκομειο", "συμβουλιο",
    "επιτροπη", "επιτροπης", "επιτροπες", "οργανισμος", "ιδρυμα", "φορέας", "φορεας",
    "εταιρεια", "υπηρεσιες", "ταμειο", "γενικη διευθυνση", "διευθυνση",
    "αποκεντρωμενη διοικηση", "δικαστηριο", "πανεπιστημιο", "σχολειο",
}
_GENERIC_ORG_TOKENS = {
    "ελληνικη", "δημοκρατια", "εσηδης", "κυβερνησης", "επιτελικο", "κρατος",
    "αναθετουσα", "αρχη", "αρχες", "τμημα", "προμηθειων", "προμηθειες",
    "διευθυνση", "γενικη", "υπηρεσια", "υπηρεσιες", "γραφειο", "συμβουλιο",
    "συμβουλιου", "επιτροπη", "επιτροπης", "οργανισμος", "νομαρχια",
}


def is_generic_org(normalized: str) -> bool:
    """True για boilerplate/γενικόλογα που δεν αποτελούν οντότητα-οργανισμό."""
    text = " ".join((normalized or "").split())
    if not text:
        return True
    if text in _GENERIC_ORG_PHRASES:
        return True
    tokens = text.split()
    if len(tokens) == 1:
        return True  # μεμονωμένο τεμάχιο («νοσοκομειου») — όχι ταυτότητα
    return all(t in _GENERIC_ORG_TOKENS for t in tokens)


# ── Type-aware quarantine: standards/regulations/certifications ───────────
# Το zero-shot NER παράγει πεζολόγιο («τεχνικές προδιαγραφές») ως standard.
# Μόνο ό,τι ΜΟΙΑΖΕΙ με πρότυπο/κανονισμό/πιστοποιητικό περνάει.
_STANDARD_RE = re.compile(
    r"(iso\b|iec\b|en\s?\d|bs\s?en|astm\b|ansi\b|itu\b|etsi\b|fips\b|"
    r"ελοτ\b|elot\b|\bce\b|gdpr|nis\s?2|pci\s?dss|soc\s?2|iso/iec)",
    re.IGNORECASE,
)
_REGULATION_RE = re.compile(
    r"(ν\.?\s?\d|νομ(ος|ου|οθεσ)|π\.?\s?δ\.?|προεδρικ|κ\.?\s?υ\.?\s?α|"
    r"υπουργικ(η|ης)\s+αποφασ|οδηγι|κανονισμ|φεκ\b|\b\d{4}/\d{1,4}\b|"
    r"ν\.?δ\.?|αν\.?\s?νομ|κωδικα)",
    re.IGNORECASE,
)
_FUNDING_TRIGGERS = (
    "προγραμμα", "ταμει", "εσπα", "ταα", "πεπ", "ετπα", "ελλάδα 2.0", "ελλαδα 2.0",
    "2021-2027", "2014-2020", "edf", "ελκακ", "horizon", "cef", "life", "erasmus",
    "ψηφιακ", "ανταγωνιστικοτητα", "περιφερειακ", "συνοχη", "recovery", "rff",
)
_FUNDING_GENERIC = {
    "προγραμμα", "προγραμματα", "προγραμματων", "ετησιων προγραμματων",
    "χρηματοδοτικα προγραμματα", "χρηματοδοτικο προγραμμα",
    "τομεακα και περιφερειακα προγραμματα", "αναπτυξιακα προγραμματα",
    "προγραμματικη περιοδος", "προγραμματικη συμβαση",
}
_BARE_TYPE_WORDS = {"υπηρεσιες", "υπηρεσια", "προμηθειες", "προμηθεια", "προιον",
                    "προιοντα", "τεχνολογια", "εξοπλισμος", "συστημα", "συστηματα",
                    "εργο", "εργα", "εγγραφο", "εγγραφα"}


def is_meaningful(entity_type: str, normalized: str) -> bool:
    """Type-aware έλεγχος: επιστρέφει False για πεζολόγιο/θόρυβο του NER."""
    text = " ".join((normalized or "").split())
    if not text or len(text) < 3:
        return False
    if text in _BARE_TYPE_WORDS:
        return False
    if entity_type == "technology":
        return is_named_technology(text)
    if entity_type == "standard":
        return bool(_STANDARD_RE.search(text))
    if entity_type == "regulation":
        return bool(_REGULATION_RE.search(text))
    if entity_type == "certification":
        if _STANDARD_RE.search(text):
            return True
        return "πιστοποιητικ" in text or "βεβαιωσ" in text or "αδεια" in text
    if entity_type == "funding program":
        if "προγραμματικ" in text or text in _FUNDING_GENERIC:
            return False
        return any(trigger in text for trigger in _FUNDING_TRIGGERS)
    return True


def cluster_orgs(
    items: list[tuple[str, str, int]],
    registry: dict[str, str],
) -> dict[str, tuple[str, str, str]]:
    """Union-find clustering για organizations/locations.

    items: [(normalized, display_text, count)] — distinct ονόματα από τα entities.
    registry: {canonical_key: official_name} από ΚΗΜΔΗΣ.
    Επιστρέφει {normalized: (canonical_key, canonical_name, method)}.

    Deterministic: blocking στο πρώτο στέλεχος (γρήγορο), containment με ≥2
    κοινά στελέχη, registry προτεραιότητα. Χωρίς LLM.
    """
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        root = x
        while parent.get(root, root) != root:
            root = parent[root]
        while parent.get(x, x) != root:
            parent[x], x = root, parent[x]
        return root

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    names = {normalized for normalized, _, _ in items if normalized}
    # Matching ΚΑΝΟΝΙΚΟΠΟΙΗΜΕΝΩΝ κλειδιών (με expand συντμήσεων) — αλλιώς
    # «γ.ν. αρτας» δεν ενώνεται με «γενικο νοσοκομειο αρτας».
    key_of = {name: (canonical_key("organization", name) or name) for name in names}
    for name in names:
        parent.setdefault(name, name)

    # Blocking: bucket με βάση το πρώτο στέλεχος (αποφυγή O(N²))
    buckets: dict[str, list[str]] = {}
    for name in names:
        stems = sorted(_stems(key_of[name]))
        if not stems:
            continue
        buckets.setdefault(stems[0], []).append(name)
    for bucket in buckets.values():
        for i, a in enumerate(bucket):
            for b in bucket[i + 1:]:
                if same_entity("organization", key_of[a], key_of[b]):
                    union(a, b)

    # Registry anchoring: κάθε cluster παίρνει το επίσημο όνομα αν το αγγίζει
    reg_by_stem: dict[str, list[tuple[str, str]]] = {}
    for key, official in registry.items():
        stems = sorted(_stems(key))
        if stems:
            reg_by_stem.setdefault(stems[0], []).append((key, official))
    cluster_registry: dict[str, tuple[str, str]] = {}
    for name in names:
        stems = sorted(_stems(key_of[name]))
        if not stems:
            continue
        for key, official in reg_by_stem.get(stems[0], []):
            if same_entity("organization", key_of[name], key) or key_of[name] == key:
                root = find(name)
                prev = cluster_registry.get(root)
                if prev is None or len(official) > len(prev[1]):
                    cluster_registry[root] = (key, official)
    # Exact registry keys ορίζουν τον εαυτό τους
    for name in names:
        if key_of[name] in registry:
            cluster_registry[find(name)] = (key_of[name], registry[key_of[name]])

    count_by_name = {normalized: count for normalized, _, count in items}
    display_by_name = {normalized: display for normalized, display, _ in items}
    best_member: dict[str, str] = {}
    for name in names:
        root = find(name)
        current = best_member.get(root)
        if current is None or count_by_name.get(name, 0) > count_by_name.get(current, 0):
            best_member[root] = name

    out: dict[str, tuple[str, str, str]] = {}
    for name in names:
        root = find(name)
        if root in cluster_registry:
            ckey, cname = cluster_registry[root]
            out[name] = (ckey, cname, "registry")
        else:
            member = best_member[root]
            key = canonical_key("organization", member)
            display = display_by_name.get(member) or member
            out[name] = (key or member, display, "cluster")
    return out


def canonicalize_rules_fingerprint() -> str:
    """Fingerprint κανόνων — για invalidations αν αλλάξουν οι κανόνες."""
    import hashlib

    raw = "|".join(sorted(_LEGAL_FORM_TOKENS)) + "|" + "|".join(
        f"{a}->{b}" for a, b in _ABBREVIATIONS)
    return hashlib.sha1(strip_accents(raw).encode()).hexdigest()
