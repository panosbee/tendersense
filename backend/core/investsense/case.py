"""Case — η ΕΝΙΑΙΑ εικόνα μιας υπόθεσης (Economic Event Graph thread!).

Ο manager ΔΕΝ παίρνει 4 reports — παίρνει ΕΝΑ Case:
  «Cybersecurity 2026» → projects (12-stage!) + φορείς + στάδια + risk!
Deterministic (project graph + ontology concepts!) — fail-safe.
"""
from __future__ import annotations

from typing import Any

DISCLAIMER = ("Case = ενοποίηση δημόσιων δεδομένων (ΔΙΑΥΓΕΙΑ/ΕΣΠΑ/project "
              "graph). Τα στάδια προέρχονται από πραγματικά έγγραφα!")


def stage_summary(projects: list[dict[str, Any]]) -> dict[str, int]:
    """Pure: κατανομή σταδίων (testable!)."""
    from collections import Counter

    return dict(Counter(str(p.get("current_stage") or "unknown")
                        for p in projects))


async def build_case(db: Any, *, concept: str, limit: int = 40) \
        -> dict[str, Any]:
    """Το thread: concept → projects + φορείς + stages + tendered + risk."""
    from backend.core.investsense.ontology import resolve_text

    projects: list[dict[str, Any]] = []
    async for p in db["projects"].find({}).limit(4000):
        title = str(p.get("canonical_title") or "")
        if not title:
            continue
        hits = await resolve_text(db, title, limit=2)
        codes = {str(h.get("code")) for h in hits}
        if concept and concept not in codes:
            continue
        sh = p.get("stage_history") or []
        projects.append({
            "key": p.get("key"),
            "title": title[:160],
            "current_stage": p.get("current_stage"),
            "outcome": p.get("outcome"),
            "authorities": p.get("authorities") or [],
            "first_seen": str(p.get("first_seen"))[:10],
            "last_seen": str(p.get("last_seen"))[:10],
            "stages_count": len(sh),
            "concepts": sorted(codes),
        })
        if len(projects) >= limit:
            break

    if not projects:
        return {"concept": concept, "projects": [],
                "note": "Καμία υπόθεση με αυτό το concept στα δεδομένα.",
                "disclaimer": DISCLAIMER}

    stages = stage_summary(projects)
    authorities: dict[str, int] = {}
    for p in projects:
        for a in p.get("authorities") or []:
            authorities[str(a)] = authorities.get(str(a), 0) + 1
    tendered = [p for p in projects if p.get("current_stage") == "tendered"]
    upcoming = [p for p in projects
                if p.get("current_stage") in ("commitment", "feasibility",
                                              "programmatic", "included",
                                              "budget_revision")]
    total = sum(authorities.values())
    top_auth = sorted(authorities.items(), key=lambda kv: -kv[1])[:5]
    concentration = (round(top_auth[0][1] / total, 2)
                     if total and top_auth else None)

    return {
        "concept": concept,
        "flow": {
            "projects_total": len(projects),
            "stages": stages,
            "tendered": len(tendered),
            "upcoming": len(upcoming),
            "authorities_count": len(authorities),
        },
        "projects": projects,
        "authorities": [{"authority_id": a, "projects": n}
                        for a, n in top_auth],
        "concentration": concentration,
        "summary": (
            f"Υπόθεση «{concept}»: {len(projects)} έργα σε "
            f"{len(stages)} στάδια — {len(tendered)} tendered, "
            f"{len(upcoming)} σε εξέλιξη, {len(authorities)} φορείς!"
        ),
        "note": ("ΕΝΑ thread: στάδια + φορείς + τάσεις (Economic Event "
                 "Graph!). Το tendered = έτοιμο για bid analysis!"),
        "disclaimer": DISCLAIMER,
    }
