"""BI features v2 — πληρωμές, εκπτώσεις, ισχύς κατόχου, κοινοπραξίες.

Κανόνας προϊόντος: κάθε νούμερο απαντάει σε «να κατέβω; / σε τι τιμή; /
εναντίον ποιου;». Τα νούμερα είναι ΝΤΕΡΜΙΝΙΣΤΙΚΑ (αποδείξιμα από τα raw
δεδομένα)· η ερμηνεία γίνεται από το LLM στον ``narrator`` — και αν το
LLM πέσει, τα νούμερα μένουν ορθά (fail-closed).

Οι ανακατασκευές τρέχουν στο ημερήσιο bi_compute job μαζί με τα βασικά
views (radar/recurring/benchmarks/share/competitors).
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from backend.core.bi.entity_normalize import (
    canonical_authority,
    display_name,
    split_consortium,
)
from backend.db.mongo import get_db
from backend.db.repositories import kimdis_repo

PAYMENT_BEHAVIOR = "bi_payment_behavior"
DISCOUNTS = "bi_discount_curves"
INCUMBENCY = "bi_incumbency"
JV_NODES = "bi_jv_nodes"
JV_EDGES = "bi_jv_edges"

# Vats που είναι εμφανώς σκουπίδια (δεν είναι ΑΦΜ)
_JUNK_VAT_RE = re.compile(r"ΑΝΕΥ|^Α{2}$|^α{2}$|^0+$|^\-|^$")
# Έκπτωση εκτός [-30%, +75%] = λάθος δεδομένα (π.χ. budget λάθος ή ακυρωθείσα)
_MIN_DISCOUNT_PCT = -30.0
_MAX_DISCOUNT_PCT = 75.0
# Πληρωμή 0..6 έτη μετά την υπογραφή — αλλιώς είναι λάθος σύνδεση
_MAX_PAYMENT_DELAY_DAYS = 2190
_MIN_PAYMENTS_FOR_STATS = 5

_PAYMENT_AMENDMENT_TITLE = None  # δεν χρειάζεται στα payments

# Δεν μπορώ να εισάγω _AMENDMENT_RE από το __init__ (κυκλικό) — το
# επαναδηλώνω τοπικά (ίδιο pattern, μία πηγή αλήθειας στο __init__).
_AMENDMENT_PATTERN = (
    r"ΠΑΡΑΤΑΣΗ|ΤΡΟΠΟΠΟΙΗΣΗ|ΤΡΟΠΟΠΟΙΗΤΙΚ|ΚΑΤΑΡΓΗΣΗ|ΥΠΟΚΑΤΑΣΤΑΣΗ|"
    r"ΟΡΘΗ ΕΠΑΝΑΛΗΨΗ|ΑΝΑΘΕΩΡΗΣΗ|\bΑΠΕ\b|\bΑ.Π.Ε\b|"
    r"ΕΠΙΜΕΡΟΥΣ|ΕΚΤΕΛΕΣΤΙΚ"
)
_AMENDMENT_RE = re.compile(_AMENDMENT_PATTERN, re.I)


def _pct(sorted_days: list[int], p: float) -> float:
    """Εκατοστημόριο (nearest-rank)."""
    if not sorted_days:
        return 0.0
    idx = min(len(sorted_days) - 1, max(0, int(round(p / 100 * len(sorted_days))) - 1))
    return float(sorted_days[idx])


def _clean_vat(v: str | None) -> str | None:
    v = (v or "").strip()
    if not v or _JUNK_VAT_RE.search(v):
        return None
    return v


# ── 1. Συμπεριφορά πληρωμών ανά φορέα ────────────────────────────────────────

async def rebuild_payment_behavior() -> int:
    """«Πόσες μέρες κάνει πραγματικά ο κάθε φορέας να πληρώσει;»

    Σύνδεση εντολής πληρωμής → σύμβαση (contract_adam) και μέτρηση
    ημερών από υπογραφή σύμβασης μέχρι υπογραφή εντάλματος. Median/P90/
    ποσοστά εντός 60-90 ημερών + τάση τελευταίου 6μήνου vs προηγούμενου.
    """
    db = get_db()
    now = datetime.now(UTC)

    signed: dict[str, datetime] = {}
    cursor = db[kimdis_repo.CONTRACTS].find(
        {"contract_signed_date": {"$ne": None}},
        {"adam": 1, "contract_signed_date": 1},
    )
    async for doc in cursor:
        if doc.get("adam"):
            signed[str(doc["adam"])] = doc["contract_signed_date"]

    per_org: dict[str, dict[str, Any]] = {}
    pcursor = db[kimdis_repo.PAYMENTS].find(
        {"contract_adam": {"$ne": None}},
        {"contract_adam": 1, "signed_date": 1, "submission_date": 1,
         "organization_key": 1, "organization_name": 1},
    )
    async for p in pcursor:
        cdate = signed.get(str(p.get("contract_adam")))
        pdate = p.get("signed_date") or p.get("submission_date")
        if not cdate or not pdate:
            continue
        if cdate.tzinfo is None:
            cdate = cdate.replace(tzinfo=UTC)
        if pdate.tzinfo is None:
            pdate = pdate.replace(tzinfo=UTC)
        days = (pdate - cdate).days
        if days < 0 or days > _MAX_PAYMENT_DELAY_DAYS:
            continue
        org = p.get("organization_key") or "_unknown"
        slot = per_org.setdefault(org, {
            "organization_name": p.get("organization_name") or "Άγνωστος φορέας",
            "days": [],
            "recent": [],
            "prior": [],
            "latest": pdate,
        })
        slot["days"].append(days)
        if pdate >= now - timedelta(days=180):
            slot["recent"].append(days)
        elif pdate >= now - timedelta(days=360):
            slot["prior"].append(days)
        if pdate > slot["latest"]:
            slot["latest"] = pdate

    rows: list[dict[str, Any]] = []
    for org, s in per_org.items():
        days = s["days"]
        if len(days) < _MIN_PAYMENTS_FOR_STATS:
            continue
        sdays = sorted(days)
        recent = sorted(s["recent"])
        prior = sorted(s["prior"])
        med = _pct(sdays, 50)
        recent_med = _pct(recent, 50) if len(recent) >= 3 else None
        prior_med = _pct(prior, 50) if len(prior) >= 3 else None
        trend = None
        if recent_med and prior_med and prior_med > 0:
            trend = round((recent_med - prior_med) / prior_med * 100, 1)
        rows.append({
            "organization_key": org,
            "organization_name": s["organization_name"],
            "payments_count": len(days),
            "median_days": round(med, 1),
            "avg_days": round(sum(days) / len(days), 1),
            "p90_days": round(_pct(sdays, 90), 1),
            "within_60_pct": round(100 * sum(d <= 60 for d in days) / len(days), 1),
            "within_90_pct": round(100 * sum(d <= 90 for d in days) / len(days), 1),
            "recent_median_days": recent_med,
            "prior_median_days": prior_med,
            "trend_pct": trend,
            "latest_payment": s["latest"],
            "built_at": now,
        })

    await db[PAYMENT_BEHAVIOR].delete_many({})
    if rows:
        await db[PAYMENT_BEHAVIOR].insert_many(rows)
    logger.info("BI payments: {} οργανισμοί με στατιστικά πληρωμών", len(rows))
    return len(rows)


# ── 2. Καμπύλη έκπτωσης (budget → τελική αξία) ──────────────────────────────

async def rebuild_discount_curves() -> int:
    """«Πόσο κάτω από τον προϋπολογισμό κλείνει ο νικητής;»

    Λόγος τελικής αξίας / προϋπολογισμού ανά (φορέας × CPV οικογένεια ×
    έτος). Κάθε σύμβαση μετράει ΜΙΑ φορά ανά cpv6 (group by ΑΔΑΜ πρώτα).
    """
    db = get_db()
    now = datetime.now(UTC)
    pipeline = [
        {"$match": {
            "cancelled": False,
            "contract_budget": {"$gt": 0},
            "total_cost_without_vat": {"$gt": 0},
            "organization_key": {"$ne": None},
            "title": {"$not": _AMENDMENT_RE},
        }},
        {"$unwind": "$objects"},
        {"$unwind": "$objects.cpvs"},
        {"$group": {
            "_id": {
                "org": "$organization_key",
                "org_name": "$organization_name",
                "adam": "$adam",
                "cpv6": {"$substrCP": ["$objects.cpvs", 0, 6]},
            },
            "year": {"$first": {"$year": "$contract_signed_date"}},
            "budget": {"$first": "$contract_budget"},
            "cost": {"$first": "$total_cost_without_vat"},
        }},
    ]

    per_key: dict[tuple[str, str, int], dict[str, Any]] = {}
    async for doc in db[kimdis_repo.CONTRACTS].aggregate(pipeline):
        year = doc.get("year")
        if not year or not doc.get("budget"):
            continue
        discount = 100.0 * (1.0 - float(doc["cost"]) / float(doc["budget"]))
        if discount < _MIN_DISCOUNT_PCT or discount > _MAX_DISCOUNT_PCT:
            continue
        key = (doc["_id"]["org"], doc["_id"]["cpv6"], int(year))
        slot = per_key.setdefault(key, {
            "org": doc["_id"]["org"],
            "org_name": doc["_id"]["org_name"],
            "cpv6": doc["_id"]["cpv6"],
            "year": int(year),
            "discounts": [],
            "budgets": [],
            "finals": [],
        })
        slot["discounts"].append(discount)
        slot["budgets"].append(float(doc["budget"]))
        slot["finals"].append(float(doc["cost"]))

    rows: list[dict[str, Any]] = []
    for (org, cpv6, year), s in per_key.items():
        ds = sorted(s["discounts"])
        rows.append({
            "organization_key": org,
            "organization_name": s["org_name"],
            "cpv6": cpv6,
            "year": year,
            "contract_count": len(ds),
            "avg_discount_pct": round(sum(ds) / len(ds), 1),
            "median_discount_pct": round(_pct([int(d * 10) for d in ds], 50) / 10.0, 1),
            "min_discount_pct": round(ds[0], 1),
            "max_discount_pct": round(ds[-1], 1),
            "avg_budget_eur": round(sum(s["budgets"]) / len(s["budgets"]), 2),
            "avg_final_eur": round(sum(s["finals"]) / len(s["finals"]), 2),
            "built_at": now,
        })

    await db[DISCOUNTS].delete_many({})
    if rows:
        await db[DISCOUNTS].insert_many(rows)
    logger.info("BI discounts: {} σημεία καμπύλης έκπτωσης", len(rows))
    return len(rows)


# ── 3. Ισχύς κατόχου (συνεχόμενες νίκες) ───────────────────────────────────

async def rebuild_incumbency() -> int:
    """«Πόσο πολιορκήσιμο είναι το φέουδο;» — streak συνεχόμενων νικών.

    Ανά (φορέας × cpv6): νικητής ανά έτος (πιο συχνό ΑΦΜ), συνεχόμενα έτη
    του ίδιου κατόχου, πλήθος διαφορετικών ανταγωνιστών, σκορ 0-100.
    """
    db = get_db()
    now = datetime.now(UTC)
    pipeline = [
        {"$match": {
            "cancelled": False,
            "contractors.vat_number": {"$ne": None},
            "organization_key": {"$ne": None},
            "start_date": {"$ne": None},
            "title": {"$not": _AMENDMENT_RE},
        }},
        {"$unwind": "$contractors"},
        {"$unwind": "$objects"},
        {"$unwind": "$objects.cpvs"},
        {"$group": {
            "_id": {
                "org": "$organization_key",
                "org_name": "$organization_name",
                "adam": "$adam",
            },
            "year": {"$first": {"$year": "$start_date"}},
            "vats": {"$addToSet": "$contractors.vat_number"},
            "names": {"$addToSet": "$contractors.name"},
            # ΟΛΑ τα cpv6 της σύμβασης — η ψήφος πιστώνεται ΜΙΑ φορά ανά
            # σύμβαση ανά cpv6 (όχι ανά (adam × cpv6) group — αλλιώς ένας
            # ανάδοχος με 4 CPV οικογένειες έπαιρνε 4 ψήφους το έτος).
            "cpv6s": {"$addToSet": {"$substrCP": ["$objects.cpvs", 0, 6]}},
        }},
    ]

    per_key: dict[tuple[str, str], dict[str, Any]] = {}
    async for doc in db[kimdis_repo.CONTRACTS].aggregate(pipeline):
        year = doc.get("year")
        vats = [_clean_vat(v) for v in (doc.get("vats") or [])]
        vats = [v for v in vats if v]
        cpv6s = [c for c in (doc.get("cpv6s") or []) if c]
        if not year or not vats or not cpv6s:
            continue
        # Κανονικοποίηση φορέα: «5Η Υ.ΠΕ.» == «5η ΔΥΠΕ» == «5η ΥΓ. ΠΕΡΙΦΕΡΕΙΑ»
        org_key = canonical_authority(doc["_id"]["org_name"]) or doc["_id"]["org"]
        for cpv6 in cpv6s:
            key = (org_key, cpv6)
            slot = per_key.setdefault(key, {
                "org": doc["_id"]["org"],
                "org_name": display_name(doc["_id"]["org_name"] or ""),
                "cpv6": cpv6,
                "by_year": {},
                "names": {},
                "contracts": 0,
            })
            slot["contracts"] += 1
            slot["by_year"].setdefault(int(year), Counter())
            for v in vats:
                slot["by_year"][int(year)][v] += 1
            for n in doc.get("names") or []:
                if n:
                    dn = display_name(n)
                    slot["names"][dn] = slot["names"].get(dn, 0) + 1

    rows: list[dict[str, Any]] = []
    for (org, cpv6), s in per_key.items():
        years = sorted(s["by_year"])
        if not years:
            continue
        winners: dict[int, str] = {}
        for y in years:
            winners[y] = s["by_year"][y].most_common(1)[0][0]
        holder = winners[years[-1]]
        streak = 0
        for y in reversed(years):
            if winners[y] == holder:
                streak += 1
            else:
                break
        all_vats = {v for c in s["by_year"].values() for v in c}
        if streak >= 3:
            score = 100
        elif streak == 2:
            score = 70
        elif streak == 1 and len(years) >= 3:
            score = 35
        else:
            score = 10
        name = max(s["names"].items(), key=lambda x: x[1])[0] if s["names"] else holder
        rows.append({
            "organization_key": org,
            "organization_name": s["org_name"],
            "cpv6": cpv6,
            "holder_vat": holder,
            "holder_name": name,
            "current_streak": streak,
            "years_observed": len(years),
            "first_year": years[0],
            "last_year": years[-1],
            "competitors_count": len(all_vats),
            "contract_count": s["contracts"],
            "score": score,
            "built_at": now,
        })

    await db[INCUMBENCY].delete_many({})
    if rows:
        await db[INCUMBENCY].insert_many(rows)
    logger.info("BI incumbency: {} ζεύγη φορέα×CPV με ιστορικό νικητών", len(rows))
    return len(rows)


# ── 5. Γράφος κοινοπραξιών ─────────────────────────────────────────────────

async def rebuild_jv_network() -> int:
    """«Ποιος συμπράττει με ποιον;» — co-occurrence γράφος αναδόχων.

    Κάθε σύμβαση με ≥2 αναδόχους δίνει ακμές ανά ζεύγος: βάρος = πλήθος
    κοινών συμβάσεων, κοινά CPV, κοινοί φορείς. Nodes με το συχνότερο
    όνομα ανά ΑΦΜ (ενιαία νομική μορφή — «Α.Ε.»/«Ι.Κ.Ε.» κλπ).
    Κοινοπραξίες που καταχωρίζονται σαν ΕΝΑΣ ανάδοχος («Κ/ΞΙΑ Α - Β»)
    διασπώνται στα μέλη τους — το δίκτυο δείχνει τους πραγματικούς κόμβους.
    """
    db = get_db()
    now = datetime.now(UTC)
    edges: dict[tuple[str, str], dict[str, Any]] = {}
    nodes: dict[str, dict[str, Any]] = {}

    def touch(vat: str, name: str, adam: str, year: int) -> None:
        node = nodes.setdefault(vat, {"vat": vat, "names": Counter(), "contracts": set()})
        node["names"][name] += 1 if name else 0
        node["contracts"].add(adam)

    cursor = db[kimdis_repo.CONTRACTS].find(
        {"cancelled": False, "contractors.1": {"$exists": True}},
        {"adam": 1, "contractors": 1, "organization_name": 1, "objects": 1,
         "start_date": 1},
    )
    n_pairs = 0
    async for doc in cursor:
        members = []
        for c in doc.get("contractors") or []:
            vat = _clean_vat(str(c.get("vat_number") or "") if isinstance(c, dict) else "")
            if not vat:
                continue
            name = display_name(c.get("name") or "")
            # Διάσπαση κοινοπραξιών που καταχωρίζονται σαν ένας ανάδοχος
            cons_members = split_consortium(c.get("name") or "")
            if cons_members:
                # τα μέλη μπαίνουν σαν ψευδο-κόμβοι με το ΑΦΜ της κοινοπραξίας
                # (δεν έχουμε ξεχωριστά ΑΦΜ — κρατάμε το ίδιο για σύνδεση)
                for m in cons_members:
                    members.append((vat, m))
            else:
                members.append((vat, name))
        if len(members) < 2:
            continue
        year = doc["start_date"].year if doc.get("start_date") else None
        cpvs = sorted({cpv[:6] for o in (doc.get("objects") or [])
                       for cpv in o.get("cpvs", [])})[:5]
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i], members[j]
                if a[0] == b[0]:
                    continue  # ίδιο ΑΦΜ (μέλη κοινοπραξίας χωρίς δικό ΑΦΜ)
                key = tuple(sorted([a[0], b[0]]))
                edge = edges.setdefault(key, {
                    "a_vat": key[0], "b_vat": key[1],
                    "weight": 0, "contracts": set(),
                    "orgs": set(), "cpvs": set(),
                })
                edge["weight"] += 1
                edge["contracts"].add(doc.get("adam"))
                if doc.get("organization_name"):
                    edge["orgs"].add(display_name(doc["organization_name"]))
                edge["cpvs"].update(cpvs)
                n_pairs += 1
        for vat, name in members:
            touch(vat, name, doc.get("adam") or "", year or 0)

    node_rows = []
    for vat, n in nodes.items():
        best_name = n["names"].most_common(1)[0][0] if n["names"] else ""
        node_rows.append({
            "vat": vat,
            "name": best_name,
            "contract_count": len(n["contracts"]),
            "built_at": now,
        })
    edge_rows = []
    for (a, b), e in edges.items():
        edge_rows.append({
            "a_vat": a,
            "b_vat": b,
            "a_name": nodes.get(a, {}).get("names", Counter()).most_common(1)[0][0] if nodes.get(a, {}).get("names") else a,
            "b_name": nodes.get(b, {}).get("names", Counter()).most_common(1)[0][0] if nodes.get(b, {}).get("names") else b,
            "weight": e["weight"],
            "contract_count": len(e["contracts"]),
            "common_orgs": sorted(e["orgs"])[:12],
            "common_cpvs": sorted(e["cpvs"])[:8],
            "built_at": now,
        })

    await db[JV_NODES].delete_many({})
    await db[JV_EDGES].delete_many({})
    if node_rows:
        await db[JV_NODES].insert_many(node_rows)
    if edge_rows:
        await db[JV_EDGES].insert_many(edge_rows)
    logger.info("BI jv network: {} κόμβοι, {} ακμές", len(node_rows), len(edge_rows))
    return len(edge_rows)
