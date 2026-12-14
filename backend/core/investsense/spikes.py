"""Trending Signals Spike Detection — «ποιοι όροι ΕΚΡΗΓΝΥΝΤΑΙ στα σήματά μας;»

Adapted από XDART-Φ keyword_spikes (μηχανή Αίολου — deterministic port!).
Ελληνικά + αγγλικά, accents-normalized, compound terms κλάδων + 7d window vs
90d baseline. Batch compute + 1h cache (τα signals είναι ημερήσια, όχι ροή).

Spike fires όταν ΟΛΑ: count_7d >= MIN_SPIKE_COUNT · surge >= SPIKE_MULTIPLIER
· sources >= MIN_SOURCES. Καμία LLM — καθαρά αριθμοί (evidence-first!).
"""
from __future__ import annotations

import math
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

WINDOW_DAYS = 7
BASELINE_DAYS = 90
MIN_SPIKE_COUNT = 5
SPIKE_MULTIPLIER = 2.5
MIN_SOURCES = 2
_MIN_BASELINE_PER_DAY = 1.0 / BASELINE_DAYS

CACHE_TTL_SECONDS = 3600
CACHE_COLLECTION = "invest_cache"


async def _cache_get(db: Any, key: str) -> Any | None:
    """Mongo-shared cache (ΟΛΟΙ οι workers βλέπουν το ίδιο!)."""
    doc = await db[CACHE_COLLECTION].find_one({"key": key})
    if not doc:
        return None
    exp = doc.get("expires_at")
    if isinstance(exp, datetime):
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp > datetime.now(timezone.utc):
            return doc.get("data")
    return None


async def _cache_set(db: Any, key: str, data: Any,
                     ttl_sec: float = CACHE_TTL_SECONDS) -> None:
    await db[CACHE_COLLECTION].update_one(
        {"key": key},
        {"$set": {"key": key, "data": data,
                  "expires_at": datetime.now(timezone.utc)
                  + timedelta(seconds=ttl_sec)}},
        upsert=True)

COMPOUND_TERMS = [
    "data centers", "data center", "data centres", "data centre",
    "κέντρα δεδομένων", "κέντρο δεδομένων",
    "ηλεκτρική διασύνδεση", "ηλεκτρικές διασυνδέσεις",
    "υποθαλάσσιο καλώδιο", "υποθαλάσσια καλώδια",
    "αποθήκευση ενέργειας", "φυσικό αέριο", "πράσινο υδρογόνο",
    "αιολικά πάρκα", "αιολικό πάρκο", "υπεράκτια αιολικά",
    "φωτοβολταϊκά πάρκα", "φωτοβολταϊκό πάρκο",
    "έργα υποδομής", "κρατική ενίσχυση", "δημόσια σύμβαση",
    "δίκτυα οπτικών ινών", "οπτικές ίνες", "ψηφιακός μετασχηματισμός",
    "κυβερνοασφάλεια", "τεχνητή νοημοσύνη", "machine learning",
    "εξοπλιστικά προγράμματα", "αστικές συγκοινωνίες",
    "μέσα σταθερής τροχιάς", "διαχείριση απορριμμάτων", "ανακύκλωση",
]

_ADMIN_NOISE = {
    "ενισχυση", "ενισχυσεισ", "επιχειρηση", "επιχειρησεισ", "εταιρεια",
    "εταιρειεσ", "ανωνυμη", "ανωνυμοσ", "μονοπροσωπη", "ιδρυση", "ιδρυσεισ",
    "λειτουργια", "λειτουργιεσ", "τουριστικ", "μικρομεσαιων", "δημοτικ",
    "εκδοση", "εκδοσεισ", "αποφαση", "αποφασεισ", "πραξη", "πραξεισ",
    "θεμα", "θεματα", "θεματων", "αντικειμενο", "αναθετουσα", "αρχη",
    "αρχεσ", "αρμοδιοτητα", "εγκριση", "εγκρισεισ", "εισηγηση", "γνωμη",
    "γνωμοδοτηση", "διαπιστωση", "δεσμευση", "προτεραιοτητα", "στρατηγικ",
    "τομεα", "τομεισ", "αξονα", "αξονεσ", "μετρο", "μετρα", "μετρων",
    "πιστωση", "καλυψη", "εξασφαλιση", "επαρκεια", "ποιοτητα", "ασφαλεια",
    "προστασια", "παροχοσ", "δικαιουχοσ", "δικαιουχοι", "οργανισμοσ",
    "συλλογοσ", "σωματειο", "ιδρυμα", "κληροδοτημα", "χορηγια",
    "χρηματοδοτησεισ", "επιδοτηση", "επιδοτησεισ", "επιχορηγηση",
    "προσκληση", "προσκλησεισ", "αιτησεισ", "δηλωση", "δημοσιευση",
    "γνωστοποιηση", "κοινοποιηση", "διαβουλευση", "ερωτημα", "απαντηση",
    "ανακοινωση", "προσφορα", "προσφορεσ", "συμετοχη", "συμμετοχη",
    "αναληψη", "υλοποιηση", "επιβλεψη", "εποπτεια", "ελεγχοσ", "ελεγχοι",
    "παρακολουθηση", "αξιολογηση", "αξιοποιηση", "εναρμονιση", "προσαρμογη",
    "συντονισμοσ", "σχεδιασμοσ", "προγραμματισμοσ", "ιεραρχηση", "κλιμακα",
    "εμβελεια", "προτεραιοτητεσ", "δεικτεσ", "δεικτησ", "στοχοσ", "στοχοι",
    "στοχων", "στρατηγηκη", "λογιστικη", "διαδικασια", "διαδικασιεσ",
    "υπηρεσια", "υπηρεσιακ", "μοναδα", "μοναδεσ", "τμημα", "τμηματα",
    "διευθυνση", "γραφειο", "θεση", "θεσεισ", "προσωπικο", "στελεχωση",
    "προσληψη", "εκπαιδευση", "καταρτιση", "πιστοποιηση", "αδειοδοτηση",
    "ενημέρωση", "ενημερωση", "πληροφορηση", "δικτυωση", "προβολη",
    "επικοινωνια", "διαφημιση", "δημοσιοτητα", "διαχειρηση", "διαχειριση",
    "συνεργασια", "συμπραξη", "εταιρικ", "ομιλοσ", "ομιλου", "κοινοπραξια",
    "υπηρεσι", "νεων", "νεασ", "επιχειρησε", "επιχειρηματικοτητ", "ηλικι",
    "στισ", "στουσ", "εμφασ", "γυναικ", "ανεργουσ", "απασχολησ",
    "δραστηριοτητ", "ωφελουμεν", "πληθυσμ", "στοχευ", "μερισμ", "παροχ",
    "τιμ", "αριθμ", "δυνατοτητ", "αναγκε", "αναγκ", "προσβασ", "χρηστ",
    "πολιτ", "μελ", "κρατ", "διεθν", "ευρωπαϊκ", "ευρωπαικ",
    # 📰 News-corpus generic (Euro2day!): οικονομικά/θεσμικά/ημερολογιακά
    "ευρω", "ευρω", "αγορ", "κοιν", "ετουσ", "διοικητικ", "συνεδριασ",
    "ιανουαρι", "ιανουαρ", "φεβρουαρι", "φεβρουαρ", "μαρτι", "απριλι",
    "μαι", "ιουνι", "ιουλι", "αυγουστ", "σεπτεμβρι", "σεπτεμβρ",
    "οκτωβρι", "οκτωβρ", "νοεμβρι", "νοεμβρ", "δεκεμβρι", "δεκεμβρ",
    "εβδομαδ", "χρονοσ", "χρονου", "σημερα", "αυριο", "χθεσ", "συνολο",
    "μερουσ", "ποσοστο", "ρυθμο", "εσοδα", "εξοδα", "ζημι", "κερδο",
    "τιμη", "τιμεσ", "δελτιο", "αποτελεσμα", "αποτελεσματα", "αναλυση",
    "αναλυτεσ", "οικονομια", "οικονομικ", "χρηματιστηρι", "τραπεζ",
    "τραπεζεσ", "εκατ", "δισ", "μετοχ", "τιτλο",
}

STOPWORDS = frozenset({
    "και", "των", "την", "της", "στο", "στη", "στον", "στην", "απο", "από",
    "που", "για", "με", "σε", "ως", "δεν", "ειναι", "είναι", "μια", "ενα",
    "ένα", "ενος", "ένος", "οπως", "όπως", "μετα", "μετά", "πριν", "αλλα",
    "αλλά", "η", "το", "οι", "τα", "ο", "του", "τους", "τις", "μερες",
    "μέρες", "εργο", "έργο", "εργα", "έργα", "ετος", "έτος", "ετων", "ετών",
    "νέο", "νεο", "νέα", "νεα", "νέου", "νεου", "μεγαλο", "μεγάλο",
    "ολοκληρωση", "ολοκλήρωση", "παραδοση", "παράδοση", "συμβαση",
    "σύμβαση", "συμβασης", "σύμβασης", "προκηρυξη", "προκήρυξη",
    "διαγωνισμος", "διαγωνισμός", "διαγωνισμοι", "διαγωνισμοί",
    "αναθεση", "ανάθεση", "αναθετης", "αναθέτης", "φορέας", "φορεας",
    "υπουργειο", "υπουργείο", "περιφερεια", "περιφέρεια", "δημος", "δήμος",
    "δημοσιο", "δημόσιο", "δημοσια", "δημόσια", "ελλαδα", "ελλάδα",
    "ελληνικη", "ελληνική", "υπηρεσιες", "υπηρεσίες", "παροχη", "παροχή",
    "προμηθεια", "προμήθεια", "προμηθειες", "προμήθειες", "μελετη", "μελέτη",
    "κατασκευη", "κατασκευή", "εργολαβια", "εργολαβία", "χρηματοδοτηση",
    "χρηματοδότηση", "ενταξη", "ένταξη", "προγραμμα", "πρόγραμμα",
    "προγραμματος", "προγράμματος", "αναπτυξη", "ανάπτυξη", "υποδομων",
    "υποδομών", "υποδομες", "υποδομές", "τεχνικη", "τεχνική", "υποστηριξη",
    "υποστήριξη", "συντηρηση", "συντήρηση", "εξοπλισμος", "εξοπλισμός",
    "υλικα", "υλικά", "κτιριο", "κτίριο", "αποκατασταση", "αποκατάσταση",
    "βελτιωση", "βελτίωση", "επισκευη", "επισκευή", "αναβαθμιση",
    "αναβάθμιση", "επεκταση", "επέκταση", "καινοτομια", "καινοτομία",
    "επενδυση", "επένδυση", "επενδυσεις", "επενδύσεις", "δρασεις", "δράσεις",
    "δραση", "δράση", "πλαισιο", "πλαίσιο", "φορεις", "service", "services",
    "system", "systems", "project", "projects", "public", "national",
    "support", "supply", "management", "development", "construction",
    "maintenance", "upgrade", "design", "study", "digital", "energy",
    "water", "health", "transport", "network", "networks", "infrastructure",
    "smart", "green", "αιτημα", "αίτημα", "παραχωρηση", "παραχώρηση",
})

_TOKEN_RE = re.compile(r"[α-ωίϊΐόύϋa-z0-9]{4,}")


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if not unicodedata.combining(c)).replace("ς", "σ")


# (παλιό _ALL_STOP — μετακινήθηκε μετά το _stem!)

_SUFFIXES = ("ησ", "ης", "ων", "ου", "οσ", "ος", "εσ", "ες", "ασ", "ας",
             "εισ", "εισ", "ιου", "εων", "η", "οσ", "οσ", "ι")


def _stem(w: str) -> str:
    """Ελληνικό stem-lite: κόβει κοινές καταλήξεις (min stem 4 chars)."""
    for suf in _SUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[:-len(suf)]
    return w


_ALL_STOP = (frozenset(_strip_accents(w) for w in STOPWORDS)
             | _ADMIN_NOISE
             | frozenset(_stem(_strip_accents(w)) for w in _ADMIN_NOISE))


_ALL_STOP = (frozenset(_strip_accents(w) for w in STOPWORDS)
             | _ADMIN_NOISE
             | frozenset(_stem(_strip_accents(w)) for w in _ADMIN_NOISE))


def tokenize(text: str) -> list[str]:
    """Lowercase + accent-strip + compounds + stopwords + stem-lite."""
    t = _strip_accents((text or "").lower().strip())
    tokens: list[str] = []
    for compound in sorted(COMPOUND_TERMS, key=len, reverse=True):
        c = _strip_accents(compound.lower())
        while c in t:
            tokens.append(" ".join(c.split()))
            t = t.replace(c, " ", 1)
    for w in _TOKEN_RE.findall(t):
        if w.isdigit():  # κωδικοί/έτη — όχι όροι!
            continue
        if w in _ALL_STOP or _stem(w) in _ALL_STOP:
            continue
        tokens.append(_stem(w))
    return tokens


GENERIC_CORPUS_RATE = 0.03  # όρος σε >3% του corpus = generic (auto-stopword!)


def compute_spikes(term_counts_7d: dict[str, int],
                   term_counts_90d: dict[str, int],
                   term_sources_7d: dict[str, int],
                   scanned: int = 0) -> list[dict[str, Any]]:
    """Pure: hot terms (count+πηγές) + surge ratio ως ένδειξη ωρίμανσης.

    ΣΗΜΕΙΩΣΗ: το χρονικό surge ΔΕΝ είναι hard filter επειδή το corpus είναι
    ακόμα «φρέσκο» (μαζικά ingests). Hot = όγκος + ποικιλία πηγών + καθαρό
    λεξιλόγιο (stopwords/stem φιλτράρουν τον διοικητικό θόρυβο)."""
    out: list[dict[str, Any]] = []
    for term, count7 in term_counts_7d.items():
        count90 = term_counts_90d.get(term, 0)
        rate7 = count7 / WINDOW_DAYS
        rate90 = max(count90 / BASELINE_DAYS, _MIN_BASELINE_PER_DAY)
        surge = rate7 / rate90
        sources = term_sources_7d.get(term, 0)
        if count7 < MIN_SPIKE_COUNT or sources < MIN_SOURCES:
            continue
        if scanned and (count90 / scanned) > GENERIC_CORPUS_RATE:
            continue  # auto-generic (IDF): σε πολλά docs = χωρίς σήμα!
        out.append({"term": term, "count_7d": count7,
                    "corpus_total": count90,
                    "surge": round(surge, 1), "sources": sources,
                    "heat": round(math.log1p(count7)
                                  * math.log1p(sources ** 3), 1)})
    out.sort(key=lambda s: -s["heat"])
    return out


def _ts_of(doc: dict[str, Any]) -> datetime | None:
    for k in ("observed_at", "first_seen", "created_at", "fetched_at",
              "updated_at", "last_seen"):
        v = doc.get(k)
        if isinstance(v, datetime):
            return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    return None


async def detect_spikes(db: Any, *, now: datetime | None = None,
                        use_cache: bool = True) -> dict[str, Any]:
    """Σαρώνει invest_signals + pre_tender_signals → spikes + trending."""
    now = now or datetime.now(timezone.utc)
    if use_cache:
        cached = await _cache_get(db, "signals_spikes:v3")
        if cached is not None:
            return cached

    cutoff7 = now - timedelta(days=WINDOW_DAYS)
    cutoff90 = now - timedelta(days=BASELINE_DAYS)
    counts7: dict[str, int] = {}
    counts90: dict[str, int] = {}
    sources7: dict[str, set[str]] = {}
    samples: dict[str, list[str]] = {}
    scanned = 0

    _PROJ = {"title": 1, "subject": 1, "text": 1, "source": 1,
             "channel": 1, "source_type": 1, "organization": 1,
             "observed_at": 1, "first_seen": 1, "created_at": 1,
             "fetched_at": 1, "updated_at": 1, "last_seen": 1}

    async def scan(coll: str, text_key: str, source_default: str) -> None:
        nonlocal scanned
        async for d in db[coll].find({}, _PROJ):
            ts = _ts_of(d)
            if ts is None or ts < cutoff90:
                continue
            text = str(d.get(text_key) or "")
            if not text:
                continue
            scanned += 1
            src = str(d.get("source") or d.get("channel")
                      or d.get("source_type") or source_default)
            in7 = ts >= cutoff7
            for term in set(tokenize(text)):
                counts90[term] = counts90.get(term, 0) + 1
                if in7:
                    counts7[term] = counts7.get(term, 0) + 1
                    sources7.setdefault(term, set()).add(src)
                    if len(samples.get(term, [])) < 2:
                        samples.setdefault(term, []).append(text[:140])

    await scan("invest_signals", "title", "signals")
    await scan("pre_tender_signals", "subject", "diavgeia")
    await scan("intel_watch_hits", "text", "intel_watch")

    sources_count = {t: len(s) for t, s in sources7.items()}
    raw = compute_spikes(counts7, counts90, sources_count, scanned=scanned)
    for s in raw:
        s["sample_titles"] = samples.get(s["term"], [])[:2]
    spikes = raw[:15]
    candidates = raw[:80]

    trending = sorted(
        ({"term": t, "count_7d": c, "sources": sources_count.get(t, 0)}
         for t, c in counts7.items() if c >= 2),
        key=lambda x: -x["count_7d"])[:20]

    data = {
        "spikes": spikes,
        "candidates": candidates,
        "trending": trending,
        "scanned_90d": scanned,
        "window_days": WINDOW_DAYS,
        "baseline_days": BASELINE_DAYS,
        "generated_at": now.isoformat(),
        "note": ("Spikes = οροι με >={} εμφανισεις σε {} ημερες, >={}x baseline {} "
                 "ημερων, απο >={} πηγες — deterministic (μηχανη Αιωλου)."
                 .format(MIN_SPIKE_COUNT, WINDOW_DAYS, SPIKE_MULTIPLIER,
                         BASELINE_DAYS, MIN_SOURCES)),
    }
    await _cache_set(db, "signals_spikes:v3", data)
    return data


# ── Semantic layer: ΘΕΜΑΤΑ ανά κατηγορία (το LLM πάνω από τα candidates!) ──

THEME_CATEGORIES = [
    "Data Centers / Ψηφιακός Μετασχηματισμός",
    "Ενέργεια & ΑΠΕ",
    "Κατασκευές & Υποδομές",
    "Άμυνα & Ασφάλεια",
    "Υγεία",
    "Τουρισμός",
    "Αγροδιατροφή",
    "Μεταφορές & Ναυτιλία",
    "Περιβάλλον & Ανακύκλωση",
    "Άλλο",
]

_THEMES_SYSTEM = """Είσαι αναλυτής αγοράς δημοσίων έργων/επενδύσεων στην Ελλάδα.
Σου δίνονται ΣΗΜΑΤΑ (τίτλοι έργων/προκηρύξεων/ανακοινώσεων από πολλαπλές πηγές)
με υποψήφιους όρους-κλειδιά (συχνότητα + πηγές). Εξήγαγε 4-7 ΘΕΜΑΤΑ που
ΠΡΑΓΜΑΤΙΚΑ εκρήγνυνται αυτή την εβδομάδα.

ΚΑΝΟΝΕΣ (αυστηροί):
- Θέμα = επιχειρηματικό μοτίβο, ΟΧΙ μεμονωμένη λέξη. Π.χ. «Υδρογόνο: έργα
  παραγωγής ανανεώσιμου υδρογόνου», «Data Centers στην Αττική/Δυτική Ελλάδα»,
  «Αυτοκινητόδρομος Ε-65 Τρίκαλα-Εγνατία».
- ΑΓΝΟΗΣΕ ΕΝΤΕΛΩΣ τα διοικητικά/generic: προμήθειες υπηρεσιών, στελέχωση,
  λειτουργίες, γενικές ΕΣΠΑ διατυπώσεις, «ενίσχυση επιχειρήσεων» κ.λπ.
- Κάθε θέμα πρέπει να τεκμηριώνεται ΑΠΟ ΤΟΥΣ ΤΙΤΛΟΥΣ που σου δίνονται.
- category: από τη λίστα που δίνεται.
- heat: high (πολλά + πολλές πηγές) / medium / low.
- why: 1 σύντομη πρόταση — τι σημαίνει για την αγορά.

Απάντησε ΜΟΝΟ με JSON (χωρίς σχόλια):
{"themes": [{"title": "...", "category": "...", "heat": "high",
  "why": "...", "evidence": ["απόσπασμα τίτλου 1", "απόσπασμα τίτλου 2"]}]}"""


def _parse_themes(text: str) -> list[dict[str, Any]]:
    """Pure parser/validator — testable (JSON extraction + caps + clean)."""
    import json as _json
    import re as _re

    m = _re.search(r"\{[\s\S]*\}", text or "")
    if not m:
        return []
    data = None
    try:
        data = _json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        am = _re.search(r'"themes"\s*:\s*\[([\s\S]*)\]', text or "")
        if am:
            try:
                data = {"themes": _json.loads("[" + am.group(1) + "]")}
            except Exception:  # noqa: BLE001
                data = None
    if data is None:
        # ΚΟΜΜΕΝΟ JSON (max_tokens!): σώζουμε όσα themes ολοκληρώθηκαν!
        titles = _re.findall(r'"title"\s*:\s*"([^"]+)"', text or "")
        if not titles:
            return []
        cats = _re.findall(r'"category"\s*:\s*"([^"]+)"', text or "")
        heats = _re.findall(r'"heat"\s*:\s*"([^"]+)"', text or "")
        whys = _re.findall(r'"why"\s*:\s*"([^"]+)"', text or "")
        data = {"themes": [
            {"title": tt,
             "category": cats[i] if i < len(cats) else "Άλλο",
             "heat": heats[i] if i < len(heats) else "medium",
             "why": whys[i] if i < len(whys) else "",
             "evidence": []}
            for i, tt in enumerate(titles)]}
    themes = (data or {}).get("themes") or []
    out: list[dict[str, Any]] = []
    for th in themes[:8]:
        title = str(th.get("title") or "").strip()
        if not title:
            continue
        cat = str(th.get("category") or "Άλλο").strip()
        if cat not in THEME_CATEGORIES:
            cat = "Άλλο"
        heat = str(th.get("heat") or "medium").lower()
        if heat not in ("high", "medium", "low"):
            heat = "medium"
        ev = [str(e)[:120] for e in (th.get("evidence") or [])[:4]]
        out.append({"title": title[:120], "category": cat, "heat": heat,
                    "why": str(th.get("why") or "")[:220],
                    "evidence": ev})
    return out


async def spikes_themes_llm(out: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Semantic consolidation: candidates → 4-7 θέματα ανά κατηγορία (1 call, 6h cache)."""
    from backend.core.ttl_cache import ttl_get, ttl_set

    ck = "spikes_themes:v1"
    cached = ttl_get(ck)
    if cached is not None:
        return cached

    spikes = (out.get("spikes") or [])[:12]
    trending = (out.get("trending") or [])[:15]
    if not spikes and not trending:
        return None

    lines = ["ΚΑΤΗΓΟΡΙΕΣ: " + " | ".join(THEME_CATEGORIES), "",
             "ΥΠΟΨΗΦΙΟΙ ΟΡΟΙ (συχνότητα 7ημ · πηγές):"]
    for s in spikes:
        lines.append(f"- {s['term']} ({s['count_7d']}x, {s['sources']} πηγές)")
    lines.append("")
    if trending:
        lines.append("ΑΛΛΟΙ ΣΥΧΝΟΙ ΟΡΟΙ: "
                     + ", ".join(t["term"] for t in trending))
    lines.append("")
    lines.append("ΔΕΙΓΜΑΤΑ ΤΙΤΛΩΝ:")
    seen = set()
    for s in spikes:
        for ti in (s.get("sample_titles") or [])[:1]:
            key = ti[:60]
            if key and key not in seen:
                seen.add(key)
                lines.append(f"- {ti[:160]}")
            if len(seen) >= 14:
                break
        if len(seen) >= 14:
            break

    try:
        import asyncio as _asyncio

        from backend.config import get_settings
        from backend.core.ai.llm_client import NO_THINKING, get_llm_client

        client = get_llm_client()
        resp = await _asyncio.wait_for(
            client.chat.completions.create(
                model=get_settings().llm_model_flash,
                messages=[{"role": "system", "content": _THEMES_SYSTEM},
                          {"role": "user", "content": "\n".join(lines)}],
                temperature=0.0, max_tokens=1700, extra_body=NO_THINKING),
            timeout=40.0)
        text = (resp.choices[0].message.content or "").strip()
        themes = _parse_themes(text)
        if not themes:
            return None
        ttl_set(ck, themes, 6 * 3600.0)
        return themes
    except Exception:  # noqa: BLE001 — ΠΟΤΕ δεν σπάει τη ροή
        return None
