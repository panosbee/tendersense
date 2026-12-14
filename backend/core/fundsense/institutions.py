"""FundSense F9 — Institution Twin & Πίνακας ΕΛΚΕ (χωρίς roles/χρήστες).

Απόφαση χρήστη (2/10): το ίδρυμα είναι **διοικητικό εργαλείο εύρεσης
χρημάτων** — ένας λογαριασμός ιδρύματος (ο ΕΛΚΕ), όχι πλατφόρμα ερευνητών.
Ο «υπεύθυνος» είναι ελεύθερο κείμενο στο έργο, όχι λογαριασμός.

Deterministic-first: ταιριάσματα προσκλήσεων με τα keywords των τμημάτων
(φράσεις, με accent-fold), με κατώφλι για αποφυγή θορύβου και abstention.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

INSTITUTIONS = "fs_institutions"
# Κατώφλι: ≥2 hits σημαίνει «σχετική»· 1 hit = «αδύναμο» (δεν προβάλλεται).
MIN_HITS = 2


class InstitutionUpsert(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    vat: str | None = Field(default=None, max_length=20)
    country: str = Field(default="GR", max_length=2)
    pic: str | None = Field(default=None, max_length=20)
    departments: list[dict[str, Any]] = Field(default_factory=list,
                                              max_length=60)


def _fold(text: Any) -> str:
    import unicodedata

    s = " ".join(str(text or "").split()).casefold()
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return "".join(ch for ch in s if ch.isalnum() or ch == " ")


def _all_keywords(institution: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for dep in institution.get("departments") or []:
        if isinstance(dep, dict):
            for kw in dep.get("keywords") or []:
                folded = _fold(kw)
                if folded:
                    out.append(folded)
    return sorted(set(out))


def _keyword_hit(kw: str, hay: str, hay_ns: str | None = None) -> bool:
    """Σύντομα keywords (≤4 χάρ.) με word-boundary — το «ai» να μην πιάνει
    το «rail». Για μεγαλύτερα: substring· αν το kw έχει κενά, δοκιμάζουμε
    και τη συμπτυγμένη μορφή («cyber security» ↔ «cybersecurity»)."""
    if len(kw) <= 4:
        import re

        return re.search(
            rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", hay) is not None
    if kw in hay:
        return True
    kw_ns = kw.replace(" ", "")
    if kw_ns == kw:
        return False
    if hay_ns is None:
        hay_ns = hay.replace(" ", "")
    return kw_ns in hay_ns


def match_calls_for_institution(
    institution: dict[str, Any], call_docs: list[dict[str, Any]],
    *, limit: int = 30,
) -> dict[str, Any]:
    """Ταιριάσματα: hit count από keywords τμημάτων στο normalized κείμενο."""
    keywords = _all_keywords(institution)
    if not keywords:
        return {"calls": [], "weak": 0, "method": "no_keywords"}

    today = datetime.now(timezone.utc).date()
    scored: list[dict[str, Any]] = []
    weak = 0
    for doc in call_docs:
        hay = _fold(" ".join(str(x) for x in (
            doc.get("title"), doc.get("program"), doc.get("topic")) if x))
        hits = [kw for kw in keywords if _keyword_hit(kw, hay)]
        if not hits:
            continue
        if len(hits) < MIN_HITS:
            weak += 1
            continue
        deadline = doc.get("deadline")
        days_left = None
        if isinstance(deadline, datetime):
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            days_left = (deadline.date() - today).days
        scored.append({
            "source_id": doc.get("source_id"),
            "source": doc.get("source"),
            "title": doc.get("title"),
            "program": doc.get("program"),
            "url": doc.get("source_url"),
            "budget_eur": doc.get("budget_eur"),
            "call_status": doc.get("call_status"),
            "deadline": deadline.date().isoformat()
            if isinstance(deadline, datetime) else None,
            "days_left": days_left,
            "matched_keywords": hits[:6],
            "match_score": len(hits),
        })
    scored.sort(key=lambda r: (
        0 if r["days_left"] is not None and r["days_left"] >= 0 else 1,
        r["days_left"] if r["days_left"] is not None else 10**6,
    ))
    return {"calls": scored[:limit], "weak": weak, "method": "keywords"}


def build_dashboard(
    institution: dict[str, Any] | None,
    call_docs: list[dict[str, Any]],
    projects: list[dict[str, Any]],
    *,
    lang: str = "el",
) -> dict[str, Any]:
    matched = match_calls_for_institution(institution or {}, call_docs) \
        if institution else {"calls": [], "weak": 0, "method": "no_institution"}

    closing = [c for c in matched["calls"]
               if c.get("days_left") is not None and 0 <= c["days_left"] <= 14]

    pipeline: dict[str, int] = {}
    project_rows = []
    for proj in projects:
        status = str(proj.get("status") or "idea")
        pipeline[status] = pipeline.get(status, 0) + 1
        project_rows.append({
            "id": str(proj.get("_id")),
            "title": proj.get("title"),
            "owner_name": proj.get("owner_name"),
            "status": status,
            "updated_at": proj["updated_at"].isoformat()
            if proj.get("updated_at") else None,
        })

    methodology = (
        "Ο Πίνακας συνδυάζει τα keywords των τμημάτων του ιδρύματος με τις "
        "ανοιχτές/επικείμενες προσκλήσεις (deterministic, κατώφλι 2 hits — "
        "1 hit δεν προβάλλεται ως σχετικό)."
        if lang != "en" else
        "The board matches department keywords against open/forthcoming calls "
        "(deterministic, threshold of 2 hits — single hits are not shown as "
        "relevant)."
    )
    return {
        "has_institution": bool(institution),
        "institution": {
            "name": (institution or {}).get("name"),
            "vat": (institution or {}).get("vat"),
            "country": (institution or {}).get("country"),
            "departments": (institution or {}).get("departments") or [],
        },
        "closing_soon": closing,
        "relevant_calls": matched["calls"],
        "weak_hits": matched["weak"],
        "projects": project_rows,
        "pipeline": pipeline,
        "stats": {
            "relevant_calls": len(matched["calls"]),
            "closing_soon": len(closing),
            "projects_active": len([p for p in project_rows
                                    if p["status"] not in ("awarded",
                                                           "rejected")]),
            "submitted": pipeline.get("submitted", 0),
            "awarded": pipeline.get("awarded", 0),
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "methodology": methodology,
    }


async def get_institution(db: Any, user_id: Any) -> dict[str, Any] | None:
    return await db[INSTITUTIONS].find_one({"user_id": user_id})


async def upsert_institution(
    db: Any, user_id: Any, payload: InstitutionUpsert,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    doc = {"user_id": user_id, **payload.model_dump(), "updated_at": now}
    await db[INSTITUTIONS].update_one(
        {"user_id": user_id},
        {"$set": doc, "$setOnInsert": {"created_at": now}},
        upsert=True)
    return await db[INSTITUTIONS].find_one({"user_id": user_id})


async def load_dashboard(
    db: Any, user_id: Any, *, lang: str = "el",
) -> dict[str, Any]:
    institution = await get_institution(db, user_id)
    call_docs = [d async for d in db["fs_opportunities"].find(
        {"call_status": {"$in": ["open", "forecast"]}},
        {"source_id": 1, "source": 1, "title": 1, "program": 1, "topic": 1,
         "source_url": 1, "budget_eur": 1, "call_status": 1,
         "deadline": 1}).limit(1000)]
    projects = [d async for d in db["fs_project_twins"].find(
        {"user_id": user_id, "status": {"$ne": "archived"}})
        .sort("updated_at", -1).limit(100)]
    return build_dashboard(institution, call_docs, projects, lang=lang)
