"""FundSense F7 — Project Twins (ιδέα/έργο vs πρόσκληση).

Deterministic-first (blueprint Phase 2): readiness checklist + sector-based
fit + «επόμενες ενέργειες». Καμία ψευδής βεβαιότητα: abstention όπου λείπει
σήμα· τα subjective scores ΔΕΝ υπάρχουν (ανθρώπινη κρίση για τα υπόλοιπα).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

PROJECTS = "fs_project_twins"

ProjectStatus = Literal["idea", "matching", "drafting", "submitted",
                        "awarded", "rejected", "archived"]


class ProjectTwinCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    summary: str | None = Field(default=None, max_length=4000)
    sectors: list[str] = Field(default_factory=list, max_length=12)
    research_fields: list[str] = Field(default_factory=list, max_length=12)
    trl: int | None = Field(default=None, ge=1, le=9)
    duration_months: int | None = Field(default=None, ge=1, le=120)
    region: str | None = Field(default=None, max_length=80)
    budget_eur: float | None = Field(default=None, ge=0)
    consortium: list[dict[str, Any]] = Field(default_factory=list,
                                             max_length=20)
    keywords: list[str] = Field(default_factory=list, max_length=20)
    owner_name: str | None = Field(default=None, max_length=120)
    status: ProjectStatus = "idea"


class ProjectTwinPatch(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    summary: str | None = Field(default=None, max_length=4000)
    sectors: list[str] | None = Field(default=None, max_length=12)
    research_fields: list[str] | None = Field(default=None, max_length=12)
    trl: int | None = Field(default=None, ge=1, le=9)
    duration_months: int | None = Field(default=None, ge=1, le=120)
    region: str | None = Field(default=None, max_length=80)
    budget_eur: float | None = Field(default=None, ge=0)
    consortium: list[dict[str, Any]] | None = Field(default=None,
                                                    max_length=20)
    keywords: list[str] | None = Field(default=None, max_length=20)
    owner_name: str | None = Field(default=None, max_length=120)
    status: ProjectStatus | None = None


_T = {
    "el": {
        "sectors_label": "Κλάδοι/θεματική",
        "sectors_action": "Δήλωσε κλάδους ή γράψε περιγραφή με σαφή θεματική.",
        "trl_label": "TRL (τεχνολογική ετοιμότητα)",
        "trl_action": "Δήλωσε TRL 1-9 — πολλές προσκλήσεις το απαιτούν.",
        "budget_label": "Ενδεικτικός προϋπολογισμός",
        "budget_action": "Όρισε ενδεικτικό budget — χρειάζεται για το funding rate.",
        "consortium_label": "Κοινοπραξία ≥3 οντοτήτων από 3 χώρες",
        "consortium_action": (
            "Πρόσθεσε εταίρους: πολλές EU προσκλήσεις ζητούν ≥3 ανεξάρτητες "
            "οντότητες από 3 επιλέξιμες χώρες."),
        "keywords_label": "Λέξεις-κλειδιά",
        "keywords_action": "Πρόσθεσε λέξεις-κλειδιά για καλύτερο ταίριασμα.",
        "deadline_action": "Πλησιέστερη σχετική προθεσμία: «{title}» σε {days} ημέρες.",
        "no_matches_action": (
            "Δεν βρέθηκαν σχετικές ανοιχτές προσκλήσεις — διεύρυνε "
            "κλάδους/λέξεις-κλειδιά."),
    },
    "en": {
        "sectors_label": "Sectors / thematic area",
        "sectors_action": "Declare sectors or write a summary with a clear theme.",
        "trl_label": "TRL (technology readiness level)",
        "trl_action": "Declare TRL 1-9 — many calls require it.",
        "budget_label": "Indicative budget",
        "budget_action": "Set an indicative budget — needed for the funding rate.",
        "consortium_label": "Consortium of ≥3 entities from 3 countries",
        "consortium_action": (
            "Add partners: many EU calls require ≥3 independent entities from "
            "3 eligible countries."),
        "keywords_label": "Keywords",
        "keywords_action": "Add keywords for better matching.",
        "deadline_action": "Nearest relevant deadline: “{title}” in {days} days.",
        "no_matches_action": (
            "No relevant open calls found — broaden sectors/keywords."),
    },
}


def _t(lang: str, key: str, **kw: Any) -> str:
    text = _T.get(lang, _T["el"])[key]
    return text.format(**kw) if kw else text


def derive_sectors(project: dict[str, Any]) -> list[str]:
    """Κλάδοι: δηλωμένοι + deterministic ταξινομία από κείμενο."""
    from backend.core.ai.ict_taxonomy import classify_ict_sectors

    text = " ".join(str(x) for x in (
        project.get("title"), project.get("summary"),
        " ".join(project.get("keywords") or [])) if x)
    derived = classify_ict_sectors(text)
    declared = [str(s) for s in (project.get("sectors") or []) if s]
    return sorted(set(declared) | set(derived))


def readiness(project: dict[str, Any], lang: str = "el") -> list[dict[str, Any]]:
    """Deterministic checklist — τι λείπει ΠΡΙΝ από υποβολή."""
    consortium = project.get("consortium") or []
    countries = {str(c.get("country") or "").strip().upper()
                 for c in consortium if isinstance(c, dict)}
    countries.discard("")
    sectors = derive_sectors(project)

    items = [
        {
            "key": "sectors", "label": _t(lang, "sectors_label"),
            "done": bool(sectors),
            "action": _t(lang, "sectors_action"),
        },
        {
            "key": "trl", "label": _t(lang, "trl_label"),
            "done": project.get("trl") is not None,
            "action": _t(lang, "trl_action"),
        },
        {
            "key": "budget", "label": _t(lang, "budget_label"),
            "done": bool(project.get("budget_eur")),
            "action": _t(lang, "budget_action"),
        },
        {
            "key": "consortium", "label": _t(lang, "consortium_label"),
            "done": len(consortium) >= 3 and len(countries) >= 3,
            "action": _t(lang, "consortium_action"),
        },
        {
            "key": "keywords", "label": _t(lang, "keywords_label"),
            "done": bool(project.get("keywords")),
            "action": _t(lang, "keywords_action"),
        },
    ]
    return items


def evaluate_project_fit(
    project: dict[str, Any], opportunity: dict[str, Any],
) -> dict[str, Any]:
    """Sector/research-field overlap project ↔ opportunity (deterministic).

    Πρώτα η ICT ταξινομία, μετά τα **research_fields** (ελεύθερα επιστημονικά
    πεδία) με word-boundary — ώστε και μη-ICT έργα να ταιριάζουν, με
    abstention όπου το σήμα είναι αδύναμο.
    """
    from backend.core.ai.ict_taxonomy import classify_ict_sectors
    from backend.core.fundsense.institutions import _fold, _keyword_hit

    project_sectors = set(derive_sectors(project))
    text = " ".join(str(x) for x in (
        opportunity.get("title"), opportunity.get("program"),
        opportunity.get("topic")) if x)
    opp_sectors = set(classify_ict_sectors(text))
    hay = _fold(text)
    fields = [str(f).strip() for f in (project.get("research_fields") or [])
              if str(f).strip()]
    field_hits = [f for f in fields if _keyword_hit(_fold(f), hay)]

    overlap = sorted(opp_sectors & project_sectors)
    if overlap or len(field_hits) >= 2:
        reasons = []
        if overlap:
            reasons.append("Κοινοί κλάδοι: " + ", ".join(overlap))
        if len(field_hits) >= 2:
            reasons.append("Επιστημονικά πεδία: " + ", ".join(field_hits))
        return {"verdict": "match", "matched_sectors": overlap,
                "matched_fields": sorted(field_hits), "reasons": reasons}
    if not opp_sectors and not project_sectors and not fields:
        return {"verdict": "unknown", "matched_sectors": [],
                "matched_fields": [],
                "reasons": ["Ούτε η πρόσκληση ούτε το έργο έχουν δομημένο "
                            "σήμα (κλάδοι/πεδία)."]}
    if not opp_sectors and len(field_hits) <= 1:
        return {"verdict": "unknown", "matched_sectors": [],
                "matched_fields": sorted(field_hits),
                "reasons": ["Ο τίτλος της πρόσκλησης δεν ανιχνεύεται σε "
                            "γνωστούς κλάδους — ανθρώπινη κρίση."]}
    if not project_sectors and not fields:
        return {"verdict": "unknown", "matched_sectors": [],
                "matched_fields": [],
                "reasons": ["Το έργο δεν έχει κλάδους/πεδία — δήλωσέ τα."]}
    return {"verdict": "mismatch", "matched_sectors": [],
            "matched_fields": [],
            "reasons": ["Καμία κοινή κατηγορία — πρόσκληση: "
                        + ", ".join(sorted(opp_sectors))
                        + " · έργο: " + ", ".join(sorted(project_sectors))
                        + ((" · πεδία: " + ", ".join(fields)) if fields
                           else "")]}


def next_actions(
    project: dict[str, Any], matches: list[dict[str, Any]],
    lang: str = "el",
) -> list[str]:
    actions: list[str] = []
    for item in readiness(project, lang=lang):
        if not item["done"]:
            actions.append(item["action"])
    urgent = [m for m in matches if m.get("fit", {}).get("verdict") == "match"
              and m.get("days_left") is not None and m["days_left"] >= 0]
    if urgent:
        top = min(urgent, key=lambda m: m["days_left"])
        actions.append(_t(lang, "deadline_action",
                          title=str(top['title'])[:60], days=top["days_left"]))
    elif not matches:
        actions.append(_t(lang, "no_matches_action"))
    return actions[:6]


async def create_project(
    db: Any, user_id: Any, payload: ProjectTwinCreate,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    doc = {
        "user_id": user_id,
        **payload.model_dump(),
        "status": "active",
        "created_at": now,
        "updated_at": now,
    }
    res = await db[PROJECTS].insert_one(doc)
    doc["_id"] = res.inserted_id
    return doc


async def list_projects(db: Any, user_id: Any) -> list[dict[str, Any]]:
    return [d async for d in db[PROJECTS].find({"user_id": user_id,
                                                "status": "active"})
            .sort("updated_at", -1).limit(50)]


async def get_project(db: Any, user_id: Any, project_id: Any) -> dict | None:
    return await db[PROJECTS].find_one({"_id": project_id,
                                        "user_id": user_id})


async def update_project(
    db: Any, user_id: Any, project_id: Any, patch: ProjectTwinPatch,
) -> dict[str, Any] | None:
    values = patch.model_dump(exclude_unset=True, exclude_none=True)
    if not values:
        return await get_project(db, user_id, project_id)
    values["updated_at"] = datetime.now(timezone.utc)
    await db[PROJECTS].update_one({"_id": project_id, "user_id": user_id},
                                  {"$set": values})
    return await get_project(db, user_id, project_id)


def project_public(doc: dict[str, Any], lang: str = "el") -> dict[str, Any]:
    return {
        "id": str(doc.get("_id")),
        "title": doc.get("title"),
        "summary": doc.get("summary"),
        "sectors": derive_sectors(doc),
        "research_fields": doc.get("research_fields") or [],
        "trl": doc.get("trl"),
        "duration_months": doc.get("duration_months"),
        "region": doc.get("region"),
        "budget_eur": doc.get("budget_eur"),
        "consortium": doc.get("consortium") or [],
        "keywords": doc.get("keywords") or [],
        "owner_name": doc.get("owner_name"),
        "status": doc.get("status") or "idea",
        "readiness": readiness(doc, lang=lang),
        "updated_at": doc["updated_at"].isoformat()
        if doc.get("updated_at") else None,
    }
