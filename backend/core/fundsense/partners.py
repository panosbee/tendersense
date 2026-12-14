"""FundSense — Συνεργασίες (Partner finder v1).

Ταιριάζει keywords χρήστη/ιδρύματος με χρηματοδοτημένα έργα CORDIS και
συγκεντρώνει **πραγματικά ονόματα συμμετεχόντων** από τη σελίδα κάθε έργου
(SSR markup — deterministic parser στο sources/cordis.py).

Enrichment on demand: για τα top ταιριάσματα που δεν έχουν λίστα
συμμετεχόντων, κατεβάζουμε τη σελίδα μία φορά και την cache-άρουμε στο
fs_funded_projects. Καμία επινόηση ονομάτων· μόνο ό,τι λέει η πηγή.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

FUNDED = "fs_funded_projects"
# 1 hit αρκεί για συμπερίληψη — η κατάταξη γίνεται κατά πλήθος hits.
# (Το «2 hits» απαιτούσε να συνυπάρχουν ΟΛΑ τα keywords στο ίδιο έργο και
# άδειαζε τα αποτελέσματα για σύνθετες αναζητήσεις, π.χ. ML + cybersecurity.)
MIN_HITS = 1
MAX_NEW_ENRICH_PER_CALL = 6
ENRICH_RETRY_HOURS = 24


def _fold(text: Any) -> str:
    from backend.core.fundsense.institutions import _fold as fold

    return fold(text)


def _keyword_hit(kw: str, hay: str, hay_ns: str | None = None) -> bool:
    from backend.core.fundsense.institutions import _keyword_hit as hit

    return hit(kw, hay, hay_ns)


def _project_hay(doc: dict[str, Any]) -> str:
    return _fold(" ".join(str(x) for x in (
        doc.get("title"), doc.get("acronym"), doc.get("summary"),
        " ".join(doc.get("keywords") or [])) if x))


def matched_projects(
    keywords: list[str], docs: list[dict[str, Any]], *, limit: int = 12,
) -> tuple[list[dict[str, Any]], int]:
    folded = sorted({_fold(k) for k in keywords if _fold(k)})
    scored: list[tuple[int, dict[str, Any]]] = []
    weak = 0
    for doc in docs:
        hay = _project_hay(doc)
        hay_ns = hay.replace(" ", "")
        hits = [kw for kw in folded if _keyword_hit(kw, hay, hay_ns)]
        if not hits:
            continue
        if len(hits) < 2:
            weak += 1
        scored.append((len(hits), doc))
    scored.sort(key=lambda x: (-x[0], str(x[1].get("start_date") or "")))
    return [doc for _score, doc in scored[:limit]], weak


def needs_live_search(
    keywords: list[str], docs: list[dict[str, Any]],
    *, min_matched: int = 6, max_projects: int = 12,
) -> bool:
    """Αν το τοπικό corpus δεν επαρκεί, ψάξε live στη CORDIS.

    Deterministic κανόνας (καθαρή συνάρτηση — testable): ενεργοποιείται
    όταν (α) τα ταιριάσματα είναι λιγότερα από `min_matched`, ή (β) κάποιο
    keyword δεν εμφανίζεται σε ΚΑΝΕΝΑ ταιριασμένο έργο («cyber security»
    έξω από τα 400 newest δεν θα υπήρχε ποτέ).
    """
    matched, _weak = matched_projects(keywords, docs, limit=max_projects)
    if len(matched) < min(min_matched, max_projects):
        return True
    folded = sorted({_fold(k) for k in keywords if _fold(k)})
    covered: set[str] = set()
    for doc in matched:
        hay = _project_hay(doc)
        hay_ns = hay.replace(" ", "")
        for kw in folded:
            if kw not in covered and _keyword_hit(kw, hay, hay_ns):
                covered.add(kw)
    return len(covered) < len(folded)


def _needs_enrichment(doc: dict[str, Any], now: datetime) -> bool:
    if doc.get("participants_enriched_at"):
        return False
    attempt = doc.get("participants_enrich_attempt_at")
    if isinstance(attempt, datetime):
        if attempt.tzinfo is None:
            attempt = attempt.replace(tzinfo=timezone.utc)
        if now - attempt < timedelta(hours=ENRICH_RETRY_HOURS):
            return False
    return True


async def enrich_missing(
    db: Any, docs: list[dict[str, Any]],
    *, budget: int = MAX_NEW_ENRICH_PER_CALL,
) -> dict[str, int]:
    from backend.core.fundsense.sources.cordis import fetch_participants

    now = datetime.now(timezone.utc)
    enriched = failed = 0
    for doc in docs:
        if enriched >= budget:
            break
        if not _needs_enrichment(doc, now):
            continue
        try:
            participants = await fetch_participants(str(doc.get("source_id")))
            coordinator = next(
                (p["name"] for p in participants
                 if p.get("role") == "coordinator"), None)
            await db[FUNDED].update_one(
                {"_id": doc["_id"]},
                {"$set": {
                    "participants": participants,
                    "coordinator_name": coordinator,
                    "participants_enriched_at": now,
                    "updated_at": now,
                }})
            doc["participants"] = participants
            doc["coordinator_name"] = coordinator
            doc["participants_enriched_at"] = now
            enriched += 1
        except Exception:  # noqa: BLE001 — ποτέ δεν σπάει τη ροή
            await db[FUNDED].update_one(
                {"_id": doc["_id"]},
                {"$set": {"participants_enrich_attempt_at": now}})
            failed += 1
    return {"enriched": enriched, "failed": failed}


def aggregate_partners(
    matched_docs: list[dict[str, Any]], *,
    own_name: str | None = None, limit: int = 20,
) -> list[dict[str, Any]]:
    own_fold = _fold(own_name) if own_name else None
    partners: dict[tuple[str, str], dict[str, Any]] = {}
    for doc in matched_docs:
        for p in doc.get("participants") or []:
            name = str(p.get("name") or "").strip()
            if not name:
                continue
            name_fold = _fold(name)
            if own_fold and (name_fold == own_fold or own_fold in name_fold):
                continue
            key = (name_fold, str(p.get("country") or ""))
            entry = partners.setdefault(key, {
                "name": name,
                "country": p.get("country"),
                "projects_count": 0,
                "coordinator_count": 0,
                "total_ec_eur": 0.0,
                "projects": [],
            })
            entry["projects_count"] += 1
            if p.get("role") == "coordinator":
                entry["coordinator_count"] += 1
            try:
                entry["total_ec_eur"] += float(
                    p.get("ec_contribution_eur") or 0)
            except (TypeError, ValueError):
                pass
            entry["projects"].append({
                "source_id": doc.get("source_id"),
                "acronym": doc.get("acronym"),
                "title": doc.get("title"),
                "url": doc.get("source_url"),
            })
    rows = list(partners.values())
    for row in rows:
        row["total_ec_eur"] = round(row["total_ec_eur"], 2)
    rows.sort(key=lambda r: (-r["coordinator_count"], -r["projects_count"],
                             -r["total_ec_eur"], r["name"]))
    return rows[:limit]


async def find_partners(
    db: Any, keywords: list[str], *, own_name: str | None = None,
    limit: int = 20, max_projects: int = 12, lang: str = "el",
) -> dict[str, Any]:
    methodology = (
        "Οι συνεργασίες προέρχονται από **πραγματικές συμμετοχές** σε "
        "χρηματοδοτημένα έργα CORDIS: τα keywords σας ταιριάζονται με τίτλους/"
        "σύνοψη/λέξεις-κλειδιά έργων (deterministic — ένα hit αρκεί, η "
        "κατάταξη γίνεται κατά πλήθος hits) και η λίστα εταίρων εξάγεται από "
        "τη σελίδα κάθε έργου (όνομα/χώρα/PIC/ρόλος). Αν κάποιο keyword "
        "απουσιάζει από το τοπικό σύνολο, γίνεται live αναζήτηση στη CORDIS "
        "με τα ίδια keywords."
        if lang != "en" else
        "Partners come from **real participations** in EU-funded CORDIS "
        "projects: your keywords are matched against project titles/"
        "summary/keywords (deterministic — one hit suffices, ranked by hit "
        "count) and the partner list is extracted from each project page "
        "(name/country/PIC/role). If a keyword is missing from the local "
        "set, CORDIS is searched live with the same keywords."
    )
    folded_keywords = [k.strip() for k in keywords if k and k.strip()]
    if not folded_keywords:
        return {"partners": [], "stats": {"projects_matched": 0,
                                          "projects_with_participants": 0,
                                          "weak": 0, "live_ingested": 0},
                "methodology": methodology, "method": "no_keywords"}

    projection = {
        "source_id": 1, "title": 1, "acronym": 1, "summary": 1,
        "keywords": 1, "source_url": 1, "start_date": 1,
        "ec_contribution_eur": 1, "participants": 1,
        "participants_enriched_at": 1, "participants_enrich_attempt_at": 1,
    }
    docs = [d async for d in db[FUNDED].find(
        {"source": "cordis"}, projection).limit(2500)]
    matched, weak = matched_projects(folded_keywords, docs,
                                     limit=max_projects)

    live_ingested = 0
    if needs_live_search(folded_keywords, docs, max_projects=max_projects):
        from backend.core.fundsense.sources import cordis as cordis_source
        from backend.core.fundsense.sources import store as fs_store

        try:
            fresh = await cordis_source.search_projects(folded_keywords)
        except Exception:  # noqa: BLE001 — ποτέ δεν σπάει τη ροή
            fresh = []
        if fresh:
            try:
                await fs_store.upsert_documents(
                    db, fs_store.FUNDED_PROJECTS, cordis_source.SOURCE, fresh)
            except Exception:  # noqa: BLE001
                pass
            live_ingested = len(fresh)
            docs = [d async for d in db[FUNDED].find(
                {"source": "cordis"}, projection).limit(2500)]
            matched, weak = matched_projects(folded_keywords, docs,
                                             limit=max_projects)

    enrich_stats = await enrich_missing(db, matched)
    partners = aggregate_partners(matched, own_name=own_name, limit=limit)
    with_participants = sum(1 for d in matched
                            if d.get("participants_enriched_at"))
    return {
        "partners": partners,
        "stats": {
            "projects_matched": len(matched),
            "projects_with_participants": with_participants,
            "weak": weak,
            "live_ingested": live_ingested,
            **enrich_stats,
        },
        "methodology": methodology,
        "method": "keywords",
    }
