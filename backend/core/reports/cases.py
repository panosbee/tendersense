"""Unified case aggregation for CPV category reports.

One case is one real opportunity. Sources are attached to the case; values
below the category threshold are excluded, missing values go to a separate
"no value" bucket. Nothing is invented.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

SOURCE_LABELS = {
    "isupplies": "iSupplies",
    "eshdis": "ΕΣΗΔΗΣ",
    "kimdis": "ΚΗΜΔΗΣ",
    "diavgeia": "Διαύγεια",
    "ted": "TED",
    "espa": "ΕΣΠΑ",
    "elidek": "ΕΛΙΔΕΚ",
    "eu": "EU",
}


def _digits(value: Any) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _as_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            raw = value.replace("Z", "+00:00")
            if re.match(r"^\d{4}-\d{2}-\d{2}\+\d{2}:\d{2}$", raw):
                raw = raw[:10]
            parsed = datetime.fromisoformat(raw)
            return parsed if parsed.tzinfo else parsed.replace(
                tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _iso(value: Any) -> str | None:
    parsed = _as_dt(value)
    return parsed.isoformat() if parsed else None


def _cpv_match(codes: Any, prefixes: list[str]) -> bool:
    values = codes if isinstance(codes, list) else [codes]
    return any(
        _digits(code).startswith(prefix)
        for code in values for prefix in prefixes if code
    )


def _cpv_query(prefixes: list[str]) -> dict[str, Any]:
    return {"$or": [
        {"cpv_codes": {"$regex": f"^{re.escape(prefix)}"}}
        for prefix in prefixes
    ]}


def _and(*parts: dict[str, Any]) -> dict[str, Any]:
    return {"$and": [p for p in parts if p]}


def _value_bucket(value: Any, minimum: float) -> tuple[float | None, str]:
    try:
        amount = float(value) if value is not None else None
    except (TypeError, ValueError):
        amount = None
    if amount is None:
        return None, "no_value"
    if amount < minimum:
        return amount, "excluded"
    return amount, "included"


def _is_new(value: Any, days: int = 7) -> bool:
    dt = _as_dt(value)
    if not dt:
        return False
    return dt >= datetime.now(timezone.utc) - timedelta(days=days)


def _tender_case(doc: dict[str, Any]) -> dict[str, Any]:
    source = str(doc.get("source") or "")
    source_id = str(doc.get("source_id") or "")
    extra = doc.get("extra_metadata") or {}
    ted_id = str(extra.get("ted_publication_number") or "")
    return {
        "id": f"tender:{source}:{source_id}",
        "tender_id": str(doc.get("_id") or ""),
        "kind": "tender",
        "title": doc.get("title") or "",
        "authority": doc.get("authority_name") or "",
        "region": doc.get("region") or extra.get("region") or "",
        "value_eur": doc.get("estimated_value_eur"),
        "deadline": _iso(doc.get("deadline")),
        "published_at": _iso(doc.get("published_at") or doc.get("created_at")),
        "cpv_codes": doc.get("cpv_codes") or [],
        "status": doc.get("status") or "",
        "url": doc.get("url") or "",
        "source": source,
        "source_id": source_id,
        "source_label": SOURCE_LABELS.get(source, source or "Πηγή"),
        "linked_ted_publication": ted_id or None,
        "is_new": _is_new(doc.get("published_at") or doc.get("created_at")),
    }


def _ted_case(doc: dict[str, Any]) -> dict[str, Any]:
    pub = str(doc.get("publication_number") or "")
    return {
        "id": f"ted:{pub}",
        "kind": "ted",
        "title": doc.get("title") or "",
        "authority": doc.get("buyer_name") or "",
        "region": doc.get("buyer_city") or "Ελλάδα",
        "value_eur": doc.get("amount_eur"),
        "deadline": None,
        "published_at": _iso(doc.get("publication_date")
                             or doc.get("fetched_at")),
        "cpv_codes": doc.get("cpv_codes") or [],
        "status": "TED",
        "url": doc.get("html_url") or "",
        "source": "ted",
        "source_id": pub,
        "source_label": "TED",
        "linked_ted_publication": pub or None,
        "is_new": _is_new(doc.get("publication_date")
                          or doc.get("fetched_at")),
    }


def _call_case(doc: dict[str, Any], *, source: str) -> dict[str, Any]:
    title = doc.get("title") or doc.get("subject") or ""
    source_id = str(doc.get("source_id") or doc.get("ada") or doc.get("_id"))
    return {
        "id": f"call:{source}:{source_id}",
        "kind": "call",
        "title": title,
        "authority": (doc.get("organization")
                      or doc.get("program") or ""),
        "region": doc.get("region") or "Ελλάδα",
        "value_eur": doc.get("budget_eur") or doc.get("amount_eur"),
        "deadline": _iso(doc.get("deadline") or doc.get("issue_date")),
        "published_at": _iso(doc.get("opens_at") or doc.get("issue_date")
                             or doc.get("first_seen")),
        "cpv_codes": doc.get("cpv_codes") or [],
        "status": doc.get("call_status") or doc.get("call_type") or "",
        "url": doc.get("source_url") or doc.get("url") or "",
        "source": source,
        "source_id": source_id,
        "source_label": SOURCE_LABELS.get(source, source or "Πρόσκληση"),
        "is_new": _is_new(doc.get("opens_at") or doc.get("issue_date")
                          or doc.get("first_seen")),
    }


def _keywords_match(text: str, keywords: list[str]) -> list[str]:
    folded = text.casefold()
    return [k for k in keywords if k and k.casefold() in folded]


def _text_cpvs(text: str) -> list[str]:
    found = re.findall(r"\b\d{8}(?:-\d)?\b", text or "")
    out: list[str] = []
    for code in found:
        digits = _digits(code)[:8]
        if digits and digits not in out:
            out.append(digits)
    return out


_GREEK_DAYS = {
    "πέντε": 5,
    "δεκαπέντε": 15,
    "δέκα": 10,
    "είκοσι": 20,
    "τριάντα": 30,
    "σαράντα": 40,
}


def _consultation_deadline(text: str, published: datetime | None) -> str | None:
    if published is None:
        return None
    match = re.search(
        r"(?:(\d{1,3})|(πέντε|δεκαπέντε|δέκα|είκοσι|τριάντα|σαράντα))"
        r"\s*(?:\([^)]*\)\s*)?"
        r"(?:ημερολογιακ\w*|εργάσιμ\w*)?\s*ημ[έε]ρ",
        text or "", re.IGNORECASE)
    if not match:
        return None
    if match.group(1):
        days = int(match.group(1))
    else:
        days = _GREEK_DAYS.get(match.group(2).casefold(), 0)
    if not days:
        return None
    try:
        return (published + timedelta(days=days)).isoformat()
    except ValueError:
        return None


def _consultation_amount(text: str) -> float | None:
    try:
        from backend.core.fundsense.bridge import extract_amount_from_text

        return extract_amount_from_text(text)
    except Exception:  # noqa: BLE001
        return None


def _deliberation_case(doc: dict[str, Any]) -> dict[str, Any]:
    text = f"{doc.get('title') or ''}\n{doc.get('description') or ''}"
    pub = _as_dt(doc.get("pub_date"))
    return {
        "id": f"deliberation:{doc.get('guid') or doc.get('_id')}",
        "kind": "deliberation",
        "title": doc.get("title") or "",
        "authority": doc.get("authority") or "",
        "region": "Ελλάδα",
        "value_eur": _consultation_amount(text),
        "deadline": _consultation_deadline(text, pub),
        "published_at": _iso(pub),
        "cpv_codes": _text_cpvs(text),
        "status": "Διαβούλευση",
        "url": doc.get("url") or "",
        "source": "deliberation",
        "source_id": str(doc.get("guid") or doc.get("_id") or ""),
        "source_label": "Διαβούλευση",
        "is_new": _is_new(pub),
    }


def _dedupe(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        key = (
            str(item.get("title") or "").strip().casefold(),
            str(item.get("authority") or "").strip().casefold(),
            str(item.get("value_eur") if item.get("value_eur") is not None else ""),
            str(item.get("deadline") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _partition(items: list[dict[str, Any]], minimum: float) -> dict[str, Any]:
    items = _dedupe(items)
    with_value = []
    no_value = []
    for item in items:
        amount, bucket = _value_bucket(item.get("value_eur"), minimum)
        if bucket == "excluded":
            continue
        item["value_eur"] = amount
        if bucket == "no_value":
            no_value.append(item)
        else:
            with_value.append(item)
    with_value.sort(key=lambda row: row.get("deadline") or "9999")
    no_value.sort(key=lambda row: row.get("title") or "")
    return {"with_value": with_value, "no_value": no_value}


async def aggregate_category(
    db: Any, profile: dict[str, Any], *,
    limit: int = 1000, now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    prefixes = [
        _digits(c) for c in (profile.get("cpv_prefixes") or []) if _digits(c)
    ]
    minimum = float(profile.get("min_value_eur") or 100000)
    recent_days = int(profile.get("recent_days") or 30)
    since = now - timedelta(days=recent_days) if recent_days > 0 else None
    keywords = [str(k).strip() for k in (profile.get("keywords") or [])
                if str(k).strip()]
    sections: dict[str, Any] = {}

    # National tenders (active, CPV match, no value filter here).
    tenders: list[dict[str, Any]] = []
    if profile.get("include_tenders", True) and prefixes:
        query = _and({"status": "active"}, _cpv_query(prefixes))
        rows = await db["tenders"].find(
            query,
            {"title": 1, "authority_name": 1, "estimated_value_eur": 1,
             "deadline": 1, "published_at": 1, "created_at": 1,
             "cpv_codes": 1, "status": 1, "url": 1, "source": 1,
             "source_id": 1, "extra_metadata": 1},
        ).limit(limit).to_list(limit)
        tenders = [_tender_case(row) for row in rows
                   if _cpv_match(row.get("cpv_codes"), prefixes)]
        if since is not None:
            tenders = [row for row in tenders
                       if _as_dt(row.get("published_at")) is not None
                       and _as_dt(row["published_at"]) >= since]
        if not profile.get("include_expired", False):
            tenders = [row for row in tenders
                       if not row.get("deadline")
                       or _as_dt(row["deadline"]) >= now]
    sections["tenders"] = _partition(tenders, minimum)

    # Greek TED notices (no value filter here; missing value -> no-value).
    ted: list[dict[str, Any]] = []
    if profile.get("include_ted", True) and prefixes:
        query = _and(
            {"country": {"$in": ["GRC", "GR", "EL"]}},
            _cpv_query(prefixes),
        )
        rows = await db["ted_notices"].find(
            query,
            {"publication_number": 1, "title": 1, "buyer_name": 1,
             "amount_eur": 1, "cpv_codes": 1, "publication_date": 1,
             "fetched_at": 1, "html_url": 1},
        ).limit(limit).to_list(limit)
        ted = [_ted_case(row) for row in rows
               if _cpv_match(row.get("cpv_codes"), prefixes)]
        if since is not None:
            ted = [row for row in ted
                   if _as_dt(row.get("published_at")) is not None
                   and _as_dt(row["published_at"]) >= since]
    sections["ted"] = _partition(ted, minimum)

    # Public consultations (ΕΣΗΔΗΣ): CPV is parsed from the notice text;
    # amount is parsed from the notice text and the duration gives the deadline.
    deliberations: list[dict[str, Any]] = []
    if profile.get("include_deliberations", True):
        rows = await db["deliberations"].find(
            {},
            {"guid": 1, "title": 1, "description": 1, "url": 1,
             "authority": 1, "pub_date": 1, "created_at": 1},
        ).limit(max(limit, 2000)).to_list(max(limit, 2000))
        for row in rows:
            item = _deliberation_case(row)
            if not _cpv_match(item.get("cpv_codes"), prefixes):
                continue
            if since is not None:
                published = _as_dt(item.get("published_at"))
                if published is None or published < since:
                    continue
            deliberations.append(item)
    sections["deliberations"] = _partition(deliberations, minimum)

    # Cross-reference TED to a national tender when the tender has the TED id.
    ted_to_tender: dict[str, str] = {}
    for row in sections["tenders"]["with_value"] + sections["tenders"]["no_value"]:
        pub = row.get("linked_ted_publication")
        if pub:
            ted_to_tender[str(pub)] = row["id"]
    for row in sections["ted"]["with_value"] + sections["ted"]["no_value"]:
        linked = ted_to_tender.get(str(row.get("source_id") or ""))
        if linked:
            row["linked_case_id"] = linked

    counts = {
        "tenders": len(sections["tenders"]["with_value"]),
        "ted": len(sections["ted"]["with_value"]),
        "deliberations": len(sections["deliberations"]["with_value"]),
        "no_value": sum(
            len(sections[key]["no_value"])
            for key in ("tenders", "ted", "deliberations")
        ),
    }
    return {
        "profile": {
            "id": str(profile.get("_id") or ""),
            "name": profile.get("name") or "",
            "cpv_prefixes": profile.get("cpv_prefixes") or [],
            "keywords": keywords,
            "min_value_eur": minimum,
            "recent_days": recent_days,
        },
        "generated_at": now.isoformat(),
        "counts": counts,
        "sections": sections,
    }


__all__ = ["aggregate_category"]
