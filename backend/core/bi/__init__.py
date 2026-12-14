"""BI compute layer — materialized views over ΚΗΜΔΗΣ contracts/payments.

Ημερήσια ανακατασκευή (drop + rebuild) των views που τροφοδοτούν το
ραντάρ λήξης, τα price benchmarks, το market share και τα profiles
ανταγωνιστών. Τα views υπάρχουν για να είναι οι ερωτήσεις του chat
και του UI ακαριαίες (aggregations θα ήταν βαριά on-demand).
"""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from backend.config import get_settings
from backend.core.bi.entity_normalize import canonical_authority, display_name
from backend.db.mongo import get_db
from backend.db.repositories import kimdis_repo

EXPIRIES = "bi_contract_expiries"
BENCHMARKS = "bi_price_benchmarks"
MARKET_SHARE = "bi_market_share"
COMPETITORS = "bi_competitor_profiles"

# Πάνω από 1 δισ. € ανά σύμβαση = σκουπίδι της πηγής (demo/λάθος εγγραφές
# ΚΗΜΔΗΣ όπως «111.111.111.111» ή «303.170.105.004»). Οι νόμιμες μεγάλες
# συμβάσεις (ΕΡΓΟΣΕ ~500Μ) μένουν μέσα.
MAX_BI_CONTRACT_EUR = 1_000_000_000.0


def _credible_cost(cost: Any, vat: Any = None) -> bool:
    """Απορρίπτει ποσά-σκουπίδια: ≤0, >1δισ., ή ίσα με το ΑΦΜ του αναδόχου
    (η ΚΗΜΔΗΣ σε αρκετές εγγραφές βάζει το ΑΦΜ στο πεδίο ποσού — π.χ.
    ZERONO ΑΦΜ 998477820 «κόστισε» 998.487.820 €)."""
    try:
        value = float(cost)
    except (TypeError, ValueError):
        return False
    if value <= 0 or value > MAX_BI_CONTRACT_EUR:
        return False
    vat_str = str(vat or "").strip()
    if vat_str.isdigit() and abs(value - float(vat_str)) < 1.0:
        return False
    return True


async def _rebuild_into(collection: str, pipeline: list[dict[str, Any]], source: str) -> int:
    db = get_db()
    await db[collection].delete_many({})
    docs: list[dict[str, Any]] = []
    async for doc in db[source].aggregate(pipeline):
        docs.append(doc)
    if docs:
        await db[collection].insert_many(docs)
    return len(docs)


async def rebuild_expiry_radar() -> int:
    """Συμβάσεις που λήγουν εντός 12 μηνών — ΟΧΙ εφάπαξ αναθέσεις.

    Ποιοτικά φίλτρα (αλλιώς το ραντάρ δείχνει συναυλίες και γιορτές πίτας):
    - διάρκεια ≥ 90 ημέρες (η εφάπαξ ανάθεση έχει διάρκεια ~0)
    - αξία ≥ €30.000 (κάτω από αυτό δεν υπάρχει διαγωνιστική διαδικασία)
    - CPV blocklist (πολιτιστικά 92xx, εκδηλώσεις 7995xx)
    """
    settings = get_settings()
    now = datetime.now(UTC)
    horizon = now + timedelta(days=365)
    blocked = [p.strip() for p in settings.bi_radar_blocked_cpv_prefixes.split(",") if p.strip()]
    db = get_db()
    await db[EXPIRIES].delete_many({})

    q: dict[str, Any] = {
        "cancelled": False,
        "computed_expiry": {"$gte": now},
        "duration_days": {"$gte": settings.bi_radar_min_duration_days},
        # Τροποποιητικές πράξεις δεν είναι νέες συμβάσεις (θα μετρούσε
        # διπλά/τριπλά την ίδια σύμβαση στο ραντάρ).
        "title": {"$not": _AMENDMENT_RE},
    }
    if blocked:
        q["cpvs"] = {"$not": {"$elemMatch": {"$regex": f"^({'|'.join(blocked)})"}}}
    cursor = (
        db[kimdis_repo.CONTRACTS]
        .find(q, {
            "adam": 1, "title": 1, "organization_name": 1, "organization_vat": 1,
            "computed_expiry": 1, "contractors": 1, "start_date": 1,
            "total_cost_without_vat": 1, "total_cost_with_vat": 1,
            "contract_budget": 1, "contract_type": 1, "objects": 1,
            "refs": 1, "duration_days": 1,
        })
        .sort("computed_expiry", 1)
    )
    docs: list[dict[str, Any]] = []
    async for doc in cursor:
        value = doc.get("total_cost_without_vat")
        if value is None:
            value = doc.get("total_cost_with_vat")
        # _credible_cost: αντέχει σε ακαθάριστα ποσά της πηγής
        # ("111.111.111.111", ΑΦΜ-ποσά) χωρίς ValueError.
        if not _credible_cost(value):
            continue
        if float(value) < settings.bi_radar_min_value_eur:
            continue
        expiry = doc.get("computed_expiry")
        if expiry and expiry > horizon:
            continue
        docs.append({
            "adam": doc.get("adam"),
            "title": doc.get("title"),
            "organization_name": doc.get("organization_name"),
            "organization_vat": doc.get("organization_vat"),
            "computed_expiry": expiry,
            "days_until_expiry": int((expiry - now).days) if expiry else None,
            "start_date": doc.get("start_date"),
            "duration_days": doc.get("duration_days"),
            "contractors": doc.get("contractors") or [],
            "total_cost_without_vat": doc.get("total_cost_without_vat"),
            "total_cost_with_vat": doc.get("total_cost_with_vat"),
            "contract_budget": doc.get("contract_budget"),
            "contract_type": doc.get("contract_type"),
            "cpvs": sorted({
                cpv for obj in (doc.get("objects") or []) for cpv in obj.get("cpvs", [])
            }),
            "refs": doc.get("refs"),
            "built_at": now,
        })
    if docs:
        await db[EXPIRIES].insert_many(docs)
    return len(docs)


RECURRING = "bi_recurring_procurements"

# Τροποποιητικές πράξεις — ΔΕΝ είναι νέες συμβάσεις. Χωρίς αυτό το φίλτρο,
# μια «2η Τροποποίηση» μετράει σαν νέα σύμβαση (τριπλασιάζει τζίρους και
# μολύνει ραντάρ/περιοδικότητα/μερίδια).
_AMENDMENT_PATTERN = (
    r"ΠΑΡΑΤΑΣΗ|ΤΡΟΠΟΠΟΙΗΣΗ|ΤΡΟΠΟΠΟΙΗΤΙΚ|ΚΑΤΑΡΓΗΣΗ|ΥΠΟΚΑΤΑΣΤΑΣΗ|"
    r"ΟΡΘΗ ΕΠΑΝΑΛΗΨΗ|ΑΝΑΘΕΩΡΗΣΗ|\bΑΠΕ\b|\bΑ.Π.Ε\b|"
    r"ΕΠΙΜΕΡΟΥΣ|ΕΚΤΕΛΕΣΤΙΚ"
)
_AMENDMENT_RE = re.compile(_AMENDMENT_PATTERN, re.I)


def _is_amendment(title: str | None) -> bool:
    return bool(_AMENDMENT_RE.search(title or ""))


async def _cpv_descriptions() -> dict[str, str]:
    """code (8ψήφιο) → ελληνική περιγραφή από την τοπική ταξινομία."""
    out: dict[str, str] = {}
    cursor = get_db().cpv_codes.find({}, {"code": 1, "description_el": 1})
    async for doc in cursor:
        code = str(doc.get("code") or "")
        desc = (doc.get("description_el") or "").strip()
        if code and desc:
            out[code] = desc
    return out


async def rebuild_recurring_procurements() -> int:
    """Περιοδικότητα: ίδιος φορέας + ίδια οικογένεια CPV που επανεμφανίζεται.

    Κανόνες ποιότητας (από real-world validation):
    - Τροποποιητικές πράξεις (παράταση/τροποποίηση/ΑΠΕ…) ΕΞΑΙΡΟΥΝΤΑΙ — δεν
      είναι νέες συμβάσεις.
    - Ομαδοποίηση ανά ΑΔΑΜ ΠΡΩΤΑ: μια σύμβαση με 9 CPV μετράει ΜΙΑ εμφάνιση
      (όχι 9 ψεύτικα μοτίβα).
    - Εμφανίσεις ≥ min_appearances (3) — αλλιώς είναι σύμπτωση.
    - Πρόβλεψη ΠΑΝΤΑ στο μέλλον (προβολή στον επόμενο κύκλο αν πέρασε).
    """
    db = get_db()
    now = datetime.now(UTC)
    settings = get_settings()
    blocked = [p.strip() for p in settings.bi_radar_blocked_cpv_prefixes.split(",") if p.strip()]
    min_appearances = max(2, settings.bi_recurring_min_appearances)

    # 1) Contract-level aggregation: ανά ΑΔΑΜ, χωρίς amendment titles.
    pipeline = [
        {"$match": {
            "cancelled": False,
            "start_date": {"$ne": None},
            "organization_key": {"$ne": None},
            "title": {"$not": re.compile(_AMENDMENT_PATTERN, re.I)},
        }},
        {"$unwind": "$objects"},
        {"$unwind": "$objects.cpvs"},
        {"$group": {
            "_id": {
                "org": "$organization_key",
                "org_name": "$organization_name",
                "adam": "$adam",
            },
            "years": {"$addToSet": {"$year": "$start_date"}},
            "starts": {"$addToSet": "$start_date"},
            "avg_cost": {"$avg": "$total_cost_without_vat"},
            "cpvs": {"$addToSet": "$objects.cpvs"},
            "contractors": {"$push": "$contractors"},
        }},
    ]

    # 2) Python: primary CPV ανά σύμβαση → group ανά (org, cpv6) → μοτίβα.
    per_org_cpv: dict[tuple[str, str], dict[str, Any]] = {}
    async for doc in db[kimdis_repo.CONTRACTS].aggregate(pipeline):
        cpvs = sorted(doc.get("cpvs") or [])
        if not cpvs:
            continue
        primary = cpvs[0]  # πλήρης 8ψήφιος κωδικός
        cpv6 = primary[:6]
        if any(cpv6.startswith(p) for p in blocked):
            continue
        # Κανονικοποίηση φορέα: «5Η Υ.ΠΕ. ΘΕΣΣΑΛΙΑΣ» == «5η ΔΥΠΕ ΘΕΣΣΑΛΙΑΣ»
        org_key = canonical_authority(doc["_id"]["org_name"]) or doc["_id"]["org"]
        key = (org_key, cpv6)
        slot = per_org_cpv.setdefault(key, {
            "org": doc["_id"]["org"],
            "org_name": display_name(doc["_id"]["org_name"] or ""),
            "cpv6": cpv6,
            "full_cpv": primary,
            "years": set(),
            "starts": [],
            "adams": set(),
            "costs": [],
            "contractors": {},
        })
        slot["years"].update(doc.get("years") or [])
        slot["starts"].extend(doc.get("starts") or [])
        slot["adams"].add(doc["_id"]["adam"])
        if doc.get("avg_cost"):
            slot["costs"].append(doc["avg_cost"])
        for lst in doc.get("contractors") or []:
            for c in lst or []:
                if c.get("vat_number"):
                    cname = display_name(c.get("name") or "")
                    k2 = f"{cname}::{c.get('vat_number')}"
                    slot["contractors"][k2] = slot["contractors"].get(k2, 0) + 1

    rows = []
    for (org, cpv6), slot in per_org_cpv.items():
        years = sorted(slot["years"])
        if len(years) < min_appearances:
            continue
        gaps = sorted({years[i] - years[i - 1] for i in range(1, len(years))})
        if not gaps or gaps[0] < 1:
            continue
        cycle = gaps[0]
        starts = sorted(slot["starts"])
        last_start = starts[-1]
        if last_start.tzinfo is None:
            last_start = last_start.replace(tzinfo=UTC)
        try:
            next_prediction = last_start.replace(year=last_start.year + cycle)
        except ValueError:
            next_prediction = last_start.replace(year=last_start.year + cycle, day=28)
        while next_prediction <= now:
            try:
                next_prediction = next_prediction.replace(year=next_prediction.year + cycle)
            except ValueError:
                next_prediction = next_prediction.replace(year=next_prediction.year + cycle, day=28)
        avg_cost = round(sum(slot["costs"]) / len(slot["costs"]), 2) if slot["costs"] else 0
        if avg_cost < settings.bi_radar_min_value_eur:
            continue
        # Διαχωρισμός: «ανανεώσιμη σύμβαση» (1-2 συμβάσεις/κύκλο, προβλέψιμη)
        # vs «συνεχής προμήθεια» (δεκάδες συμβάσεις/έτος — ροή, άλλο προϊόν).
        contracts_per_year = round(len(slot["adams"]) / max(1, len(years)), 1)
        pattern_type = "renewable" if contracts_per_year <= 2.0 else "stream"
        top = sorted(slot["contractors"].items(), key=lambda x: -x[1])[:3]
        rows.append({
            "organization_key": org,
            "organization_name": slot["org_name"],
            "cpv6": cpv6,
            "full_cpv": slot["full_cpv"],
            "appearances": len(years),
            "years": years,
            "cycle_years": cycle,
            "last_start": starts[-1],
            "next_prediction": next_prediction,
            "contract_count": len(slot["adams"]),
            "contracts_per_year": contracts_per_year,
            "pattern_type": pattern_type,
            "avg_cost_eur": avg_cost,
            "top_contractors": [
                {"name": k.split("::")[0], "vat_number": k.split("::")[1]} for k, _ in top
            ],
            "built_at": now,
        })

    await db[RECURRING].delete_many({})
    if rows:
        await db[RECURRING].insert_many(rows)
    return len(rows)


async def rebuild_price_benchmarks() -> int:
    """Τιμή ανά μονάδα ανά CPV / φορέα / έτος — από τα objects των συμβάσεων."""
    now = datetime.now(UTC)
    pipeline = [
        {"$match": {"cancelled": False, "contract_signed_date": {"$ne": None}}},
        {"$unwind": "$objects"},
        {"$unwind": "$objects.cpvs"},
        {"$match": {
            "objects.unit_price_eur": {"$ne": None, "$gt": 0, "$lt": 1_000_000},
        }},
        # Πρώτα ανά (adam, cpv): object με 2 CPV (ή διπλό ίδιο CPV) μετράει
        # ΜΙΑ φορά — αλλιώς count/κόστος διπλομετριούνται.
        {"$group": {
            "_id": {"adam": "$adam", "cpv": "$objects.cpvs"},
            "org": {"$first": "$organization_name"},
            "date": {"$first": "$contract_signed_date"},
            "unit_price": {"$first": "$objects.unit_price_eur"},
            "cost": {"$first": "$objects.cost_without_vat"},
            "qty": {"$first": "$objects.quantity"},
        }},
        {"$group": {
            "_id": {
                "cpv": "$_id.cpv",
                "org": "$org",
                "year": {"$year": "$date"},
            },
            "count": {"$sum": 1},
            "min_unit_price": {"$min": "$unit_price"},
            "max_unit_price": {"$max": "$unit_price"},
            "avg_unit_price": {"$avg": "$unit_price"},
            "total_cost": {"$sum": "$cost"},
            "total_quantity": {"$sum": "$qty"},
        }},
    ]
    rows = []
    async for doc in get_db()[kimdis_repo.CONTRACTS].aggregate(pipeline):
        if not _credible_cost(doc.get("total_cost")):
            continue
        rows.append({
            "cpv": doc["_id"]["cpv"],
            "organization_name": doc["_id"]["org"],
            "year": int(doc["_id"]["year"]),
            "count": int(doc["count"]),
            "min_unit_price_eur": round(doc["min_unit_price"], 4),
            "max_unit_price_eur": round(doc["max_unit_price"], 4),
            "avg_unit_price_eur": round(doc["avg_unit_price"], 4),
            "total_cost_eur": round(doc["total_cost"], 2),
            "total_quantity": doc["total_quantity"],
            "built_at": now,
        })
    db = get_db()
    await db[BENCHMARKS].delete_many({})
    if rows:
        await db[BENCHMARKS].insert_many(rows)
    return len(rows)


async def rebuild_market_share() -> int:
    """Μερίδιο αγοράς: ΑΦΜ αναδόχου × CPV × φορέας × έτος.

    Two-stage group για να ΜΗΝ διπλομετρά:
    - Πρώτα ανά (vat, adam): μετράμε τους αναδόχους της σύμβασης.
    - Μετά ανά (vat, cpv, org, year): το object cost μοιράζεται ΣΤΟΥΣ
      αναδόχους της σύμβασης (cost ÷ n_contractors) — αλλιώς κοινοπραξία
      3 αναδόχων εμφάνιζε 3× το πραγματικό ποσό.
    """
    now = datetime.now(UTC)
    pipeline = [
        {"$match": {
            "cancelled": False,
            "contractors.vat_number": {"$ne": None},
            "title": {"$not": _AMENDMENT_RE},
            "total_cost_without_vat": {"$gt": 0, "$lt": MAX_BI_CONTRACT_EUR},
        }},
        {"$unwind": "$contractors"},
        {"$group": {
            "_id": {"vat": "$contractors.vat_number", "adam": "$adam"},
            "name": {"$first": "$contractors.name"},
            "n_contractors": {"$sum": 1},
            "org": {"$first": "$organization_name"},
            "date": {"$first": "$contract_signed_date"},
            "objects": {"$first": "$objects"},
        }},
        {"$unwind": "$objects"},
        {"$unwind": "$objects.cpvs"},
        {"$match": {
            "objects.cost_without_vat": {"$gt": 0, "$lt": MAX_BI_CONTRACT_EUR},
            "$expr": {"$not": {"$eq": [
                {"$toString": "$objects.cost_without_vat"},
                "$_id.vat",
            ]}},
        }},
        {"$group": {
            "_id": {
                "vat": "$_id.vat",
                "name": "$name",
                "cpv": "$objects.cpvs",
                "org": "$org",
                "year": {"$year": "$date"},
            },
            "contracts": {"$addToSet": "$_id.adam"},
            "total_cost": {"$sum": {"$divide": ["$objects.cost_without_vat", "$n_contractors"]}},
        }},
    ]
    rows = []
    async for doc in get_db()[kimdis_repo.CONTRACTS].aggregate(pipeline):
        if not _credible_cost(doc.get("total_cost"), doc["_id"].get("vat")):
            continue
        rows.append({
            "vat_number": doc["_id"]["vat"],
            "name": doc["_id"]["name"],
            "cpv": doc["_id"]["cpv"],
            "organization_name": doc["_id"]["org"],
            "year": int(doc["_id"]["year"]) if doc["_id"]["year"] else None,
            "contract_count": len(doc["contracts"]),
            "total_cost_eur": round(doc["total_cost"], 2),
            "built_at": now,
        })
    db = get_db()
    await db[MARKET_SHARE].delete_many({})
    if rows:
        await db[MARKET_SHARE].insert_many(rows)
    return len(rows)


async def rebuild_competitor_profiles() -> int:
    """Profile ανά ανάδοχο (ΑΦΜ): σύνολα, φορείς, CPV, χρονικό εύρος.

    Δύο σταδίων: πρώτα ανά (ΑΦΜ, ΑΔΑΜ) για να μετρήσει η αξία ΜΙΑ φορά ανά
    σύμβαση (το unwind objects/cpvs αλλιώς πολλαπλασιάζει τα ποσά).
    """
    now = datetime.now(UTC)
    pipeline = [
        {"$match": {
            "cancelled": False,
            "contractors.vat_number": {"$ne": None},
            "title": {"$not": _AMENDMENT_RE},
            "total_cost_without_vat": {"$gt": 0, "$lt": MAX_BI_CONTRACT_EUR},
        }},
        {"$unwind": "$contractors"},
        {"$unwind": "$objects"},
        {"$unwind": "$objects.cpvs"},
        {"$group": {
            "_id": {"vat": "$contractors.vat_number", "adam": "$adam"},
            "name": {"$first": "$contractors.name"},
            "cost": {"$first": "$total_cost_without_vat"},
            "organization_name": {"$first": "$organization_name"},
            "contract_signed_date": {"$first": "$contract_signed_date"},
            "cpvs": {"$addToSet": "$objects.cpvs"},
        }},
        {"$group": {
            "_id": {"vat": "$_id.vat"},
            "name": {"$first": "$name"},
            "contract_count": {"$addToSet": "$_id.adam"},
            "total_cost": {"$sum": "$cost"},
            "organizations": {"$addToSet": "$organization_name"},
            "cpvs": {"$addToSet": "$cpvs"},
            "first_signed": {"$min": "$contract_signed_date"},
            "last_signed": {"$max": "$contract_signed_date"},
        }},
    ]
    rows = []
    async for doc in get_db()[kimdis_repo.CONTRACTS].aggregate(pipeline):
        cpvs = sorted({c for grp in (doc.get("cpvs") or []) for c in grp})
        if not _credible_cost(doc.get("total_cost"), doc["_id"].get("vat")):
            continue
        rows.append({
            "vat_number": doc["_id"]["vat"],
            "name": doc.get("name"),
            "contract_count": len(doc.get("contract_count") or []),
            "total_cost_eur": round(doc.get("total_cost") or 0, 2),
            "organizations": doc.get("organizations") or [],
            "top_cpvs": cpvs[:10],
            "first_signed": doc.get("first_signed"),
            "last_signed": doc.get("last_signed"),
            "built_at": now,
        })
    db = get_db()
    await db[COMPETITORS].delete_many({})
    if rows:
        await db[COMPETITORS].insert_many(rows)
    return len(rows)


async def sweep_bi_compute() -> dict[str, int]:
    """Ημερήσιο recompute όλων των BI views.

    Κάθε view rebuild-άρεται ΑΝΕΞΑΡΤΗΤΑ — μια αποτυχία σε ένα (π.χ. radar)
    δεν μπλοκάρει τα υπόλοιπα (παλιά: ένα ValueError σκότωνε όλο το sweep).
    """
    from backend.core.bi.features import (  # local import: αποφυγή κυκλικής εξάρτησης
        rebuild_discount_curves,
        rebuild_incumbency,
        rebuild_jv_network,
        rebuild_payment_behavior,
    )

    jobs: list[tuple[str, Any]] = [
        ("expiries", rebuild_expiry_radar),
        ("recurring", rebuild_recurring_procurements),
        ("benchmarks", rebuild_price_benchmarks),
        ("market_share", rebuild_market_share),
        ("competitors", rebuild_competitor_profiles),
        ("payments", rebuild_payment_behavior),
        ("discounts", rebuild_discount_curves),
        ("incumbency", rebuild_incumbency),
        ("jv_edges", rebuild_jv_network),
    ]
    results: dict[str, int] = {}
    for name, fn in jobs:
        try:
            results[name] = await fn()
        except Exception as exc:  # noqa: BLE001
            results[name] = -1
            logger.exception("BI compute: {} failed (continuing with others): {}", name, exc)
    logger.info("BI compute: {}", results)
    return results
