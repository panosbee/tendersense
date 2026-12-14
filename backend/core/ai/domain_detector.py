"""Catalog domain detection — ΝΤΕΤΕΡΜΙΝΙΣΤΙΚΟΣ ταξινομητής CPV.

Ο ταξινομητής είναι καθαρά ντετερμινιστικός (detector_model="cpv_deterministic"):
κάθε προϊόν ψηφίζει το domain του μέσω των CPV του (3ψήφια ακριβής
αντιστοίχιση, αλλιώς 2ψήφια, αλλιώς general_supplies) πάνω στη σταθερή
DOMAIN_TAXONOMY. ΔΕΝ υπάρχει πλέον εξωτερικό μοντέλο (Jina/E5).

Το αποτέλεσμα αποθηκεύεται στο CatalogProfile (cpv_roots, domain_labels,
primary_label) και — προαιρετικά — ένα LLM domain_policy από τον DeepSeek
που χρησιμοποιείται ως runtime firewall από το matching.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Iterable

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.ai.domain_policy import ensure_catalog_domain_policy
from backend.db.mongo import get_db
from backend.db.repositories import catalog_profile_repo
from backend.models.catalog import CatalogProduct
from backend.models.catalog_profile import CatalogProfile


# ── Domain taxonomy ─────────────────────────────────────────────────────────
# Internal slug -> (Greek display label, primary CPV roots used as hints).
# The CPV roots are *not* used to constrain the classifier; they are used as
# secondary evidence and as a deterministic fallback when the classifier
# returns a flat distribution.
DOMAIN_TAXONOMY: dict[str, tuple[str, tuple[str, ...]]] = {
    "medical_equipment": ("Ιατρικός εξοπλισμός & αναλώσιμα", ("33",)),
    "pharmaceuticals": ("Φάρμακα & φαρμακευτικά προϊόντα", ("33",)),
    "laboratory": ("Εργαστηριακά & αντιδραστήρια", ("33", "38")),
    "it_hardware": ("Υπολογιστικός εξοπλισμός & δίκτυα", ("30", "32")),
    "it_software": ("Λογισμικό & υπηρεσίες πληροφορικής", ("48", "72")),
    "office_supplies": ("Γραφική ύλη & αναλώσιμα γραφείου", ("22", "30")),
    "furniture": ("Έπιπλα & εξοπλισμός γραφείου", ("39",)),
    "construction": ("Κατασκευαστικές εργασίες", ("45",)),
    "construction_materials": ("Δομικά υλικά", ("44",)),
    "engineering_services": ("Μελέτες & υπηρεσίες μηχανικού", ("71",)),
    "transport_vehicles": ("Οχήματα & μεταφορικά μέσα", ("34",)),
    "food_beverages": ("Τρόφιμα, ποτά & catering", ("15",)),
    "cleaning_services": ("Υπηρεσίες & υλικά καθαρισμού", ("90", "39")),
    "security_services": ("Υπηρεσίες φύλαξης & ασφαλείας", ("79",)),
    "energy_fuel": ("Ενέργεια & καύσιμα", ("09",)),
    "clothing_uniforms": ("Ένδυση, υπόδηση & στολές", ("18",)),
    "maintenance_repair": ("Συντήρηση & επισκευές", ("50",)),
    "consulting": ("Συμβουλευτικές υπηρεσίες", ("79",)),
    "general_supplies": ("Γενικές προμήθειες", ()),
}

DOMAIN_LABELS: list[str] = list(DOMAIN_TAXONOMY.keys())

# Κλάδοι Τεχνολογίας Πληροφορικής (hardware + software + networks) —
# ΜΙΑ πηγή αλήθειας για «είναι ICT χρήστης;» (χρησιμοποιείται από radar,
# suggester guardrails, twins ranking).
ICT_DOMAIN_LABELS: frozenset[str] = frozenset({"it_hardware", "it_software"})


def is_ict_domain(profile: CatalogProfile | None) -> bool:
    """True αν το primary label του προφίλ είναι κλάδος Πληροφορικής."""
    if profile is None:
        return False
    if profile.primary_label in ICT_DOMAIN_LABELS:
        return True
    return any(lbl in ICT_DOMAIN_LABELS for lbl in (profile.domain_labels or []))

# Human-readable label texts (legacy reference, kept for docs/tools).
_LABEL_PROMPT_TEMPLATES: dict[str, str] = {
    "medical_equipment": "ιατρικός εξοπλισμός, νοσοκομειακά αναλώσιμα, ιατρικές συσκευές",
    "pharmaceuticals": "φάρμακα, φαρμακευτικά σκευάσματα, εμβόλια, διαλύματα",
    "laboratory": "εργαστηριακά αντιδραστήρια, διαγνωστικά kits, εργαστηριακά όργανα",
    "it_hardware": "υπολογιστές, servers, εκτυπωτές, δικτυακός εξοπλισμός",
    "it_software": "λογισμικό, άδειες, υπηρεσίες πληροφορικής, cloud",
    "office_supplies": "γραφική ύλη, χαρτί, μελάνια, αναλώσιμα γραφείου",
    "furniture": "έπιπλα γραφείου, καθίσματα, βιβλιοθήκες, νοσοκομειακά κρεβάτια",
    "construction": "οικοδομικές εργασίες, ανακαινίσεις, δομικά έργα",
    "construction_materials": "δομικά υλικά, τσιμέντο, σίδηρος, μονωτικά",
    "engineering_services": "μελέτες, αρχιτεκτονικές υπηρεσίες, υπηρεσίες μηχανικού",
    "transport_vehicles": "οχήματα, αυτοκίνητα, ασθενοφόρα, ανταλλακτικά",
    "food_beverages": "τρόφιμα, ποτά, σίτιση, catering",
    "cleaning_services": "καθαριστικά, απορρυπαντικά, υπηρεσίες καθαρισμού",
    "security_services": "υπηρεσίες φύλαξης, security, συστήματα συναγερμού",
    "energy_fuel": "καύσιμα, πετρέλαιο, φυσικό αέριο, ηλεκτρική ενέργεια",
    "clothing_uniforms": "ένδυση, υπόδηση, στολές προσωπικού, ιατρικές στολές",
    "maintenance_repair": "συντήρηση εξοπλισμού, επισκευές μηχανημάτων",
    "consulting": "συμβουλευτικές υπηρεσίες, εκπαίδευση, οργάνωση",
    "general_supplies": "γενικές προμήθειες, διάφορα είδη",
}

# Ντετερμινιστικό CPV mapping: 3ψήφια (όπου χρειάζεται διάκριση) ή 2ψήφια.
# Αντικατέστησε το Jina zero-shot classify — δωρεάν, σταθερό, εξηγήσιμο.
CPV_DOMAIN_MAP: list[tuple[str, str]] = [
    ("331", "medical_equipment"), ("339", "medical_equipment"),
    ("336", "pharmaceuticals"),
    ("384", "laboratory"), ("383", "laboratory"), ("380", "laboratory"),
    ("302", "it_hardware"), ("324", "it_hardware"),
    ("480", "it_software"), ("722", "it_software"),
    ("228", "office_supplies"), ("301", "office_supplies"),
    ("391", "furniture"),
    ("450", "construction"), ("452", "construction"), ("454", "construction"),
    ("441", "construction_materials"), ("442", "construction_materials"), ("448", "construction_materials"),
    ("710", "engineering_services"), ("712", "engineering_services"), ("713", "engineering_services"),
    ("341", "transport_vehicles"), ("342", "transport_vehicles"),
    ("158", "food_beverages"), ("150", "food_beverages"),
    ("398", "cleaning_services"), ("909", "cleaning_services"),
    ("797", "security_services"),
    ("091", "energy_fuel"), ("092", "energy_fuel"),
    ("181", "clothing_uniforms"), ("188", "clothing_uniforms"),
    ("500", "maintenance_repair"), ("508", "maintenance_repair"),
    ("794", "consulting"),
]


@dataclass(slots=True)
class DomainDetectionResult:
    profile: CatalogProfile
    classifier_input_count: int
    classifier_label_count: int


# ── CPV helpers ─────────────────────────────────────────────────────────────
def _cpv_root(code: str) -> str | None:
    """Return the 2-digit division of a CPV code (``33141100-1`` -> ``33``)."""
    if not code:
        return None
    digits = "".join(ch for ch in code if ch.isdigit())
    if len(digits) < 2:
        return None
    return digits[:2]


def _aggregate_cpv_roots(products: Iterable[CatalogProduct]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for product in products:
        seen: set[str] = set()
        for code in product.ai_generated_cpv or []:
            root = _cpv_root(code)
            if root and root not in seen:
                counts[root] = counts.get(root, 0) + 1
                seen.add(root)
    return counts


def _aggregate_keywords(products: Iterable[CatalogProduct], cap: int = 200) -> list[str]:
    seen: dict[str, str] = {}
    for product in products:
        for kw in (
            *product.effective_synonyms,
            *product.ai_generated_keywords,
        ):
            key = (kw or "").strip().lower()
            if not key or key in seen:
                continue
            seen[key] = (kw or "").strip()
            if len(seen) >= cap:
                return list(seen.values())
    return list(seen.values())


def _product_classify_text(product: CatalogProduct) -> str:
    """Compact text representation used as classifier input per product."""
    parts: list[str] = [product.name]
    if product.category:
        parts.append(product.category)
    if product.manufacturer:
        parts.append(product.manufacturer)
    if product.description:
        parts.append(product.description[:280])
    if product.technical_specs:
        parts.append(product.technical_specs[:280])
    if product.effective_synonyms:
        parts.append(" · ".join(product.effective_synonyms[:8]))
    if product.ai_generated_cpv:
        parts.append("CPV: " + " ".join(product.ai_generated_cpv[:4]))
    return " | ".join(p for p in parts if p)


# ── Public API ──────────────────────────────────────────────────────────────
async def detect_catalog_domain(
    user_id: ObjectId,
    *,
    products: list[CatalogProduct] | None = None,
    generate_policy: bool = True,
) -> DomainDetectionResult:
    """Compute and persist the `CatalogProfile` for the given user.

    Ντετερμινιστικός ταξινομητής πάνω στα CPV των προϊόντων — αθροίζει μια
    σταθμισμένη κατανομή πάνω στη DOMAIN_TAXONOMY (χωρίς εξωτερικά μοντέλα).

    `generate_policy=False` σκίπαρει το LLM domain policy — για κλήσεις που
    πρέπει να επιστρέψουν άμεσα (recompute endpoint, 30λεπτος κύκλος).
    """
    settings = get_settings()
    db = get_db()

    if products is None:
        cursor = db.catalogs.find({"user_id": user_id, "active": True, "deleted_at": None})
        loaded: list[CatalogProduct] = []
        async for doc in cursor:
            try:
                loaded.append(CatalogProduct(**doc))
            except Exception as exc:  # noqa: BLE001
                logger.warning("domain_detector: skip malformed product {}: {}", doc.get("_id"), exc)
        products = loaded

    if not products:
        # Empty catalog -> persist an empty profile so downstream code has a
        # consistent shape to read.
        profile = CatalogProfile(user_id=user_id, product_count=0)
        await catalog_profile_repo.upsert_profile(profile)
        return DomainDetectionResult(profile=profile, classifier_input_count=0, classifier_label_count=0)

    cpv_counts = _aggregate_cpv_roots(products)
    cpv_roots_sorted = sorted(cpv_counts.keys(), key=lambda r: cpv_counts[r], reverse=True)
    keywords = _aggregate_keywords(products)

    domain_scores: dict[str, float] = {label: 0.0 for label in DOMAIN_LABELS}
    detector_model = "cpv_deterministic"

    cpv_scores = _scores_from_cpv_products(products)
    domain_scores = cpv_scores

    # Blend: το CPV mapping είναι ο μοναδικός ταξινομητής — δεν υπάρχει
    # πλέον εξωτερικό μοντέλο (Jina/E5). Ο 2ψήφιος root-based σκορ μένει
    # ως δευτερεύον για labels που δεν καλύπτονται από το λεπτομερές map.
    root_scores = _scores_from_cpv_roots(cpv_counts)
    blended: dict[str, float] = {}
    for label in DOMAIN_LABELS:
        blended[label] = 0.85 * domain_scores.get(label, 0.0) + 0.15 * root_scores.get(label, 0.0)

    sorted_labels = sorted(blended.items(), key=lambda kv: kv[1], reverse=True)
    top_k = max(1, int(settings.domain_detector_top_k))
    min_score = float(settings.domain_detector_min_score)
    top_labels: list[str] = []
    for label, score in sorted_labels[:top_k]:
        if score >= min_score or not top_labels:
            top_labels.append(label)

    primary = top_labels[0] if top_labels else None

    # Χειροκίνητες ομάδες ΚΗΜΔΗΣ του χρήστη κερδίζουν του detection.
    old_profile = await catalog_profile_repo.get_profile(user_id)
    manual_roots = list((old_profile.manual_cpv_roots if old_profile else None) or [])
    if manual_roots:
        cpv_roots_sorted = manual_roots

    profile = CatalogProfile(
        user_id=user_id,
        domain_labels=top_labels,
        domain_scores={label: round(score, 4) for label, score in blended.items() if score > 0},
        primary_label=primary,
        label_display=DOMAIN_TAXONOMY[primary][0] if primary else None,
        cpv_roots=cpv_roots_sorted,
        cpv_root_counts=cpv_counts,
        manual_cpv_roots=manual_roots,
        keywords=keywords,
        product_count=len(products),
        detector_model=detector_model,
    )
    saved = await catalog_profile_repo.upsert_profile(profile)
    if generate_policy:
        saved = await ensure_catalog_domain_policy(user_id=user_id, profile=saved, products=products)
    logger.info(
        "domain_detector: user={} products={} primary={} top={} cpv_roots={} policy={}",
        user_id, len(products), primary, top_labels, cpv_roots_sorted,
        "yes" if saved.domain_policy else "no",
    )
    return DomainDetectionResult(
        profile=saved,
        classifier_input_count=len(products),
        classifier_label_count=len(DOMAIN_LABELS),
    )


def _scores_from_cpv_products(products: Iterable[CatalogProduct]) -> dict[str, float]:
    """Ντετερμινιστικός ταξινομητής: κάθε προϊόν ψηφίζει το domain του
    μέσω του CPV του (3ψήφια ακριβής αντιστοίχιση, αλλιώς 2ψήφια,
    αλλιώς general_supplies). Εξηγήσιμο, δωρεάν, σταθερό — αντικατέστησε
    το Jina zero-shot classify."""
    scores: dict[str, float] = {label: 0.0 for label in DOMAIN_LABELS}
    votes = 0
    for product in products:
        digits_list: list[str] = []
        for code in product.ai_generated_cpv or []:
            digits = "".join(ch for ch in code if ch.isdigit())
            if len(digits) >= 2:
                digits_list.append(digits)
        if not digits_list:
            scores["general_supplies"] += 1.0
            votes += 1
            continue
        # Πρώτα ακριβές 3ψήφιο, μετά 2ψήφιο, αλλιώς general
        matched = False
        for digits in digits_list:
            for prefix, label in CPV_DOMAIN_MAP:
                if digits.startswith(prefix):
                    scores[label] += 1.0
                    matched = True
                    break
            if matched:
                break
        if not matched:
            root = digits_list[0][:2]
            label = next(
                (slug for slug, (_d, roots) in DOMAIN_TAXONOMY.items()
                 if root in roots),
                "general_supplies",
            )
            scores[label] += 1.0
        votes += 1
    total = sum(scores.values()) or 1.0
    return {label: score / total for label, score in scores.items()}


def _scores_from_cpv_roots(counts: dict[str, int]) -> dict[str, float]:
    """Derive a normalized domain score distribution from CPV root counts."""
    if not counts:
        return {label: 0.0 for label in DOMAIN_LABELS}
    label_scores: dict[str, float] = {label: 0.0 for label in DOMAIN_LABELS}
    for label, (_display, roots) in DOMAIN_TAXONOMY.items():
        for root in roots:
            label_scores[label] += float(counts.get(root, 0))
    total = sum(label_scores.values()) or 1.0
    return {label: score / total for label, score in label_scores.items()}
