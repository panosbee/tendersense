"""Μέσοι όροι αξιών αναθέσεων ανά θεματική (από ΚΗΜΔΗΣ συμβάσεις).

Τα CPV ζουν στο ``objects[].cpvs`` (array) — κάθε object έχει τη δική του
αξία (cost_without_vat). Benchmark: avg/min/max αξίας ανά οικογένεια CPV,
με n_objects ΚΑΙ n_contracts (distinct ΑΔΑΜ) — ποτέ γυμνό ποσοστό.
"""
from __future__ import annotations

from typing import Any

from loguru import logger

from backend.db.mongo import get_db
from backend.db.repositories import kimdis_repo

CONTRACTS = kimdis_repo.CONTRACTS

# Ντετερμινιστικά συνώνυμα θεματικών — το ελληνικό «φύλαξη» δεν κάνει
# lexical match με την επίσημη περιγραφή «Υπηρεσίες ασφάλειας» (7971).
# Εδώ μπαίνουν τα κοινά συνώνυμα των υπηρεσιών. ΟΧΙ LLM — κωδικολογικό.
THEMATIC_SYNONYMS: dict[str, str] = {
    "φυλαξ": "7971", "ασφαλει": "7971", "security": "7971", "φρουρησ": "7971",
    "καθαρισ": "9091", "καθαριοτητ": "9091", "cleaning": "9091",
    "σιτισ": "5552", "catering": "5552", "τροφοδοσ": "5552", "εστιασ": "5550",
    "συντηρησ": "5000", "maintenance": "5000", "επισκευ": "5000",
    "μεταφορ": "6000", "μετακομισ": "6010",
    "κηπουρ": "7731", "πρασινο": "7731",
    "απολυμανσ": "9092", "απεντομωσ": "9092",
    "αποκομιδ": "9051", "απορριμμα": "9051", "σκουπιδι": "9051",
    "φωτοτυπικ": "7952", "εκτυπωσ": "7981",
    "νομικ": "7911", "λογιστικ": "7921", "ελεγκτ": "7921",
    "εκπαιδευ": "8050", "καταρτισ": "8050", "σεμιναρι": "8050",
    "συμβουλευτ": "7940", "consulting": "7940", "μελετ": "7100",
    "ασφαλιστικ": "6651", "πιστοποιησ": "7913",
    "εργαστιμ": "7190", "δοκιμ": "7160",
}


def _normalize(text: str) -> str:
    import unicodedata

    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower()


async def _resolve_prefix(query: str) -> tuple[str, str | None] | None:
    """(digits_prefix, label) από κωδικό ή ελεύθερο κείμενο."""
    digits = "".join(ch for ch in query if ch.isdigit())
    if len(digits) >= 3:
        label = None
        cpv_doc = await get_db().cpv_codes.find_one(
            {"code": {"$regex": f"^{digits[:4]}"}}, {"description_el": 1}
        )
        if cpv_doc:
            label = cpv_doc.get("description_el")
        return digits[:4], label

    # 1) Ντετερμινιστικά συνώνυμα θεματικών
    norm = _normalize(query)
    for synonym, family in THEMATIC_SYNONYMS.items():
        if synonym in norm:
            label = None
            cpv_doc = await get_db().cpv_codes.find_one(
                {"code": {"$regex": f"^{family}"}}, {"description_el": 1}
            )
            if cpv_doc:
                label = cpv_doc.get("description_el")
            return family, label

    # 2) Lexical resolve στο λεξικό CPV
    from backend.core.ingestion.cpv_suggester import _mongo_shortlist_for_query

    cands = await _mongo_shortlist_for_query(query)
    if not cands:
        return None
    code = str(cands[0].get("code") or "")
    digits = "".join(ch for ch in code if ch.isdigit())
    if len(digits) < 3:
        return None
    return digits[:4], cands[0].get("description_el")


async def average_awards_by_thematic(
    *,
    prefix: str | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    db = get_db()
    resolved = await _resolve_prefix(prefix or "")
    if not resolved:
        return {"items": [], "note": f"δεν βρέθηκε CPV για «{prefix}»", "source": CONTRACTS}
    digits_prefix, label = resolved

    pipeline: list[dict[str, Any]] = [
        {"$match": {
            "cancelled": False,
            "objects.cpvs": {"$regex": digits_prefix},
        }},
        {"$unwind": "$objects"},
        {"$match": {"objects.cpvs": {"$regex": digits_prefix}, "objects.cost_without_vat": {"$gt": 0}}},
        {"$group": {
            "_id": None,
            "n_objects": {"$sum": 1},
            "contracts": {"$addToSet": "$adam"},
            "avg_eur": {"$avg": "$objects.cost_without_vat"},
            "min_eur": {"$min": "$objects.cost_without_vat"},
            "max_eur": {"$max": "$objects.cost_without_vat"},
        }},
        {"$project": {
            "n_objects": 1,
            "n_contracts": {"$size": "$contracts"},
            "avg_eur": 1, "min_eur": 1, "max_eur": 1,
        }},
    ]
    rows = [d async for d in db[CONTRACTS].aggregate(pipeline)]
    if not rows or not rows[0].get("n_objects"):
        return {"items": [], "note": f"καμία σύμβαση για CPV {digits_prefix}", "source": CONTRACTS}

    r = rows[0]
    items = [{
        "cpv_family": digits_prefix,
        "label": label or digits_prefix,
        "n_objects": int(r["n_objects"]),
        "n_contracts": int(r["n_contracts"]),
        "avg_eur": round(float(r["avg_eur"]), 0),
        "min_eur": round(float(r["min_eur"]), 0),
        "max_eur": round(float(r["max_eur"]), 0),
    }]

    # Top υπο-οικογένειες (6ψήφια) — αναλυτικότερο benchmark
    sub_pipeline: list[dict[str, Any]] = [
        {"$match": {"cancelled": False, "objects.cpvs": {"$regex": digits_prefix}}},
        {"$unwind": "$objects"},
        {"$match": {"objects.cpvs": {"$regex": digits_prefix}, "objects.cost_without_vat": {"$gt": 0}}},
        {"$addFields": {"family6": {"$substrCP": [{"$arrayElemAt": ["$objects.cpvs", 0]}, 0, 6]}}},
        {"$group": {
            "_id": "$family6",
            "n": {"$sum": 1},
            "avg": {"$avg": "$objects.cost_without_vat"},
        }},
        {"$sort": {"n": -1}},
        {"$limit": 5},
    ]
    subs = [d async for d in db[CONTRACTS].aggregate(sub_pipeline)]
    if len(subs) > 1:
        items[0]["sub_families"] = [
            {"cpv6": s["_id"], "n": int(s["n"]), "avg_eur": round(float(s["avg"]), 0)}
            for s in subs
        ]

    logger.info("average awards thematic {} -> objects={} contracts={}",
                digits_prefix, int(r["n_objects"]), int(r["n_contracts"]))
    return {
        "items": items,
        "note": (
            "Μέσες/ακραίες αξίες αντικειμένων αναθέσεων από συμβάσεις ΚΗΜΔΗΣ "
            "(CC BY 4.0) — benchmark για προσφορές υπηρεσιών. ΟΧΙ δέσμευση τιμής."
        ),
        "source": CONTRACTS,
    }
