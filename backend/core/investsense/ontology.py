"""B2G Ontology (Φάση Α #1) — διαφορετικές διατυπώσεις → ΙΔΙΑ capability.

«SOC» = «Managed SIEM» = «υπηρεσίες επιτήρησης κυβερνοασφάλειας» = μία έννοια!
Deterministic resolution (accent-strip + word-boundary aliases) — ΠΟΤΕ LLM εδώ.
Κάθε concept: code + labels (ΕΛ/EN) + aliases (ΕΛ+EN!) + sector + related + CPV.

Ο Κάλχας, το matching και ο Πανόπτης το χρησιμοποιούν. Foundation της Φάσης Α.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

COLLECTION = "b2g_ontology"

SECTORS = [
    "IT & Telecom", "Energy", "Construction", "Defense", "Health",
    "Environment", "Transport", "Digital", "Facilities", "Other",
]

# (code, label_el, label_en, sector, aliases, related, cpv_hints)
SEED: list[tuple[str, str, str, str, list[str], list[str], list[str]]] = [
    # ── IT & Telecom ──
    ("soc", "Κέντρο Επιχειρήσεων Ασφαλείας (SOC)", "Security Operations Centre",
     "IT & Telecom",
     ["soc", "security operations center", "security operations centre",
      "κέντρο επιχειρήσεων ασφαλείας",
      "υπηρεσίες επιτήρησης κυβερνοασφάλειας", "επιτήρηση ασφαλείας"],
     ["siem", "cybersecurity"], ["72", "48"]),
    ("siem", "Διαχείριση Συμβάντων Ασφαλείας (SIEM)",
     "Security Information & Event Management", "IT & Telecom",
     ["siem", "managed siem", "διαχείριση συμβάντων",
      "διαχείριση περιστατικών ασφαλείας", "detection and response"],
     ["soc", "cybersecurity"], ["72", "48"]),
    ("data_center", "Κέντρα Δεδομένων", "Data Centres", "IT & Telecom",
     ["data center", "data centre", "data centres", "data centers",
      "datacenter",
      "κέντρο δεδομένων", "κέντρα δεδομένων", "colocation"],
     ["cloud", "servers", "grid"], ["45", "48", "72"]),
    ("cloud", "Υπηρεσίες Νέφους", "Cloud Services", "IT & Telecom",
     ["cloud", "νέφος", "υπηρεσίες νέφους", "cloud services", "iaas", "paas",
      "saas"], ["data_center", "software"], ["72"]),
    ("network", "Δικτυακός Εξοπλισμός", "Network Equipment", "IT & Telecom",
     ["δικτυακός εξοπλισμός", "δίκτυα", "networking", "sd-wan", "router",
      "switch", "δικτυακές υποδομές"], ["telephony", "cloud"], ["32", "45"]),
    ("telephony", "Τηλεπικοινωνίες", "Telecommunications", "IT & Telecom",
     ["τηλεπικοινωνίες", "τηλεφωνία", "voip", "τηλεπικοινωνιακός εξοπλισμός",
      "τηλεφωνικό κέντρο"], ["network"], ["32", "45"]),
    ("cybersecurity", "Κυβερνοασφάλεια", "Cybersecurity", "IT & Telecom",
     ["κυβερνοασφάλεια", "cybersecurity", "cyber security",
      "ασφάλεια πληροφοριών", "ασφάλεια πληροφοριακών συστημάτων", "infosec",
      "ethical hacking"], ["soc", "siem", "identity"], ["48", "72"]),
    ("identity", "Διαχείριση Ταυτοτήτων", "Identity Management",
     "IT & Telecom",
     ["identity management", "iam", "διαχείριση ταυτοτήτων",
      "ταυτοποίηση χρηστών", "single sign-on"], ["cybersecurity"], ["48"]),
    ("servers", "Διακομιστές & Αποθήκευση", "Servers & Storage",
     "IT & Telecom",
     ["διακομιστές", "εξυπηρετητής", "εξυπηρετητές", "servers", "storage",
      "αποθήκευση δεδομένων", "backup"], ["data_center", "software"],
     ["48"]),
    ("software", "Λογισμικό & Εφαρμογές", "Software & Applications",
     "IT & Telecom",
     ["λογισμικό", "software", "εφαρμογές", "applications"],
     ["cloud", "servers"], ["48"]),
    # ── Energy ──
    ("pv", "Φωτοβολταϊκά", "Photovoltaics (PV)", "Energy",
     ["φωτοβολταϊκά", "φωτοβολταϊκό", "pv", "ηλιακή ενέργεια", "solar",
      "φωτοβολταϊκό πάρκο"], ["bess", "grid"], ["09", "45"]),
    ("wind", "Αιολικά", "Wind Energy", "Energy",
     ["αιολικά", "αιολικό πάρκο", "ανεμογεννήτριες", "wind", "υπεράκτια"],
     ["bess", "grid"], ["09", "45"]),
    ("hydrogen", "Υδρογόνο", "Hydrogen", "Energy",
     ["υδρογόνο", "hydrogen", "πράσινο υδρογόνο", "ηλεκτρόλυση"],
     ["pv", "grid"], ["09", "24"]),
    ("bess", "Αποθήκευση Ενέργειας", "Battery Energy Storage", "Energy",
     ["αποθήκευση ενέργειας", "μπαταρίες", "battery", "bess",
      "energy storage", "συσσωρευτές"], ["pv", "grid"], ["09", "31"]),
    ("grid", "Δίκτυα Ηλεκτρικής Ενέργειας", "Power Grids", "Energy",
     ["ηλεκτρικό δίκτυο", "δίκτυα μεταφοράς", "δίκτυα διανομής", "grid",
      "διασύνδεση", "διασυνδέσεις", "ηλεκτρική διασύνδεση", "υποσταθμός",
      "δεδδηε", "αδμηε"], ["pv", "bess"],
     ["31", "45"]),
    ("energy_efficiency", "Ενεργειακή Απόδοση", "Energy Efficiency",
     "Energy",
     ["ενεργειακή απόδοση", "εξοικονόμηση ενέργειας", "energy efficiency",
      "ενεργειακή αναβάθμιση"], ["buildings"], ["09", "45"]),
    ("natural_gas", "Φυσικό Αέριο", "Natural Gas", "Energy",
     ["φυσικό αέριο", "natural gas", "αέριο", "lng"], ["grid"], ["09", "24"]),
    # ── Construction ──
    ("roads", "Οδικά Έργα", "Roads & Highways", "Construction",
     ["οδικά έργα", "αυτοκινητόδρομος", "οδός", "ασφαλτόστρωση", "roads",
      "highway", "βοακ", "εγνατία"], ["bridges"], ["45", "34"]),
    ("rail", "Σιδηροδρομικά Έργα", "Rail Infrastructure", "Construction",
     ["σιδηρόδρομος", "railway", "σιδηροδρομικό", "τροχιά", "μετρό", "train"],
     ["buildings"], ["45", "34"]),
    ("ports", "Λιμενικά Έργα", "Ports", "Construction",
     ["λιμάνι", "λιμενικά έργα", "port", "αποβάθρα"], ["roads"],
     ["45", "34"]),
    ("airports", "Αεροδρόμια", "Airports", "Construction",
     ["αεροδρόμιο", "airports", "αερολιμένας", "διάδρομος"], ["roads"],
     ["45", "34"]),
    ("buildings", "Κτιριακά Έργα", "Buildings", "Construction",
     ["κτίριο", "κτίρια", "ανέγερση", "κατασκευή κτιρίων", "οικοδομικά",
      "σχολείο", "school"], ["energy_efficiency"], ["45"]),
    ("water_infra", "Ύδρευση & Αποχέτευση", "Water Infrastructure",
     "Construction",
     ["ύδρευση", "αποχέτευση", "δίκτυα ύδρευσης", "water", "αφαλάτωση",
      "βιολογικός καθαρισμός"], ["waste"], ["41", "45"]),
    ("bridges", "Γέφυρες & Σήραγγες", "Bridges & Tunnels", "Construction",
     ["γέφυρα", "γέφυρες", "σήραγγα", "τούνελ", "bridge", "tunnel"],
     ["roads"], ["45", "34"]),
    # ── Defense ──
    ("defense", "Αμυντικά Συστήματα", "Defense Systems", "Defense",
     ["αμυντικά συστήματα", "defense", "εξοπλιστικά προγράμματα",
      "αμυντικός εξοπλισμός"], ["surveillance"], ["35", "50"]),
    ("surveillance", "Συστήματα Επιτήρησης", "Surveillance Systems",
     "Defense",
     ["επιτήρηση", "surveillance", "κάμερες", "cctv", "βιντεοεπιτήρηση",
      "συστήματα ασφαλείας"], ["security_guards"], ["35", "32"]),
    # ── Health ──
    ("medical_equipment", "Ιατροτεχνολογικός Εξοπλισμός",
     "Medical Equipment", "Health",
     ["ιατροτεχνολογικός", "ιατρικά μηχανήματα", "medical equipment",
      "ιατρικός εξοπλισμός", "απεικονιστικά"], ["hospital_equipment", "laboratory"],
     ["33", "38"]),
    ("hospital_equipment", "Νοσοκομειακός Εξοπλισμός",
     "Hospital Equipment", "Health",
     ["νοσοκομειακός εξοπλισμός", "νοσοκομειακά είδη", "hospital equipment"],
     ["medical_equipment"], ["33", "38"]),
    ("pharma", "Φαρμακευτικά", "Pharmaceuticals", "Health",
     ["φάρμακα", "φαρμακευτικά", "pharmaceuticals", "medicines"],
     ["diagnostics"], ["33"]),
    ("diagnostics", "Διαγνωστικά", "Diagnostics", "Health",
     ["διαγνωστικά", "αντιδραστήρια", "in vitro", "εργαστηριακές εξετάσεις"],
     ["medical_equipment", "laboratory"], ["33", "38"]),
    ("healthcare_services", "Υπηρεσίες Υγείας", "Healthcare Services",
     "Health",
     ["υπηρεσίες υγείας", "περίθαλψη", "νοσηλευτικές", "healthcare"],
     ["medical_equipment"], ["85"]),
    # ── Environment ──
    ("waste", "Διαχείριση Αποβλήτων", "Waste Management", "Environment",
     ["διαχείριση αποβλήτων", "απορρίμματα", "waste", "οεδα",
      "στερεά απόβλητα"], ["recycling"], ["90", "45"]),
    ("recycling", "Ανακύκλωση", "Recycling", "Environment",
     ["ανακύκλωση", "recycling", "κυκλική οικονομία"], ["waste"], ["90"]),
    ("remediation", "Περιβαλλοντική Αποκατάσταση",
     "Environmental Remediation", "Environment",
     ["αποκατάσταση", "περιβαλλοντική αποκατάσταση", "remediation",
      "ρύπανση"], ["waste"], ["90", "45"]),
    # ── Transport ──
    ("fleet", "Στόλοι & Οχήματα", "Fleets & Vehicles", "Transport",
     ["στόλος", "οχήματα", "fleet", "συντήρηση οχημάτων",
      "leasing οχημάτων"], ["public_transport"], ["34", "50"]),
    ("public_transport", "Αστικές Συγκοινωνίες", "Public Transport",
     "Transport",
     ["αστικές συγκοινωνίες", "λεωφορεία", "μέσα μαζικής μεταφοράς"],
     ["fleet", "rail"], ["34", "60"]),
    # ── Digital ──
    ("digital_transformation", "Ψηφιακός Μετασχηματισμός",
     "Digital Transformation", "Digital",
     ["ψηφιακός μετασχηματισμός", "digital transformation",
      "ψηφιακές υπηρεσίες", "e-gov", "ηλεκτρονική διακυβέρνηση"],
     ["software", "cloud"], ["48", "72"]),
    ("training", "Εκπαίδευση & Κατάρτιση", "Training & Education",
     "Digital",
     ["εκπαίδευση", "κατάρτιση", "training", "σεμινάρια", "επιμόρφωση"],
     ["research"], ["80"]),
    ("research", "Έρευνα & Καινοτομία", "Research & Innovation", "Digital",
     ["έρευνα", "καινοτομία", "research", "ερευνητικά"], ["laboratory"],
     ["73"]),
    # ── Facilities ──
    ("security_guards", "Υπηρεσίες Φύλαξης", "Security Services",
     "Facilities",
     ["φύλαξη", "security services", "ιδιωτική ασφάλεια", "σεκιούριτι"],
     ["surveillance"], ["79", "75"]),
    ("cleaning", "Καθαριότητα", "Cleaning Services", "Facilities",
     ["καθαριότητα", "cleaning", "καθαρισμός"], ["waste"], ["90", "79"]),
    ("catering", "Σίτιση", "Catering", "Facilities",
     ["σίτιση", "τροφοδοσία", "catering", "εστίαση"], [], ["55"]),
    ("maintenance", "Συντήρηση Εγκαταστάσεων",
     "Facility Maintenance", "Facilities",
     ["συντήρηση", "maintenance", "επισκευές", "τεχνική υποστήριξη"],
     ["buildings"], ["50", "45"]),
    # ── Other ──
    ("laboratory", "Εργαστηριακός Εξοπλισμός",
     "Laboratory Equipment", "Other",
     ["εργαστηριακός εξοπλισμός", "εργαστήρια", "laboratory",
      "επιστημονικά όργανα"], ["medical_equipment"], ["38"]),
    ("agrifood", "Αγροδιατροφή", "Agri-food", "Other",
     ["αγροδιατροφή", "αγροτικά", "γεωργία", "agri-food"], [], ["03", "15"]),
]


def _norm(s: str) -> str:
    """Accent-strip + lowercase + collapse whitespace (ΕΛ+EN safe!)."""
    s = unicodedata.normalize("NFD", str(s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.replace("ς", "σ")).strip()


def _alias_pattern(alias_norm: str) -> re.Pattern:
    """Word-boundary match για ελληνικά+αγγλικά (lookarounds, όχι \b!)."""
    core = re.escape(alias_norm)
    # Ελληνικές κλίσεις: alias + έως 3 ελληνικά γράμματα (π.χ. "κυβερνοασφάλεια" → "...ασφάλειας"!). Τα λατινικά (\w) τα μπλοκάρει το lookahead («soc» ΔΕΝ πιάνει «social»).
    return re.compile(r"(?<![\w])" + core + r"[α-ω]{0,3}(?![\w])",
                      re.UNICODE)


_ALIAS_INDEX_CACHE: dict[str, list[tuple[str, str, str]]] = {}


# ΠΡΟΣΟΧΗ: «σ» (κανονικό!) — το _norm μετατρέπει το τελικό «ς» σε «σ»!
_GR_SUFFIXES = ("οσ", "ησ", "ασ", "εσ", "ων", "ου", "ουσ", "οισ",
                "εισ", "η", "ο", "ι", "α")


def _stemmed_variants(a: str) -> set[str]:
    """Pure: το alias + ελληνικές stem-παραλλαγές (ιατροτεχνολογικ-ος/-ου!)."""
    variants = {a}
    for suf in _GR_SUFFIXES:
        if a.endswith(suf):
            stem = a[:-len(suf)]
            if len(stem) >= 5:  # min stem (όχι «νερα»→«νερ»!)
                variants.add(stem)
                break
    return variants


def build_alias_index(concepts: list[dict[str, Any]]) -> list[tuple[re.Pattern, str, str]]:
    """Pure: [(pattern, concept_code, alias)] — sorted longest-first!"""
    out: list[tuple[re.Pattern, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for c in concepts:
        code = str(c.get("code") or "")
        for alias in (c.get("aliases") or []):
            a = _norm(alias)
            if len(a) < 3:
                continue
            for v in _stemmed_variants(a):
                if (v, code) in seen or len(v) < 3:
                    continue
                seen.add((v, code))
                out.append((_alias_pattern(v), code, v))
    out.sort(key=lambda x: -len(x[2]))
    return out


def resolve_against(index: list[tuple[re.Pattern, str, str]],
                    text: str, *, limit: int = 6) -> list[dict[str, str]]:
    """Pure: τρέξε τα patterns στο normalized text → concepts (dedup!)."""
    norm = _norm(text)
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for rx, code, alias in index:
        if code in seen:
            continue
        if rx.search(norm):
            seen.add(code)
            found.append({"code": code, "matched_alias": alias})
            if len(found) >= limit:
                break
    return found


async def ensure_seed(db: Any) -> int:
    """Idempotent SYNC — τα SEED concepts = source of truth (upsert!).

    ΠΟΤΕ stale: αν αλλάξει το seed (νέα aliases!), η βάση συγχρονίζεται
    στο επόμενο load — ΚΑΙ η μνήμη-cache invalidates αυτόματα.
    """
    from pymongo import UpdateOne

    docs = [{
        "code": code, "label_el": le, "label_en": len_, "sector": sector,
        "aliases": aliases, "related": related, "cpv_hints": cpv,
    } for code, le, len_, sector, aliases, related, cpv in SEED]
    ops = [UpdateOne({"code": d["code"]}, {"$set": d}, upsert=True)
           for d in docs]
    res = await db[COLLECTION].bulk_write(ops, ordered=False)
    if res.upserted_count or res.modified_count:
        _CONCEPTS_CACHE["data"] = None  # invalidate!
    return len(docs)


_CONCEPTS_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_CONCEPTS_TTL = 600.0  # 10' — το seed είναι static!


async def load_concepts(db: Any) -> list[dict[str, Any]]:
    import time as _time

    if _CONCEPTS_CACHE["data"] is not None \
            and (_time.monotonic() - _CONCEPTS_CACHE["at"]) < _CONCEPTS_TTL:
        return _CONCEPTS_CACHE["data"]
    await ensure_seed(db)
    concepts = [d async for d in db[COLLECTION].find({}, {"_id": 0})]
    _CONCEPTS_CACHE["at"] = _time.monotonic()
    _CONCEPTS_CACHE["data"] = concepts
    return concepts


async def resolve_text(db: Any, text: str, *, limit: int = 6)         -> list[dict[str, Any]]:
    """Κείμενο → έννοιες (πλήρη στοιχεία!). ΠΟΤΕ exception."""
    if not text or len(str(text).strip()) < 3:
        return []
    concepts = await load_concepts(db)
    by_code = {c["code"]: c for c in concepts}
    index = build_alias_index(concepts)
    hits = resolve_against(index, str(text)[:8000], limit=limit)
    out = []
    for h in hits:
        c = by_code.get(h["code"], {})
        out.append({"code": h["code"], "label_el": c.get("label_el"),
                    "label_en": c.get("label_en"), "sector": c.get("sector"),
                    "related": c.get("related") or [],
                    "matched_alias": h["matched_alias"]})
    return out


async def search_concepts(db: Any, q: str = "", *, sector: str = "",
                          limit: int = 50) -> list[dict[str, Any]]:
    concepts = await load_concepts(db)
    qn = _norm(q)
    out = []
    for c in concepts:
        if sector and c.get("sector") != sector:
            continue
        if qn:
            hay = _norm(" ".join([
                str(c.get("label_el") or ""), str(c.get("label_en") or ""),
                " ".join(c.get("aliases") or [])]))
            if qn not in hay:
                continue
        out.append(c)
        if len(out) >= limit:
            break
    return out



# ── INTEGRATION: enrichment των agent reports (compliance!) ──

def enrich_rows(rows: list[dict[str, Any]],
                index: list[tuple[re.Pattern, str, str]],
                by_code: dict[str, dict[str, Any]], *,
                text_key: str = "requirement",
                limit: int = 2) -> list[dict[str, Any]]:
    """Pure: rows + concepts ανά row («τι ζητάει ΠΡΑΓΜΑΤΙΚΑ κάθε απαίτηση»)."""
    out: list[dict[str, Any]] = []
    for r in rows:
        if not isinstance(r, dict):
            out.append(r)
            continue
        text = str(r.get(text_key) or "")
        concepts: list[dict[str, str]] = []
        if text:
            for h in resolve_against(index, text, limit=limit):
                c = by_code.get(h["code"], {})
                concepts.append({"code": h["code"],
                                 "label_el": str(c.get("label_el") or ""),
                                 "label_en": str(c.get("label_en") or "")})
        out.append({**r, "concepts": concepts})
    return out


async def enrich_rows_with_concepts(db: Any, rows: list[dict[str, Any]], *,
                                    text_key: str = "requirement",
                                    limit: int = 2) -> list[dict[str, Any]]:
    """Async wrapper — ΠΟΤΕ exception (fail-safe για agents!)."""
    if not rows:
        return rows
    try:
        concepts = await load_concepts(db)
        index = build_alias_index(concepts)
        by_code = {c["code"]: c for c in concepts}
        return enrich_rows(rows, index, by_code, text_key=text_key,
                           limit=limit)
    except Exception:  # noqa: BLE001
        return rows


async def tender_concepts(db: Any, *texts: Any, limit: int = 6) \
        -> list[dict[str, Any]]:
    """Concepts ενός ολόκληρου tender (title + requirements!) — fail-safe."""
    joined = " ".join(str(tx) for tx in texts if tx)[:12000]
    if len(joined) < 5:
        return []
    try:
        return await resolve_text(db, joined, limit=limit)
    except Exception:  # noqa: BLE001
        return []


async def compliance_report_with_concepts(tender_id: str, *, user_id: Any,
                                          force: bool = False) \
        -> dict[str, Any]:
    """Compliance matrix + B2G concepts («Smart Tags» του RFP!).

    Χρησιμοποιείται από το API ΚΑΙ τον Κάλχα — ΜΙΑ υλοποίηση, ΠΑΝΤΟΥ.
    ΠΟΤΕ δεν σπάει: το enrich είναι best-effort πάνω στο report.
    """
    from backend.core.agents.service import \
        get_or_create_compliance_matrix
    from backend.db.mongo import get_db

    result = await get_or_create_compliance_matrix(
        tender_id, user_id=user_id, force=force)
    try:
        from bson import ObjectId

        db = get_db()
        payload = result.get("payload") or {}
        rows = payload.get("rows") or []
        if rows:
            payload["rows"] = await enrich_rows_with_concepts(db, rows)
        title = ""
        if ObjectId.is_valid(tender_id):
            tdoc = await db.tenders.find_one(
                {"_id": ObjectId(tender_id)}, {"title": 1})
            title = str((tdoc or {}).get("title") or "")
        req_texts = [str((r or {}).get("requirement") or "") for r in rows]
        payload["tender_concepts"] = await tender_concepts(
            db, title, *req_texts, limit=6)
        if title:
            payload["tender_title"] = title[:200]
        result["payload"] = payload
    except Exception:  # noqa: BLE001 — best effort, ΠΟΤΕ δεν σπάει το report
        pass
    return result



def concepts_for_cpv(concepts: list[dict[str, Any]], cpv: Any, *,
                     limit: int = 2) -> list[dict[str, Any]]:
    """Pure: CPV → concepts. ΔΕΧΕΤΑΙ list Ή string («['32354100-0']» αληθινό
    format ΔΙΑΥΓΕΙΑΣ!) — το normalize κρατά τα ΠΡΩΤΑ ψηφία της κάθε τιμής."""
    v = cpv
    if isinstance(v, (list, tuple)):
        v = " ".join(str(x) for x in v if x)
    c = "".join(ch for ch in str(v or "") if ch.isdigit())[:8]
    if len(c) < 2:
        return []
    out: list[dict[str, Any]] = []
    for concept in concepts:
        for h in (concept.get("cpv_hints") or []):
            hs = "".join(ch for ch in str(h) if ch.isdigit())
            if hs and (c.startswith(hs) or hs.startswith(c[:2])):
                out.append({"code": concept.get("code"),
                            "label_el": concept.get("label_el"),
                            "label_en": concept.get("label_en"),
                            "sector": concept.get("sector")})
                break
        if len(out) >= limit:
            break
    return out


async def enrich_future_items(db: Any, items: list[dict[str, Any]]) \
        -> list[dict[str, Any]]:
    """🧠 «Τι έρχεται» + concepts: text (title/authority) + CPV prefix! Fail-safe."""
    if not items:
        return items
    try:
        concepts = await load_concepts(db)
        index = build_alias_index(concepts)
        by_code = {c["code"]: c for c in concepts}
        out: list[dict[str, Any]] = []
        for it in items:
            if not isinstance(it, dict):
                out.append(it)
                continue
            found: list[dict[str, Any]] = []
            text = f"{it.get('title') or ''} {it.get('authority') or ''}"
            if len(text.strip()) >= 3:
                for h in resolve_against(index, text, limit=2):
                    c = by_code.get(h["code"], {})
                    found.append({"code": h["code"],
                                  "label_el": c.get("label_el")})
            for c in concepts_for_cpv(concepts, str(it.get("cpv6") or ""),
                                      limit=1):
                if c["code"] not in {f["code"] for f in found}:
                    found.append(c)
            out.append({**it, "concepts": found[:3]})
        return out
    except Exception:  # noqa: BLE001
        return items
