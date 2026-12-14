"""Joint Project — εταιρεία × συνεργαζόμενο ίδρυμα → χρηματοδοτήσιμο έργο.

Deterministic-first: το draft συντίθεται ΑΠΟΚΛΕΙΣΤΙΚΑ από υπάρχοντα δεδομένα
(προφίλ εταιρείας + Organization Twin + Institution Twin του συνεργάτη
ιδρύματος). Καμία επινόηση — ό,τι λείπει σημειώνεται ρητά. Ο χρήστης
επεξεργάζεται και αποθηκεύει με το υπάρχον POST /projects.

Gaps: readiness checklist + κοινοπραξία (<3 χώρες) + **προτεινόμενοι εταίροι**
από πραγματικές συμμετοχές CORDIS (Partner Finder) — με εξαίρεση των δικών μας
ονομάτων. Η αξία: «μετατρέπουμε πραγματικές ικανότητες σε κοινά έργα».
"""
from __future__ import annotations

from typing import Any

_DEP_KEYWORD_CAP = 20
_FIELD_CAP = 12


def _dedupe(values: list[Any], cap: int) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            out.append(text)
    return out[:cap]


def build_joint_draft(
    *, company_name: str | None, company_vat: str | None,
    company_country: str | None, twin: dict[str, Any] | None,
    institution: dict[str, Any] | None,
) -> dict[str, Any]:
    """Καθαρή σύνθεση draft — μόνο από δηλωμένα/επαληθευμένα δεδομένα."""
    declared = (twin or {}).get("declared") or {}
    verified = (twin or {}).get("verified") or {}
    sectors = _dedupe(declared.get("sectors") or [], _FIELD_CAP)

    dep_names: list[str] = []
    dep_keywords: list[str] = []
    for dep in (institution or {}).get("departments") or []:
        if not isinstance(dep, dict):
            continue
        if dep.get("name"):
            dep_names.append(str(dep["name"]))
        dep_keywords.extend(str(k) for k in (dep.get("keywords") or []))

    keywords = _dedupe(dep_keywords + sectors, _DEP_KEYWORD_CAP)
    research_fields = _dedupe(dep_names, _FIELD_CAP)
    inst_name = (institution or {}).get("name")
    inst_country = (institution or {}).get("country") or "GR"

    title = f"Κοινό έργο {company_name or '—'} × {inst_name or '—'}"[:200]

    caps: list[str] = []
    if declared.get("services_count"):
        caps.append(f"{declared['services_count']} δηλωμένες υπηρεσίες/"
                     "ικανότητες")
    if declared.get("cpv_divisions"):
        caps.append("CPV: " + ", ".join(
            str(c) for c in declared["cpv_divisions"][:6]))
    if sectors:
        caps.append("κλάδοι: " + ", ".join(sectors))
    if verified.get("awards_count"):
        caps.append(f"track record: {verified['awards_count']} αναθέσεις "
                     "ΚΗΜΔΗΣ")

    summary_parts = [
        f"Κοινό έργο μεταξύ {company_name or 'εταιρείας'} και "
        f"{inst_name or 'ιδρύματος'}.",
        ("Εταιρικές ικανότητες: " + "; ".join(caps) + ".") if caps else None,
        ("Ερευνητικά πεδία (τμήματα ιδρύματος): "
         + ", ".join(research_fields) + ".") if research_fields else None,
        "Στόχος: από κοινού υποβολή σε χρηματοδοτούμενη πρόσκληση, με σαφείς "
        "ρόλους και αποδείξεις.",
    ]
    summary = " ".join(p for p in summary_parts if p)[:4000]

    consortium: list[dict[str, Any]] = []
    if company_name:
        consortium.append({"name": company_name,
                           "country": company_country,
                           "role": "coordinator"})
    if inst_name:
        consortium.append({"name": inst_name, "country": inst_country,
                           "role": "partner"})

    project = {
        "title": title,
        "summary": summary,
        "sectors": sectors,
        "research_fields": research_fields,
        "keywords": keywords,
        "consortium": consortium,
        "region": None,
        "trl": None,
        "budget_eur": None,
        "duration_months": None,
        "owner_name": None,
        "status": "idea",
    }
    prefilled = [key for key in ("title", "summary", "sectors",
                                 "research_fields", "keywords", "consortium")
                 if project.get(key)]
    missing: list[str] = []
    if not company_name:
        missing.append("company_name")
    if not institution:
        missing.append("institution")
    elif not research_fields:
        missing.append("institution_departments")
    if (not declared.get("services_count")
            and not verified.get("awards_count")):
        missing.append("company_capabilities")
    return {
        "project": project,
        "prefilled": prefilled,
        "missing": missing,
        "company": {"name": company_name, "vat": company_vat},
        "institution": {"name": inst_name,
                        "vat": (institution or {}).get("vat"),
                        "country": inst_country},
    }


async def joint_draft(db: Any, user_doc: dict[str, Any],
                      *, lang: str = "el") -> dict[str, Any]:
    """Draft + κορυφαίες σχετικές προσκλήσεις (semantic + deterministic fit)."""
    from backend.core.fundsense.institutions import get_institution
    from backend.core.fundsense.twin import load_twin

    uid = user_doc["_id"]
    twin = await load_twin(db, uid)
    institution = await get_institution(db, uid)
    draft = build_joint_draft(
        company_name=user_doc.get("company_name"),
        company_vat=user_doc.get("vat_number"),
        company_country=None,
        twin=twin,
        institution=institution,
    )

    calls: list[dict[str, Any]] = []
    query = " ".join([draft["project"]["title"]]
                     + draft["project"]["keywords"])[:400]
    if query.strip(" —×"):
        from backend.core.fundsense.projects import evaluate_project_fit
        from backend.core.fundsense.semantic import (
            KIND_OPPORTUNITY, semantic_search)

        try:
            rows = await semantic_search(db, kind=KIND_OPPORTUNITY,
                                         query=query, limit=12)
        except Exception:  # noqa: BLE001 — το draft δεν σπάει ποτέ
            rows = []
        for row in rows:
            opp = await db["fs_opportunities"].find_one(
                {"source_id": row.get("source_id")}) or {}
            fit = evaluate_project_fit(draft["project"], opp)
            if fit["verdict"] == "mismatch":
                continue
            calls.append({
                "source_id": row.get("source_id"),
                "title": row.get("title"),
                "status": row.get("status"),
                "deadline": row.get("deadline"),
                "url": row.get("url"),
                "score": row.get("score"),
                "fit": fit,
            })
            if len(calls) >= 6:
                break

    notes = {
        "prefilled_from": ("Προφίλ εταιρείας + Organization Twin + Στοιχεία "
                           "συνεργαζόμενου ιδρύματος"),
        "missing": draft["missing"],
        "next": ("Αποθήκευσε το έργο, άνοιξε τα ταιριάσματά του και τρέξε "
                 "«Κενά & εταίροι» για κάλυψη κενών κοινοπραξίας."),
    }
    return {"draft": draft, "calls": calls, "notes": notes}


async def joint_gaps(db: Any, user_doc: dict[str, Any],
                     project: dict[str, Any],
                     opportunity: dict[str, Any]) -> dict[str, Any]:
    """Κενά του joint έργου + πραγματικοί προτεινόμενοι εταίροι (CORDIS)."""
    from backend.core.fundsense.partners import find_partners
    from backend.core.fundsense.projects import readiness

    gaps = [item["label"] for item in readiness(project) if not item["done"]]
    consortium = project.get("consortium") or []
    countries = {str(c.get("country") or "").strip().upper()
                 for c in consortium if isinstance(c, dict)}
    countries.discard("")
    if len(countries) < 3:
        gaps.append("Χρειάζονται ≥3 χώρες στην κοινοπραξία (ελέγχθηκε: "
                    + (", ".join(sorted(countries)) or "—") + ").")

    own_names = [str(user_doc.get("company_name") or "")]
    for c in consortium:
        if isinstance(c, dict) and c.get("name"):
            own_names.append(str(c["name"]))

    keywords: list[str] = []
    keywords += [str(k) for k in (opportunity.get("keywords") or [])]
    keywords += [str(k) for k in (project.get("keywords") or [])]
    title = str(opportunity.get("title") or "")
    if title:
        keywords.append(title[:80])

    partners_payload: dict[str, Any] = {"partners": [], "stats": {}}
    try:
        partners_payload = await find_partners(
            db, [k for k in keywords if k][:6],
            own_name=own_names[0] or None, limit=10, max_projects=8)
    except Exception:  # noqa: BLE001 — τα κενά μένουν χρήσιμα και χωρίς αυτό
        pass

    partners = [
        row for row in (partners_payload.get("partners") or [])
        if _not_own(row.get("name"), own_names)
    ][:8]
    return {
        "gaps": gaps,
        "partners": partners,
        "stats": partners_payload.get("stats") or {},
        "methodology": partners_payload.get("methodology"),
        "note": ("Οι εταίροι προέρχονται από πραγματικές συμμετοχές σε "
                 "χρηματοδοτημένα έργα ΕΕ (CORDIS) στα θέματα της πρόσκλησης "
                 "— καμία επινόηση."),
    }


def _not_own(name: Any, own_names: list[str]) -> bool:
    from backend.core.fundsense.institutions import _fold

    folded = _fold(name)
    if not folded:
        return False
    return all(_fold(own) not in folded for own in own_names if own)
