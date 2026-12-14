"""ΑΔΑΜ / ΑΔΑ deduplication για διαγωνισμούς.

Ο ίδιος διαγωνισμός μπορεί να εμφανίζεται:
- Στο iSupplies (source_id="isupplies:<sub>:<id>")
- Στη Διαύγεια (source_id=ΑΔΑ)
- Σε μελλοντικά portals (ΚΗΜΔΗΣ με ΑΔΑΜ)

Κοινός παρανομαστής:
- **ΑΔΑΜ** (Αριθμός Διαδικτυακής Ανάρτησης Μητρώου, ΚΗΜΔΗΣ): πχ
  ``25PROC012345678 2025-01-15``. Format: 11-25 χαρακτήρες,
  πρόθεμα ``\\d{2}PROC|\\d{2}REQ`` ή ομοίως.
- **ΑΔΑ** (Αριθμός Διαδικτυακής Ανάρτησης, Διαύγεια): πχ ``Λ2ΩΧ4690Β3-ΜΕ8``.
  Format: 8 αλφαριθμητικά + ``-`` + 3 αλφαριθμητικά.

Στρατηγική dedup:
1. Σε κάθε νέο tender, εξάγονται όλα τα ΑΔΑΜ/ΑΔΑ από title + description +
   extra_metadata.
2. Αποθηκεύονται στο πεδίο ``dedup_keys`` (list[str], normalized).
3. Sweep job βρίσκει tenders με κοινά dedup_keys και τα συγχωνεύει
   ορίζοντας ένα ως ``primary`` και τα άλλα ως ``aliases`` με
   ``duplicate_of=<primary_id>``.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.db.mongo import get_db


# ── Regex patterns ────────────────────────────────────────────────────────
# ΑΔΑ (Διαύγεια): 10 αλφαριθμητικά (Greek/Latin κεφαλαία + ψηφία) + dash + 3.
# Παράδειγμα: Λ2ΩΧ4690Β3-ΜΕ8.  Η συνηθισμένη μορφή ξεκινά συχνά με ένα
# greek/latin γράμμα και ακολουθούν 9 αλφαριθμητικά πριν το dash.  Για να
# δουλέψει με ελληνικά οριακά, αντικαθιστούμε το ``\b`` με non-word
# lookarounds.
_GREEK_LATIN_DIGIT = r"[0-9A-Za-zΑ-Ωα-ωΆΈΉΊΌΎΏΪΫά-ώϊϋΐΰ]"
_ADA_TOKEN = r"[0-9A-ZΑ-Ω]"
_ADA_RE = re.compile(
    rf"(?:^|(?<=[^{_GREEK_LATIN_DIGIT[1:-1]}]))"
    rf"({_ADA_TOKEN}{{10}})-({_ADA_TOKEN}{{3}})"
    rf"(?=[^{_GREEK_LATIN_DIGIT[1:-1]}]|$)",
    re.UNICODE,
)
# ΑΔΑΜ (ΚΗΜΔΗΣ): 2 ψηφία έτους + PROC|REQ + 12 ψηφία
_ADAM_RE = re.compile(
    r"\b(\d{2}(?:PROC|REQ|AWRD|CON)\d{6,15})\b",
    re.IGNORECASE,
)


def extract_ada_codes(text: str | None) -> list[str]:
    if not text:
        return []
    out: list[str] = []
    for m in _ADA_RE.finditer(text):
        code = f"{m.group(1)}-{m.group(2)}".upper()
        if code not in out:
            out.append(code)
    return out


def extract_adam_codes(text: str | None) -> list[str]:
    if not text:
        return []
    out: list[str] = []
    for m in _ADAM_RE.finditer(text):
        code = m.group(1).upper()
        if code not in out:
            out.append(code)
    return out


def extract_dedup_keys_from_text(*texts: str | None) -> list[str]:
    """Concatenated extract from arbitrary text fields."""
    keys: list[str] = []
    for t in texts:
        for c in extract_adam_codes(t):
            k = f"ADAM:{c}"
            if k not in keys:
                keys.append(k)
        for c in extract_ada_codes(t):
            k = f"ADA:{c}"
            if k not in keys:
                keys.append(k)
    return keys


def _iter_text_values(value: Any) -> list[str]:
    """Flatten source metadata into searchable text snippets."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (int, float, bool)):
        return [str(value)]
    if isinstance(value, dict):
        out: list[str] = []
        for nested in value.values():
            out.extend(_iter_text_values(nested))
        return out
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for nested in value:
            out.extend(_iter_text_values(nested))
        return out
    return []


def extract_dedup_keys_from_source_fields(
    *,
    source: str | None,
    source_id: str | None,
    title: str | None = None,
    description: str | None = None,
    extra_metadata: dict[str, Any] | None = None,
) -> list[str]:
    """Extract canonical tender identity keys from structured source fields."""
    pieces: list[str | None] = [title, description]
    pieces.extend(_iter_text_values(extra_metadata or {}))

    if source_id:
        source_id_clean = source_id.strip().upper()
        if source == "diavgeia":
            pieces.insert(0, source_id_clean)
        elif source == "kimdis":
            pieces.insert(0, source_id_clean)
        else:
            pieces.append(source_id_clean)

    return extract_dedup_keys_from_text(*pieces)


def extract_dedup_keys_from_tender_doc(doc: dict[str, Any]) -> list[str]:
    """Σαρώνει title + description + extra_metadata για ΑΔΑ/ΑΔΑΜ + identity έργου."""
    keys = extract_dedup_keys_from_source_fields(
        source=doc.get("source"),
        source_id=doc.get("source_id"),
        title=doc.get("title"),
        description=doc.get("description"),
        extra_metadata=doc.get("extra_metadata") or {},
    )
    for key in project_identity_keys(
        title=doc.get("title"),
        value=doc.get("estimated_value_eur"),
        authority=doc.get("authority_name"),
    ):
        if key not in keys:
            keys.append(key)
    return keys


# ── Project identity keys: το ΙΔΙΟ έργο με ΔΙΑΦΟΡΕΤΙΚΑ ΑΔΑ/ΑΔΑΜ ─────────────
# Το ΚΗΜΔΗΣ δημοσιεύει «Διακήρυξη» + «Προκήρυξη» της ίδιας διαδικασίας με
# διαφορετικά ΑΔΑΜ· η Διαύγεια άλλο ΑΔΑ («Περίληψη Διακήρυξης»). Χωρίς αυτά τα
# keys το ίδιο έργο εμφανίζεται 2-10× (π.χ. Ιπποκράτειο «108/2026» ×4).
# Απαιτείται ΑΚΡΙΒΩΣ ίδιο ποσό + ίδιος φορέας, ώστε να μη γίνονται false merges.
_NOTICE_PREFIX_TOKENS = {
    "διακηρυξη", "διακηρυξης", "προκηρυξη", "προκηρυξης", "περιληψη",
    "περιληψης", "περιληπτικη", "περιληπτικης", "διαγωνισμος", "διαγωνισμου",
    "ανοικτος", "ανοικτου", "ηλεκτρονικος", "ηλεκτρονικου", "δημοσιος",
    "κατω", "οριων", "ανω", "μεσω", "εσηδης", "προσκληση", "προσκλησης",
    "ο", "η", "το", "της", "του", "των", "με", "για", "και", "απο", "εκ",
}


def _norm_identity(text: Any) -> str:
    """Πεζά, χωρίς τόνους/στίξη — για σύγκριση ταυτότητας έργου."""
    t = unicodedata.normalize("NFD", str(text or ""))
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")
    t = t.lower()
    t = re.sub(r"[^0-9a-zα-ω]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _strip_notice_prefixes(title_norm: str) -> str:
    tokens = title_norm.split()
    i = 0
    while i < len(tokens) and tokens[i] in _NOTICE_PREFIX_TOKENS:
        i += 1
    return " ".join(tokens[i:])


def project_identity_keys(
    *, title: Any, value: Any, authority: Any,
) -> list[str]:
    """Keys «ίδιου έργου» — ίδιο ποσό + ίδιος φορέας ΚΑΙ:
    (α) πλήρης normalized τίτλος >= 40 χαρ. μετά από strip τύπων-προθημάτων, ή
    (β) αριθμός διακήρυξης NNN/YYYY στον τίτλο."""
    if not isinstance(value, (int, float)) or float(value) <= 0:
        return []
    authority_norm = _norm_identity(authority)
    if not authority_norm:
        return []
    value_key = f"{round(float(value), 2):.2f}"
    title_norm = _norm_identity(title)
    stripped = _strip_notice_prefixes(title_norm)
    keys: list[str] = []
    if len(stripped) >= 40:
        digest = hashlib.sha1(
            f"{stripped}|{value_key}|{authority_norm}".encode("utf-8")
        ).hexdigest()[:16]
        keys.append(f"PROJ:T:{digest}")
    m = re.search(r"\b(\d{1,4})\s*/\s*(20\d{2})\b", str(title or ""))
    if m:
        keys.append(
            f"PROJ:D:{m.group(1)}/{m.group(2)}|{value_key}|{authority_norm}")
    return keys


# ── Sweep / merge ─────────────────────────────────────────────────────────
async def backfill_dedup_keys(*, batch_size: int = 500) -> dict[str, int]:
    """Σαρώνει tenders που δεν έχουν περάσει και τα συμπληρώνει.

    Marker ``proj_backfilled_at``: κάθε doc περνά ΑΚΡΙΒΩΣ μία φορά — αλλιώς
    docs που δεν μπορούν να βγάλουν PROJ key (χωρίς ποσό/φορέα) ξαναπιάνoνταν
    στο διηνεκές (ατέρμων loop 750k updates).
    """
    db = get_db()
    coll = db.tenders
    # ΜΟΝΟ το marker: όποιος δεν πέρασε ποτέ από το backfill. Τα υπόλοιπα
    # (ακόμα κι αν έχουν keys από παλιά) δεν μας αφορούν πλέον.
    cursor = coll.find(
        {"proj_backfilled_at": {"$exists": False}},
        projection={
            "_id": 1, "source": 1, "source_id": 1,
            "title": 1, "description": 1, "extra_metadata": 1,
            # ΑΠΑΡΑΙΤΗΤΑ για PROJ keys — χωρίς αυτά κάθε batch έβγαζε 0 PROJ
            # και το filter ξαναέπιανε τα ίδια docs.
            "estimated_value_eur": 1, "authority_name": 1,
        },
    ).limit(batch_size)

    updates = 0
    found_keys = 0
    now = datetime.now(timezone.utc)
    async for doc in cursor:
        keys = extract_dedup_keys_from_tender_doc(doc)
        await coll.update_one(
            {"_id": doc["_id"]},
            {"$set": {"dedup_keys": keys, "proj_backfilled_at": now}},
        )
        updates += 1
        found_keys += len(keys)
    return {"updated": updates, "keys_extracted": found_keys}


async def find_and_merge_duplicates(*, dry_run: bool = False) -> dict[str, Any]:
    """Βρίσκει tenders με κοινά dedup_keys και τα συγχωνεύει.

    Στρατηγική επιλογής primary:
      1. Source priority: diavgeia > isupplies > άλλο (η Διαύγεια έχει την
         επίσημη απόφαση).
      2. Παλαιότερο ``created_at``.
      3. Με enriched detail.

    Τα secondary tenders παραμένουν στη βάση αλλά σημαδεύονται με
    ``duplicate_of`` και αποκλείονται από queries που γίνονται από το UI.
    """
    db = get_db()
    coll = db.tenders

    pipeline: list[dict[str, Any]] = [
        {"$match": {
            "dedup_keys": {"$exists": True, "$ne": []},
            "duplicate_of": {"$exists": False},
        }},
        {"$unwind": "$dedup_keys"},
        {"$group": {
            "_id": "$dedup_keys",
            "tender_ids": {"$addToSet": "$_id"},
            "count": {"$sum": 1},
        }},
        {"$match": {"count": {"$gte": 2}}},
    ]

    groups = [g async for g in coll.aggregate(pipeline)]
    if not groups:
        return {"groups": 0, "merged": 0, "primaries": 0, "dry_run": dry_run}

    SOURCE_PRIORITY = {"diavgeia": 0, "isupplies": 1}

    merged = 0
    primaries = 0
    visited: set[ObjectId] = set()

    for g in groups:
        ids = [tid for tid in g["tender_ids"] if tid not in visited]
        if len(ids) < 2:
            continue
        docs = []
        async for d in coll.find({"_id": {"$in": ids}}):
            docs.append(d)

        # Διάλεξε primary
        def sort_key(d: dict[str, Any]) -> tuple[int, datetime, int]:
            return (
                SOURCE_PRIORITY.get(d.get("source", ""), 9),
                d.get("created_at") or datetime.now(timezone.utc),
                0 if d.get("detail_fetched") else 1,
            )
        docs.sort(key=sort_key)
        primary = docs[0]
        secondaries = docs[1:]
        primaries += 1

        # Συγχώνευσε dedup_keys + ένωσε aliases σε primary
        primary_keys = set(primary.get("dedup_keys") or [])
        primary_aliases = list(primary.get("aliases") or [])
        for sec in secondaries:
            primary_keys.update(sec.get("dedup_keys") or [])
            alias_entry = {
                "source": sec.get("source"),
                "source_id": sec.get("source_id"),
                "url": sec.get("url"),
            }
            if alias_entry not in primary_aliases:
                primary_aliases.append(alias_entry)

        if not dry_run:
            await coll.update_one(
                {"_id": primary["_id"]},
                {"$set": {
                    "dedup_keys": sorted(primary_keys),
                    "aliases": primary_aliases,
                }},
            )
            for sec in secondaries:
                await coll.update_one(
                    {"_id": sec["_id"]},
                    {"$set": {
                        "duplicate_of": primary["_id"],
                        "status": "duplicate",
                    }},
                )
                # Re-link: τα matches του duplicate ΜΕΤΑΦΕΡΟΝΤΑΙ στο primary —
                # αλλιώς χάνεται ευκαιρία που υπήρχε μόνο στο duplicate doc
                # (π.χ. Nova «ψηφιακών €945k» χάθηκε όταν το primary δεν είχε).
                # Αν το primary έχει ήδη match για το ίδιο (user, product) →
                # supersede (το primary το καλύπτει).
                now_ts = datetime.now(timezone.utc)
                cursor_m = db.matches.find(
                    {"tender_id": sec["_id"],
                     "user_status": {"$nin": ["won", "lost", "ignored"]}},
                    {"user_id": 1, "product_id": 1})
                async for m in cursor_m:
                    exists = await db.matches.find_one({
                        "user_id": m.get("user_id"),
                        "product_id": m.get("product_id"),
                        "tender_id": primary["_id"]})
                    if exists:
                        await db.matches.update_one(
                            {"_id": m["_id"]},
                            {"$set": {"user_status": "superseded",
                                      "superseded_reason": "duplicate_doc",
                                      "updated_at": now_ts}})
                    else:
                        patch: dict[str, Any] = {
                            "tender_id": primary["_id"], "updated_at": now_ts}
                        for f in ("title", "deadline", "estimated_value_eur",
                                  "authority_name", "published_at", "url",
                                  "cpv_codes"):
                            if primary.get(f) is not None:
                                patch[f"tender_{f}"] = primary.get(f)
                        await db.matches.update_one(
                            {"_id": m["_id"]}, {"$set": patch})
                visited.add(sec["_id"])
                merged += 1
        else:
            for sec in secondaries:
                visited.add(sec["_id"])
                merged += 1

    logger.info(
        "dedup sweep: groups={} primaries={} merged={} dry_run={}",
        len(groups), primaries, merged, dry_run,
    )
    return {
        "groups": len(groups),
        "primaries": primaries,
        "merged": merged,
        "dry_run": dry_run,
    }


async def run_dedup_sweep() -> dict[str, Any]:
    """Full sweep: backfill keys → merge duplicates."""
    backfill = await backfill_dedup_keys(batch_size=2000)
    merge = await find_and_merge_duplicates(dry_run=False)
    return {"backfill": backfill, "merge": merge}
