"""Dark signal → graph entity linking (PURE deterministic — ΟΧΙ LLM!).

Συνδέει τα dark signals με οντότητες που ΞΕΡΟΥΜΕ (εταιρείες/φορείς του
γράφου): «αυτό το signal αφορά εταιρεία/φορέα του γράφου!».

Design:
  • Word-boundary matching (όχι σκουπίδια!) — min 6 chars, Unicode-safe
    lookarounds ώστε «Nova» να μη πιάνει «NovaTech» αλλά να πιάνει «NOVA».
  • Καθαρά deterministic: ίδιο input → ίδιο output. Μηδέν LLM, μηδέν κόστος.
  • Fail-safe: οποιοδήποτε λάθος → [] (ποτέ δεν ρίχνει τον caller).
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

logger = logging.getLogger(__name__)

# Όρια λέξης Unicode-safe (τα \b δεν δουλεύουν σωστά με ελληνικά στο Python).
_L = r"(?<![0-9A-Za-zΑ-Ωα-ωΆ-Ώά-ώ])"
_R = r"(?![0-9A-Za-zΑ-Ωα-ωΆ-Ώά-ώ])"

_MIN_NAME_LEN = 6  # data-driven ονόματα: «Nova»=4 όχι — 6+ = ασφαλές
_MIN_CURATED = 4   # curated λίστα (ΞΕΡΟΥΜΕ τι βάζουμε: ΑΑΔΕ, ΕΦΚΑ, ΑΔΜΗΕ!)

# Λογιστικοί κωδικοί — ΠΟΤΕ οντότητες! («0887 ΚΑΕ» = Κωδικός Αριθμός
# Εξόδων: «Δαπάνες κινητής τηλεφωνίας» — το μάθαμε από τον χρήστη!)
_KAE_RX = re.compile(
    r"^(?:\d{3,4}\s*ΚΑΕ|ΚΑΕ\s*\d{3,4})$", re.IGNORECASE)

# Curated: υπουργεία + μεγάλοι φορείς/οργανισμοί (τα «μυστικά» κρύβονται εδώ!)
_GOV_MINISTRIES = (
    "Υπουργείο Εθνικής Άμυνας", "Υπουργείο Υγείας", "Υπουργείο Παιδείας",
    "Υπουργείο Οικονομικών", "Υπουργείο Εσωτερικών", "Υπουργείο Δικαιοσύνης",
    "Υπουργείο Εξωτερικών", "Υπουργείο Ανάπτυξης", "Υπουργείο Εργασίας",
    "Υπουργείο Υποδομών", "Υπουργείο Περιβάλλοντος", "Υπουργείο Αγροτικής",
    "Υπουργείο Ναυτιλίας", "Υπουργείο Τουρισμού", "Υπουργείο Πολιτισμού",
    "Υπουργείο Ψηφιακής Διακυβέρνησης", "Υπουργείο Κλιματικής",
    "Υπουργείο Προστασίας του Πολίτη", "Υπουργείο Μετανάστευσης",
    "Υπουργείο Κοινωνικής Συνοχής",
    "ΑΑΔΕ", "ΕΦΚΑ", "ΔΕΔΔΗΕ", "ΑΔΜΗΕ", "ΕΥΔΑΠ", "ΕΥΑΘ", "ΟΣΕ", "ΟΑΣΑ",
    "ΕΚΑΒ", "ΕΛΑΣ", "ΓΕΕΘΑ", "ΓΕΣ", "ΓΕΝ", "ΓΕΑ", "ΔΥΠΑ", "ΟΠΕΚΕΠΕ",
    "Πυροσβεστικό Σώμα", "Ελληνική Αστυνομία", "Εθνική Αρχή Διαφάνειας",
    "Ενιαία Αρχή Δημοσίων Συμβάσεων", "ΕΑΔΗΣΥ",
)

# GR relevance — ίδιο pattern με το cyber watchtower (γλώσσα + φορείς!)
_GR_RX = re.compile(
    r"greece|greek|hellenic|athens|thessaloniki|\bgr\b|\bgrc\b|"
    r"ελλ[αά]δ|ελλην|αθην|θεσσαλονικ|"
    r"υπουργε|δημ[οό]ς|περιφ[εέ]ρει|πανεπιστ[ηή]μ|νοσοκομ|"
    r"ααδε|εφκα|δεδδηε|αδμηε|\bα\.?ε\.?\b",
    re.IGNORECASE | re.UNICODE,
)


def is_gr_relevant(text: str) -> bool:
    """Pure: το signal αφορά Ελλάδα/ελληνικό φορέα? (deterministic!)"""
    return bool(_GR_RX.search(text or ""))


def _norm(s: str) -> str:
    """Accent-fold + casefold + collapse: «ΑΘΗΝΑΙΩΝ» == «Αθηναίων» == «αθηναιων»."""
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("ς", "σ")  # τελικό σίγμα → σ («Παιδείας» == «παιδειας»!)
    return re.sub(r"\s+", " ", s).strip().casefold()


# Γενικόλογα που ΔΕΝ είναι χρήσιμα links (θόρυβος στο market graph export!).
# PRE-NORMALIZED (ς→σ!) — το matching γίνεται πάντα πάνω σε _norm()!
_GENERIC_ORG_MARKERS = tuple(
    _norm(g) for g in (
        "κυβερνησ", "ελληνικη δημοκρατια", "φορεισ του δημοσιου", "φορεισ",
        "το δημοσιο", "του δημοσιου", "γενικη γραμματεια", "ελληνικο κρατοσ",
        "η δημοκρατια", "τησ χωρασ", "η κυβερνηση", "the country",
        "your europe",
    )
)

# Exact generic names are rejected by intel matching. They are not real
# entities even though they appear in `linked_entities`.
_GENERIC_ENTITY_EXACT = frozenset(_norm(g) for g in (
    "εταιρεια", "η εταιρεια", "εταιρειεσ", "η επιχειρηση", "επιχειρηση",
    "ο ομιλοσ", "ομιλοσ", "ανωνυμη εταιρεια", "ιδιωτικη κεφαλαιουχικη εταιρεια",
    "α.ε.", "αε", "ι.κ.ε.", "ικε", "ε.π.ε.", "επε", "ο.ε.", "οε",
    "ε.ε.", "εε", "the company", "company", "the group", "group",
))


def is_generic_entity(name: str) -> bool:
    """Pure: reject placeholders like «Η Εταιρεία» / «Α.Ε.» before intel."""
    n = _norm(name)
    if not n:
        return True
    return n in _GENERIC_ENTITY_EXACT or n in _GENERIC_ORG_MARKERS


# ── Θεματικές (ο πίνακας του χρήστη — 5 κατηγορίες!) ─────────────────────────
VALID_THEMES = (
    "Δημόσιο χρήμα", "Επιχειρήσεις", "Απάτες", "Risk", "Early warnings",
)

_THEME_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Δημόσιο χρήμα", (
        "συμβασ", "αναθεσ", "διαγωνισμ", "πληρωμ", "προϋπολογισμ",
        "δημοπρασ", "κήμδησ", "κημδης", "μισθοδοσ", "επιχορηγ",
        "απευθείας αναθεσ", "public procurement", "contract",
        "tender", "budget", "procurement")),
    ("Επιχειρήσεις", (
        "εταιρ", "εταίρ", "συμμετοχ", "μετοχ", "συγχώνευ", "εξαγορά",
        "γκεμ", "αφμ", "συμφέρον", "ομίλ", "συγκέντρωσ",
        "consortium", "holdings", "merger")),
    ("Απάτες", (
        "απάτ", "οικονομικό έγκλημ", "καταδίκ", "κατηγορί", "μίζ",
        "σκανδαλ", "ξέπλυμ", "χρηματισμ", "δωροδοκ", "υπεξαίρεσ",
        "fraud", "corruption", "bribery", "money laundering")),
    ("Risk", (
        "αφερεγγυ", "πτώχευσ", "κυρώσ", "αποκλεισμ", "καθυστερ",
        "πρόστιμ", "καταγγελ", "blacklist", "sanction", "default",
        "εγγύησ", "ρήτρε", "ρευστότητ", "ασφαλιστικά μέτρα")),
    ("Early warnings", (
        "ασυνήθιστ", "αλληλουχί", "ύποπτ", "προειδοποίησ", "red flag",
        "warning", "τροποποίησ", "παράτασ", "εμπιστευτικ", "μυστικ")),
)


_THEME_RULES_NORM: tuple[tuple[str, tuple[str, ...]], ...] = tuple(
    (theme, tuple(_norm(k) for k in kws))
    for theme, kws in _THEME_RULES
)


def classify_themes(text: str) -> list[str]:
    """Pure: ΝΤΕΤΕΡΜΙΝΙΣΤΙΚΗ ταξινόμηση στις 5 θεματικές (0 κόστος!).

    Accent-fold matching («εταιρική» ↔ «εταιρείες» ↔ «εταιρ»!)
    «Δημόσιο χρήμα» · «Επιχειρήσεις» · «Απάτες» · «Risk» · «Early warnings»
    """
    t = _norm(text)
    out: list[str] = []
    for theme, kws in _THEME_RULES_NORM:
        if any(k in t for k in kws):
            out.append(theme)
    return out


def _name_pattern(name: str) -> re.Pattern[str] | None:
    """Compile ένα word-boundary pattern για όνομα (cached!).

    Με 20k+ entities (market graph!) το re.compile per-call ήταν
    απαγορευτικό — το cache κάνει τη διαφορά.
    """
    clean = re.sub(r"\s+", " ", (name or "").strip())
    return _name_pattern_cached(clean)


@lru_cache(maxsize=60000)
def _name_pattern_cached(clean: str) -> re.Pattern[str] | None:
    if len(clean) < _MIN_NAME_LEN:
        return None
    try:
        return re.compile(
            _L + re.escape(clean) + _R, re.IGNORECASE | re.UNICODE)
    except re.error:
        return None


# Generic tokens: ΔΕΝ μετράνε για token-containment (ο LLM τα κόβει συχνά —
# «Παιδείας, Θρησκευμάτων...» χωρίς «Υπουργείο»!).
_GENERIC_TOKENS = frozenset({
    "υπουργειο", "δημος", "δημοσ", "δημου", "δημο", "περιφερεια",
    "περιφερειας", "οργανισμος", "οργανισμου", "εταιρεια", "εταιρειας",
    "ανωνυμη", "μονοπροσωπη", "περιορισμενης", "ευθυνης", "ιδιωτικη",
})


def match_entities(
    text: str, entities: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Pure: βρες ποιες γνωστές οντότητες αναφέρονται στο κείμενο.

    Accent-folded: «ΑΘΗΝΑΙΩΝ» ↔ «Αθηναίων». entities: {"όνομα": {...}}
    Επιστρέφει: [{"name", "kind", "afm", "via"}] — dedup + sorted.
    """
    if not text or not entities:
        return []
    text_n = _norm(text)
    hits: dict[str, dict[str, Any]] = {}
    for name, meta in entities.items():
        name_n = _norm(name)
        # Γρήγορο pre-filter: αν ΚΑΝΕΝΑ token (4+) του ονόματος δεν υπάρχει
        # στο κείμενο → skip πριν το regex (με 20k+ entities = ζωτικό!)
        toks = [t for t in name_n.split() if len(t) >= 4]
        if toks and not any(t in text_n for t in toks):
            continue
        pat = _name_pattern(name_n)
        if pat is None:
            continue
        if pat.search(text_n):
            key = (meta.get("afm") or "") + "|" + name_n
            hits[key] = {
                "name": name,
                "kind": meta.get("kind") or "entity",
                "afm": meta.get("afm") or "",
                "via": "name_match",
            }
    return sorted(hits.values(), key=lambda h: h["name"].lower())


def mentions(text: str, name: str) -> bool:
    """Pure: αναφέρεται το όνομα στο κείμενο (accent-folded, word-bounded);

    Ίδια λογική με match_entities: token pre-filter (4+) → regex στο
    normalized κείμενο. Για company OSINT scan (dark/telegram pool!).
    """
    if not text or not name:
        return False
    text_n = _norm(text)
    name_n = _norm(name)
    toks = [t for t in name_n.split() if len(t) >= 4]
    if toks and not any(t in text_n for t in toks):
        return False
    pat = _name_pattern(name_n)
    return bool(pat and pat.search(text_n))


def resolve_entity_names(
    names: list[str], known_entities: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """LLM-extracted names → γνωστές οντότητες του γράφου (normalized!).

    Στάδια: (1) exact normalized, (2) containment (normalized known ⊂ llm name),
    (3) token-containment (distinctive tokens του known ⊆ llm — π.χ. LLM
    «Παιδείας, Θρησκευμάτων και Αθλητισμού» ↔ γράφος «Υπουργείο Παιδείας»!).
    Deterministic verification ΠΑΝΤΑ — ο LLM προτείνει, ο γράφος επαληθεύει!
    """
    if not names or not known_entities:
        return []
    norm_index: dict[str, tuple[str, dict[str, Any]]] = {}
    for name, meta in known_entities.items():
        norm_index.setdefault(_norm(name), (name, meta))
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for llm_name in names:
        n = _norm(llm_name)
        if len(n) < 4:
            continue
        hit = norm_index.get(n)
        if hit is None:
            for kn, cand in norm_index.items():
                if len(kn) >= 6 and kn in n:
                    hit = cand
                    break
        # (3) Token-containment: τα distinctive tokens του γνωστού ⊆ LLM name
        # (generic «υπουργείο/δήμος/α.ε.» ΔΕΝ απαιτούνται — ο LLM τα κόβει!)
        if hit is None:
            n_toks = set(re.findall(r"[^\W\d_]+", n))
            for kn, cand in norm_index.items():
                ktoks = [t for t in re.findall(r"[^\W\d_]+", kn)
                         if len(t) >= 5 and t not in _GENERIC_TOKENS]
                if ktoks and all(t in n_toks for t in ktoks):
                    hit = cand
                    break
        if hit and hit[0].casefold() not in seen:
            seen.add(hit[0].casefold())
            out.append({"name": hit[0],
                        "kind": hit[1].get("kind") or "entity",
                        "afm": hit[1].get("afm") or "",
                        "via": "llm_entity"})
    return out


async def load_known_entities(db: Any) -> dict[str, dict[str, Any]]:
    """Φόρτωσε οντότητες του γράφου (εταιρείες + φορείς + υπουργεία).

    Πηγές: curated υπουργεία/οργανισμοί + company_profiles (ΓΕΜΗ!) +
    contracting_authorities + tenders.authority_name (x1432!) +
    tender_awards contractors + awarded suppliers + company_cards.
    Fail-safe: ό,τι φορτώθηκε (partial = OK!).
    """
    out: dict[str, dict[str, Any]] = {}

    def _add(name: Any, kind: str, afm: Any = "",
             min_len: int = _MIN_NAME_LEN) -> None:
        clean = str(name or "").strip()
        if len(clean) >= min_len and clean not in out:
            out[clean] = {"kind": kind, "afm": str(afm or "")}

    for m in _GOV_MINISTRIES:
        _add(m, "authority", "", _MIN_CURATED)

    try:
        async for doc in db["company_profiles"].find(
                {"afm": {"$exists": True}},
                {"afm": 1, "name_el": 1, "names_en": 1}):
            afm = doc.get("afm")
            _add(doc.get("name_el"), "company", afm)
            for alt in (doc.get("names_en") or []):
                _add(alt, "company", afm)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[DarkLink] company_profiles load failed: %s", exc)

    try:
        async for doc in db["contracting_authorities"].find(
                {}, {"official_name": 1}):
            # scrape artifact: «NAME | Διαχείριση Διαγωνισμών» → ΠΡΩΤΗ γραμμή!
            raw = str(doc.get("official_name") or "")
            name0 = raw.split("\n")[0].split("|")[0].strip()
            _add(name0, "authority")
    except Exception as exc:  # noqa: BLE001
        logger.debug("[DarkLink] contracting_authorities load failed: %s", exc)

    try:
        for a in await db["tenders"].distinct("authority_name"):
            _add(a, "authority")
    except Exception as exc:  # noqa: BLE001
        logger.debug("[DarkLink] tenders authority_name failed: %s", exc)

    try:
        for w in await db["tender_awards"].distinct("award_contractor"):
            _add(w, "company")
    except Exception as exc:  # noqa: BLE001
        logger.debug("[DarkLink] tender_awards contractors failed: %s", exc)

    try:
        for n in await db["tenders"].distinct("awarded_supplier_name"):
            _add(n, "company")
    except Exception as exc:  # noqa: BLE001
        logger.debug("[DarkLink] awarded suppliers failed: %s", exc)

    try:
        async for doc in db["company_cards"].find({}, {"name": 1, "afm": 1}):
            _add(doc.get("name"), "company", doc.get("afm"))
    except Exception as exc:  # noqa: BLE001
        logger.debug("[DarkLink] company_cards load failed: %s", exc)

    # 📈 MARKET GRAPH orgs — auto-extracted από 220k έγγραφα (entity_canonical!)
    # ΜΟΝΟ «καθαρά»: 2+ λέξεις ΚΑΙ 10+ chars (skip «112 ΠΜ»/«0887 ΚΑΕ»!) +
    # non-generic + ΟΧΙ γενικόλογα («Κυβέρνηση», «Ελληνική Δημοκρατία»!)
    try:
        async for doc in db["entity_canonical"].find(
                {"entity_type": "organization", "generic": {"$ne": True}},
                {"canonical_name": 1}):
            name = str(doc.get("canonical_name") or "").strip()
            # Ποιότητα: 2+ λέξεις & 5+ chars — ΟΧΙ 10+ chars: τα «112 ΠΜ»
            # (112 Πτέρυγα Μάχης!), «1Η Υ.ΠΕ», «123 ΣΤΕ» = ΝΟΜΙΜΟΙ φορείς!
            if len(name) < 5 or len(name.split()) < 2:
                continue
            if _KAE_RX.match(name):
                continue  # «0887 ΚΑΕ» = λογιστικός κωδικός (ΟΧΙ org!)
            if name.islower():
                continue  # όλα πεζά = scrape fragment («υγειονομικών υπηρεσιών»!)
            if re.search(r"(?<![0-9A-Za-zΑ-Ωα-ωΆ-Ώά-ώ])\w \w(?![0-9A-Za-zΑ-Ωα-ωΆ-Ώά-ώ])", name):
                continue  # «Ε Λ Λ Η Ν Ι Κ Η» artifacts (μονά γράμματα!)
            name_n = _norm(name)
            if any(g in name_n for g in _GENERIC_ORG_MARKERS):
                continue
            _add(name, "organization", "", 5)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[DarkLink] entity_canonical load failed: %s", exc)

    return out


async def link_pool_signals(db: Any, limit: int = 200) -> dict[str, Any]:
    """Σύνδεσε τα πρόσφατα signals του dirty pool με γνωστές οντότητες.

    Γράφει linked_entities στο κάθε doc. Επιστρέφει stats (fail-safe).
    """
    try:
        entities = await load_known_entities(db)
        if not entities:
            return {"entities_known": 0, "signals_scanned": 0, "linked": 0}
        checked = 0
        linked = 0
        cursor = db["dark_signals_raw"].find(
            {"$or": [
                {"linked_entities": {"$exists": False}},
                {"themes": {"$exists": False}},  # ΚΑΙ τα ήδη-linked!
            ]},
            {"text": 1, "sanitized_summary": 1, "source_type": 1},
        ).sort("collected_at", -1).limit(limit)
        docs = await cursor.to_list(limit)
        for doc in docs:
            checked += 1
            text = str(
                doc.get("text") or ""
            ) + "\n" + str(doc.get("sanitized_summary") or "")
            hits = match_entities(text, entities)
            # LLM entities (από triage!) → deterministic verification!
            triage = doc.get("triage_result") or {}
            llm_entities = triage.get("entities") or []
            if llm_entities:
                have = {h["name"].casefold() for h in hits}
                for h in resolve_entity_names(llm_entities, entities):
                    if h["name"].casefold() not in have:
                        hits.append(h)
                        have.add(h["name"].casefold())
            if hits:
                linked += 1
            await db["dark_signals_raw"].update_one(
                {"_id": doc["_id"]},
                {"$set": {"linked_entities": hits,
                          "themes": classify_themes(text),
                          "gr_relevant": (is_gr_relevant(text)
                                          or doc.get("source_type")
                                          in ("gr_media", "vouliwatch")),
                          "linked_at": datetime.now(timezone.utc)}},
            )
        return {
            "entities_known": len(entities),
            "signals_scanned": checked,
            "linked": linked,
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("[DarkLink] link_pool_signals failed: %s", exc)
        return {"error": str(exc)[:200]}
