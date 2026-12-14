"""Org-scoped exposure & limits ledger for the Risk workspace.

This is deliberately a ledger, not an accounting system: exposures are entered
or imported amounts, limits are policy thresholds, and every view is computed
deterministically. No LLM and no inferred amounts.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from bson import ObjectId

EXPOSURES = "invest_exposures"
LIMITS = "invest_limits"
EXPOSURE_TYPES = ("public_contract", "trade_receivable", "surety",
                  "loan", "credit_line", "other")
LIMIT_SCOPES = ("company", "group", "sector")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _public(doc: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in doc.items() if k not in ("_id", "org_id")}
    out["id"] = str(doc.get("_id") or "")
    if isinstance(out.get("as_of"), datetime):
        out["as_of"] = out["as_of"].date().isoformat()
    if isinstance(out.get("created_at"), datetime):
        out["created_at"] = out["created_at"].isoformat()
    return out


def _vat(value: Any) -> str | None:
    from backend.core.market_graph.companies import normalize_vat

    vat = normalize_vat(value)
    return vat if len(vat) == 9 else None


def _amount(value: Any) -> float:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise ValueError("amount_eur required") from None
    if amount < 0:
        raise ValueError("amount_eur must be >= 0")
    return round(amount, 2)


def _mitigation(value: Any) -> float:
    if value in (None, ""):
        return 0.0
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise ValueError("mitigation_eur must be numeric") from None
    if amount < 0:
        raise ValueError("mitigation_eur must be >= 0")
    return round(amount, 2)


async def add_exposure(db: Any, org_id: ObjectId,
                       data: dict[str, Any], *,
                       upsert: bool = False) -> dict[str, Any]:
    vat = _vat(data.get("counterparty_vat"))
    name = str(data.get("counterparty_name") or "").strip()[:180]
    if not name and vat:
        company = await db["market_companies"].find_one(
            {"vat": vat}, {"name": 1})
        name = str((company or {}).get("name") or "")[:180]
    if not name:
        raise ValueError("counterparty_name or VAT required")
    etype = str(data.get("exposure_type") or "other")
    if etype not in EXPOSURE_TYPES:
        raise ValueError(f"invalid exposure_type: {etype}")
    as_of = str(data.get("as_of") or date.today().isoformat())[:10]
    try:
        date.fromisoformat(as_of)
    except ValueError:
        raise ValueError("as_of must be YYYY-MM-DD") from None
    doc = {
        "org_id": org_id,
        "counterparty_vat": vat,
        "counterparty_name": name,
        "exposure_type": etype,
        "amount_eur": _amount(data.get("amount_eur")),
        "mitigation_eur": _mitigation(data.get("mitigation_eur")),
        "currency": str(data.get("currency") or "EUR").upper()[:3],
        "as_of": as_of,
        "valid_from": as_of,
        "valid_to": None,
        "source": str(data.get("source") or "manual").strip()[:80],
        "reference": str(data.get("reference") or "").strip()[:160] or None,
        "notes": str(data.get("notes") or "").strip()[:1000] or None,
        "created_at": _now(),
    }
    if upsert and doc["reference"]:
        existing = await db[EXPOSURES].find_one(
            {"org_id": org_id, "reference": doc["reference"],
             "$or": [{"valid_to": None}, {"valid_to": {"$exists": False}}]},
            {"_id": 1, "as_of": 1})
        if existing:
            old_date = str(existing.get("as_of") or "")[:10]
            if old_date == as_of:
                update_doc = dict(doc)
                update_doc.pop("created_at", None)
                await db[EXPOSURES].update_one(
                    {"_id": existing["_id"], "org_id": org_id},
                    {"$set": update_doc, "$setOnInsert": {
                        "created_at": doc["created_at"]}})
                fresh = await db[EXPOSURES].find_one(
                    {"_id": existing["_id"]})
                return _public(fresh or doc)
            if old_date and old_date > as_of:
                raise ValueError(
                    "stale as_of for reference (newer version exists)")
            await db[EXPOSURES].update_one(
                {"_id": existing["_id"], "org_id": org_id},
                {"$set": {"valid_to": as_of}})
    result = await db[EXPOSURES].insert_one(doc)
    doc["_id"] = result.inserted_id
    return _public(doc)


async def list_exposures(db: Any, org_id: ObjectId,
                         *, limit: int = 500,
                         as_of: str | None = None) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"org_id": org_id}
    if as_of:
        query["as_of"] = {"$lte": str(as_of)[:10]}
        query["$or"] = [
            {"valid_to": None},
            {"valid_to": {"$exists": False}},
            {"valid_to": {"$gt": str(as_of)[:10]}},
        ]
    else:
        query["$or"] = [
            {"valid_to": None},
            {"valid_to": {"$exists": False}},
        ]
    rows = await db[EXPOSURES].find(query).sort(
        [("as_of", -1), ("created_at", -1)]).limit(
        max(1, min(int(limit), 2000))).to_list(2000)
    return [_public(r) for r in rows]


async def delete_exposure(db: Any, org_id: ObjectId, item_id: str) -> bool:
    if not ObjectId.is_valid(item_id):
        return False
    result = await db[EXPOSURES].delete_one(
        {"_id": ObjectId(item_id), "org_id": org_id})
    return bool(result.deleted_count)


async def add_limit(db: Any, org_id: ObjectId,
                    data: dict[str, Any]) -> dict[str, Any]:
    scope = str(data.get("scope_type") or "company")
    if scope not in LIMIT_SCOPES:
        raise ValueError(f"invalid scope_type: {scope}")
    key = str(data.get("scope_key") or "").strip()[:180]
    if not key:
        raise ValueError("scope_key required")
    if scope == "company":
        key = _vat(key) or key
    elif scope == "sector":
        key = key.upper().replace("NACE:", "")
    doc = {
        "org_id": org_id,
        "scope_type": scope,
        "scope_key": key,
        "scope_label": str(data.get("scope_label") or key)[:180],
        "limit_eur": _amount(data.get("limit_eur")),
        "warning_pct": max(1.0, min(100.0, float(
            data.get("warning_pct") or 80))),
        "notes": str(data.get("notes") or "").strip()[:1000] or None,
    }
    await db[LIMITS].update_one(
        {"org_id": org_id, "scope_type": scope, "scope_key": key},
        {"$set": doc, "$setOnInsert": {"created_at": _now()}},
        upsert=True,
    )
    fresh = await db[LIMITS].find_one(
        {"org_id": org_id, "scope_type": scope, "scope_key": key})
    return _public(fresh or doc)


async def list_limits(db: Any, org_id: ObjectId) -> list[dict[str, Any]]:
    rows = await db[LIMITS].find(
        {"org_id": org_id}).sort(
        [("scope_type", 1), ("scope_key", 1)]).to_list(500)
    return [_public(r) for r in rows]


async def delete_limit(db: Any, org_id: ObjectId, item_id: str) -> bool:
    if not ObjectId.is_valid(item_id):
        return False
    result = await db[LIMITS].delete_one(
        {"_id": ObjectId(item_id), "org_id": org_id})
    return bool(result.deleted_count)


async def _group_map(db: Any, org_id: ObjectId) -> dict[str, dict[str, Any]]:
    docs = await db["group_entities"].find(
        {"org_id": org_id}, {"key": 1, "name": 1, "vat": 1,
                             "parent_key": 1, "entity_type": 1}).to_list(200)
    by_key = {str(d.get("key")): d for d in docs if d.get("key")}

    def root_of(doc: dict[str, Any]) -> dict[str, Any]:
        seen = set()
        cur = doc
        while cur.get("parent_key") and cur["parent_key"] not in seen:
            seen.add(cur.get("key"))
            cur = by_key.get(str(cur["parent_key"])) or cur
        return cur

    out = {}
    for doc in docs:
        vat = _vat(doc.get("vat"))
        if not vat:
            continue
        root = root_of(doc)
        out[vat] = {
            "group_key": str(root.get("key") or doc.get("key") or ""),
            "group_name": str(root.get("name") or doc.get("name") or ""),
            "is_parent": str(root.get("key")) == str(doc.get("key")),
        }
    return out


async def _sector_map(db: Any, vats: list[str]) -> dict[str, dict[str, str]]:
    from backend.core.macro.nace import SECTIONS, section_for_cpv

    out: dict[str, dict[str, str]] = {}
    if not vats:
        return out
    async for row in db["market_companies"].find(
            {"vat": {"$in": vats}}, {"vat": 1, "cpv2": 1, "cpv2_name": 1}):
        vat = str(row.get("vat") or "")
        section = section_for_cpv(row.get("cpv2")) or "UNKNOWN"
        out[vat] = {
            "sector_key": section,
            "sector_label": SECTIONS.get(section, "Άγνωστος κλάδος"),
            "cpv2": str(row.get("cpv2") or ""),
            "cpv2_name": str(row.get("cpv2_name") or ""),
        }
    return out


def aggregate(exposures: list[dict[str, Any]],
              limits: list[dict[str, Any]],
              groups: dict[str, dict[str, Any]],
              sectors: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Pure deterministic aggregation used by the API and tests."""
    total = 0.0
    total_mitigation = 0.0
    total_net = 0.0
    by_company: dict[str, dict[str, Any]] = {}
    by_group: dict[str, dict[str, Any]] = {}
    by_sector: dict[str, dict[str, Any]] = {}
    by_type: dict[str, float] = {}
    for e in exposures:
        amount = float(e.get("amount_eur") or 0.0)
        mitigation = min(amount, max(0.0, float(e.get("mitigation_eur") or 0.0)))
        net = round(amount - mitigation, 2)
        total += amount
        total_mitigation += mitigation
        total_net += net
        vat = str(e.get("counterparty_vat") or "")
        name = str(e.get("counterparty_name") or vat or "—")
        group = groups.get(vat) or {
            "group_key": "ungrouped", "group_name": "Χωρίς όμιλο"}
        sector = sectors.get(vat) or {
            "sector_key": "UNKNOWN", "sector_label": "Άγνωστος κλάδος"}
        ckey = vat or f"name:{name.casefold()}"
        row = by_company.setdefault(ckey, {
            "key": ckey, "vat": vat or None, "name": name,
            "total_eur": 0.0, "gross_eur": 0.0, "mitigation_eur": 0.0,
            "net_eur": 0.0, "count": 0,
            "group_key": group["group_key"],
            "group_name": group["group_name"],
            "sector_key": sector["sector_key"],
            "sector_label": sector["sector_label"],
        })
        row["total_eur"] = round(row["total_eur"] + amount, 2)
        row["gross_eur"] = round(row["gross_eur"] + amount, 2)
        row["mitigation_eur"] = round(row["mitigation_eur"] + mitigation, 2)
        row["net_eur"] = round(row["net_eur"] + net, 2)
        row["count"] += 1
        grow = by_group.setdefault(group["group_key"], {
            "key": group["group_key"], "name": group["group_name"],
            "total_eur": 0.0, "gross_eur": 0.0, "mitigation_eur": 0.0,
            "net_eur": 0.0, "count": 0, "companies": set()})
        grow["total_eur"] = round(grow["total_eur"] + amount, 2)
        grow["gross_eur"] = round(grow["gross_eur"] + amount, 2)
        grow["mitigation_eur"] = round(grow["mitigation_eur"] + mitigation, 2)
        grow["net_eur"] = round(grow["net_eur"] + net, 2)
        grow["count"] += 1
        grow["companies"].add(ckey)
        srow = by_sector.setdefault(sector["sector_key"], {
            "key": sector["sector_key"],
            "label": sector["sector_label"],
            "total_eur": 0.0, "gross_eur": 0.0, "mitigation_eur": 0.0,
            "net_eur": 0.0, "count": 0})
        srow["total_eur"] = round(srow["total_eur"] + amount, 2)
        srow["gross_eur"] = round(srow["gross_eur"] + amount, 2)
        srow["mitigation_eur"] = round(srow["mitigation_eur"] + mitigation, 2)
        srow["net_eur"] = round(srow["net_eur"] + net, 2)
        srow["count"] += 1
        etype = str(e.get("exposure_type") or "other")
        by_type[etype] = round(by_type.get(etype, 0.0) + amount, 2)

    company_rows = sorted(by_company.values(),
                          key=lambda r: -r["total_eur"])
    group_rows = sorted(by_group.values(), key=lambda r: -r["total_eur"])
    for row in group_rows:
        row["companies"] = len(row["companies"])
    sector_rows = sorted(by_sector.values(), key=lambda r: -r["total_eur"])

    shares = [r["net_eur"] / total_net
              for r in company_rows if total_net > 0]
    hhi = round(10000 * sum(s * s for s in shares), 1)

    def actual_for(scope_type: str, scope_key: str) -> float:
        if scope_type == "company":
            return round(sum(r["net_eur"] for r in company_rows
                             if r["vat"] == scope_key), 2)
        if scope_type == "group":
            return round(sum(r["net_eur"] for r in group_rows
                             if r["key"] == scope_key), 2)
        if scope_type == "sector":
            return round(sum(r["net_eur"] for r in sector_rows
                             if r["key"] == scope_key), 2)
        return 0.0

    limit_rows = []
    for limit in limits:
        actual = actual_for(limit["scope_type"], limit["scope_key"])
        cap = float(limit.get("limit_eur") or 0.0)
        util = round(100.0 * actual / cap, 1) if cap > 0 else None
        status = ("breach" if util is not None and util > 100 else
                  "warning" if util is not None
                  and util >= float(limit.get("warning_pct") or 80) else "ok")
        limit_rows.append({
            **limit,
            "actual_eur": actual,
            "utilization_pct": util,
            "headroom_eur": round(cap - actual, 2),
            "status": status,
        })
    limit_rows.sort(key=lambda r: -(r.get("utilization_pct") or 0))
    return {
        "summary": {
            "total_eur": round(total, 2),
            "gross_eur": round(total, 2),
            "mitigation_eur": round(total_mitigation, 2),
            "net_eur": round(total_net, 2),
            "exposures": len(exposures),
            "companies": len(company_rows),
            "groups": len(group_rows),
            "limits": len(limit_rows),
            "breaches": sum(1 for r in limit_rows
                            if r["status"] == "breach"),
            "warnings": sum(1 for r in limit_rows
                            if r["status"] == "warning"),
            "hhi": hhi,
        },
        "by_type": [{"key": k, "total_eur": v}
                    for k, v in sorted(by_type.items(),
                                       key=lambda x: -x[1])],
        "by_company": company_rows,
        "by_group": group_rows,
        "by_sector": sector_rows,
        "limits": limit_rows,
        "note": ("Exposure ledger + policy limits. Deterministic aggregation· "
                 "δεν είναι λογιστική ή πιστωτική απόφαση."),
    }


def _read_tabular(data: bytes, filename: str) -> list[list[Any]]:
    import csv
    import io

    fn = (filename or "").lower()
    if fn.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return [list(row) for row in wb.active.iter_rows(values_only=True)]
    text = data.decode("utf-8-sig", "replace")
    delim = ";" if text.count(";") > text.count(",") else ","
    return [list(row) for row in csv.reader(io.StringIO(text), delimiter=delim)]


def _col_index(headers: list[Any], aliases: tuple[str, ...]) -> int | None:
    from backend.utils.greek_text import normalize

    for idx, header in enumerate(headers):
        value = normalize(str(header or "")).lower()
        if any(alias in value for alias in aliases):
            return idx
    return None


def _cell(row: list[Any], idx: int | None) -> Any:
    return row[idx] if idx is not None and idx < len(row) else None


def _exposure_type(value: Any) -> str:
    from backend.utils.greek_text import normalize

    raw = normalize(str(value or "")).lower()
    mapping = {
        "public": "public_contract", "δημοσ": "public_contract",
        "συμβασ": "public_contract", "receivable": "trade_receivable",
        "απαιτησ": "trade_receivable", "surety": "surety",
        "εγγυησ": "surety", "loan": "loan", "δανει": "loan",
        "credit": "credit_line", "πιστω": "credit_line",
    }
    for needle, value_type in mapping.items():
        if needle in raw:
            return value_type
    return raw if raw in EXPOSURE_TYPES else "other"


def parse_exposure_file(data: bytes, filename: str) -> list[dict[str, Any]]:
    from backend.core.investsense.trade import parse_number

    rows = _read_tabular(data, filename)
    if not rows:
        raise ValueError("Κενό αρχείο.")
    headers = rows[0]
    vat_i = _col_index(headers, ("αφμ", "afm", "vat"))
    name_i = _col_index(headers, ("counterparty", "αντισυμβ", "επωνυμ",
                                  "πελατ", "name"))
    type_i = _col_index(headers, ("exposure_type", "type", "τυπος", "τύπος"))
    amount_i = _col_index(headers, ("amount", "ποσο", "ποσό", "balance",
                                    "υπολοιπ", "αξια", "αξία"))
    mitigation_i = _col_index(headers, ("mitigation", "collateral", "καλυψ",
                                        "κάλυψ"))
    asof_i = _col_index(headers, ("as_of", "as of", "ημερομ", "date"))
    source_i = _col_index(headers, ("source", "πηγη", "πηγή"))
    ref_i = _col_index(headers, ("reference", "αναφορ", "ref"))
    notes_i = _col_index(headers, ("notes", "σημειω", "σημείω"))
    if amount_i is None or (vat_i is None and name_i is None):
        raise ValueError("Χρειάζονται στήλες ΑΦΜ/Επωνυμία και Ποσό.")
    out = []
    for row in rows[1:]:
        amount = parse_number(_cell(row, amount_i))
        name = str(_cell(row, name_i) or "").strip()
        vat = str(_cell(row, vat_i) or "").strip()
        if amount is None or amount < 0 or (not name and not vat):
            continue
        out.append({
            "counterparty_vat": vat or None,
            "counterparty_name": name or None,
            "exposure_type": _exposure_type(_cell(row, type_i)),
            "amount_eur": amount,
            "mitigation_eur": parse_number(_cell(row, mitigation_i)) or 0,
            "as_of": str(_cell(row, asof_i) or date.today().isoformat())[:10],
            "source": str(_cell(row, source_i) or "import")[:80],
            "reference": str(_cell(row, ref_i) or "")[:160] or None,
            "notes": str(_cell(row, notes_i) or "")[:1000] or None,
        })
    if not out:
        raise ValueError("Δεν βρέθηκαν έγκυρες γραμμές με ποσό και ΑΦΜ/επωνυμία.")
    return out


def parse_limit_file(data: bytes, filename: str) -> list[dict[str, Any]]:
    from backend.core.investsense.trade import parse_number

    rows = _read_tabular(data, filename)
    if not rows:
        raise ValueError("Κενό αρχείο.")
    headers = rows[0]
    type_i = _col_index(headers, ("scope_type", "scope type", "τυπος", "τύπος"))
    key_i = _col_index(headers, ("scope_key", "scope key", "κλειδι", "key",
                                 "αφμ", "vat"))
    label_i = _col_index(headers, ("scope_label", "label", "ετικετ",
                                   "ονομα", "όνομα"))
    limit_i = _col_index(headers, ("limit_eur", "limit", "οριο", "όριο"))
    warn_i = _col_index(headers, ("warning", "προειδοπ"))
    if key_i is None or limit_i is None:
        raise ValueError("Χρειάζονται στήλες scope_key και limit_eur.")
    out = []
    for row in rows[1:]:
        key = str(_cell(row, key_i) or "").strip()
        limit = parse_number(_cell(row, limit_i))
        if not key or limit is None or limit <= 0:
            continue
        scope = str(_cell(row, type_i) or "company").strip().lower()
        if scope not in LIMIT_SCOPES:
            scope = "company"
        out.append({
            "scope_type": scope,
            "scope_key": key,
            "scope_label": str(_cell(row, label_i) or key)[:180],
            "limit_eur": limit,
            "warning_pct": parse_number(_cell(row, warn_i)) or 80,
        })
    if not out:
        raise ValueError("Δεν βρέθηκαν έγκυρα limits.")
    return out


async def import_exposures(db: Any, org_id: ObjectId,
                           rows: list[dict[str, Any]]) -> dict[str, Any]:
    imported = 0
    errors = []
    for idx, row in enumerate(rows):
        try:
            await add_exposure(db, org_id, row, upsert=True)
            imported += 1
        except ValueError as exc:
            errors.append({"row": idx + 1, "error": str(exc)})
    return {"imported": imported, "errors": errors, "total": len(rows)}


async def import_limits(db: Any, org_id: ObjectId,
                        rows: list[dict[str, Any]]) -> dict[str, Any]:
    imported = 0
    errors = []
    for idx, row in enumerate(rows):
        try:
            await add_limit(db, org_id, row)
            imported += 1
        except ValueError as exc:
            errors.append({"row": idx + 1, "error": str(exc)})
    return {"imported": imported, "errors": errors, "total": len(rows)}


async def import_trade_portfolio(db: Any, org_id: ObjectId,
                                 portfolio_id: str) -> dict[str, Any]:
    if not ObjectId.is_valid(portfolio_id):
        raise ValueError("invalid portfolio id")
    doc = await db["invest_trade_portfolios"].find_one(
        {"_id": ObjectId(portfolio_id), "org_id": org_id})
    if doc is None:
        raise ValueError("trade portfolio not found")
    imported = 0
    updated = 0
    today = date.today().isoformat()
    for buyer in doc.get("buyers") or []:
        amount = float(buyer.get("balance_eur") or 0.0)
        if amount <= 0:
            continue
        name = str(buyer.get("matched_name") or buyer.get("name") or "")[:180]
        vat = _vat(buyer.get("afm"))
        reference = f"trade:{portfolio_id}:{vat or name.casefold()}"[:160]
        existing = await db[EXPOSURES].find_one(
            {"org_id": org_id, "reference": reference,
             "$or": [{"valid_to": None}, {"valid_to": {"$exists": False}}]})
        if existing:
            await db[EXPOSURES].update_one(
                {"_id": existing["_id"], "org_id": org_id},
                {"$set": {
                    "counterparty_vat": vat,
                    "counterparty_name": name,
                    "exposure_type": "trade_receivable",
                    "amount_eur": round(amount, 2),
                    "as_of": today,
                    "source": "trade_portfolio",
                    "notes": f"Trade portfolio: {doc.get('label') or portfolio_id}",
                }})
            updated += 1
        else:
            await add_exposure(db, org_id, {
                "counterparty_vat": vat,
                "counterparty_name": name,
                "exposure_type": "trade_receivable",
                "amount_eur": amount,
                "as_of": today,
                "source": "trade_portfolio",
                "reference": reference,
                "notes": f"Trade portfolio: {doc.get('label') or portfolio_id}",
            })
            imported += 1
    return {"imported": imported, "updated": updated,
            "total_buyers": len(doc.get("buyers") or [])}


async def _public_exposure_map(db: Any, org_id: ObjectId,
                               groups: dict[str, dict[str, Any]],
                               sectors: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Diagnostic public-contract exposure for the org portfolio/group."""
    from backend.core.investsense.public_exposure import build_public_exposure

    rows = []
    seen = set()
    for coll in ("invest_portfolio_items", "group_entities"):
        async for item in db[coll].find(
                {"org_id": org_id}, {"vat": 1, "name": 1}).limit(200):
            vat = _vat(item.get("vat"))
            if not vat or vat in seen:
                continue
            seen.add(vat)
            exposure = await build_public_exposure(db, vat)
            if not exposure.get("available"):
                continue
            group = groups.get(vat) or {}
            sector = sectors.get(vat) or {}
            sector_key = sector.get("sector_key") or "UNKNOWN"
            sector_label = sector.get("sector_label") or "Άγνωστος κλάδος"
            cpvs = exposure.get("top_cpv_families") or []
            if sector_key == "UNKNOWN" and cpvs:
                sector_key = "cpv:" + str(cpvs[0].get("cpv") or "")
                sector_label = "CPV " + str(cpvs[0].get("cpv") or "")
            rows.append({
                "vat": vat,
                "name": item.get("name") or vat,
                "group": group.get("group_name") or "Άγνωστο group",
                "sector_key": sector_key,
                "sector_label": sector_label,
                "contracts": exposure.get("contracts") or 0,
                "value_eur": exposure.get("value_eur") or 0,
                "authorities": exposure.get("authorities") or 0,
                "concentration": exposure.get("concentration") or {},
            })
    cells: dict[tuple[str, str], float] = {}
    for row in rows:
        key = (row["group"], row["sector_key"])
        cells[key] = cells.get(key, 0) + float(row["value_eur"] or 0)
    sectors_out = []
    labels = {row["sector_key"]: row["sector_label"] for row in rows}
    for key in sorted({row["sector_key"] for row in rows}):
        sectors_out.append({"key": key, "label": labels[key]})
    groups_out = sorted({row["group"] for row in rows})
    heatmap = {"sectors": sectors_out, "rows": [
        {"group": g, "values": {s["key"]: round(cells.get((g, s["key"]), 0), 2)
                                for s in sectors_out}}
        for g in groups_out]}
    return {
        "rows": rows,
        "total_eur": round(sum(float(r["value_eur"] or 0) for r in rows), 2),
        "heatmap": heatmap,
    }


async def overview(db: Any, org_id: ObjectId,
                   *, as_of: str | None = None) -> dict[str, Any]:
    exposures = await list_exposures(db, org_id, as_of=as_of)
    limits = await list_limits(db, org_id)
    vats = sorted({e["counterparty_vat"] for e in exposures
                   if e.get("counterparty_vat")})
    groups = await _group_map(db, org_id)
    sectors = await _sector_map(db, vats)
    out = aggregate(exposures, limits, groups, sectors)
    out["exposures"] = exposures
    out["as_of"] = str(as_of or date.today().isoformat())[:10]
    out["snapshot"] = "as_of" if as_of else "current"
    try:
        public = await _public_exposure_map(db, org_id, groups, sectors)
        out["public_exposure"] = public
    except Exception:  # noqa: BLE001 ? diagnostic add-on cannot break ledger
        out["public_exposure"] = {"rows": [], "total_eur": 0,
                                  "heatmap": {"sectors": [], "rows": []}}
    return out


__all__ = [
    "EXPOSURES", "EXPOSURE_TYPES", "LIMITS", "LIMIT_SCOPES", "add_exposure",
    "add_limit", "aggregate", "delete_exposure", "delete_limit",
    "import_exposures", "import_limits", "import_trade_portfolio",
    "list_exposures", "list_limits", "overview", "parse_exposure_file",
    "parse_limit_file",
]
