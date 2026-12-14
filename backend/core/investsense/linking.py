"""InvestSense canonical project linking — signals ↔ Project Graph.

Τα invest signals ΔΕΝ έχουν CPV/budget/ΑΔΑ (όπως τα documents του G2), άρα
χρησιμοποιούμε **signal-specific scorer**: 0.75 × title similarity (Jaccard
tokens, max πάνω σε canonical_title + stage_history τίτλους) + 0.25 × authority
match. Ίδια thresholds με τον G2 resolver:
- > 0.80  → auto-link (`linked_to_project` + confidence)
- 0.60-0.80 → `project_review_queue` (ανθρώπινη επιβεβαίωση)
- < 0.60  → χωρίς σύνδεση (silent)
Καλείται ΜΟΝΟ σε νέα signals (inserted) — το #56 δεν ξανατρέχει τίποτα.
"""
from __future__ import annotations

import re
from typing import Any

from loguru import logger

from backend.core.agent.project_graph import (
    _fold_authority,
    _title_sim,
    _title_tokens,
)
from backend.core.investsense.sources.base import now_utc

LINK_ACCEPT = 0.80
LINK_QUEUE = 0.60
_CANDIDATE_LIMIT = 60


def _signal_match_score(signal: dict[str, Any], project: dict[str, Any]) -> float:
    """0.75×title + 0.25×authority — προσαρμοσμένο στα invest signals."""
    title = str(signal.get("title") or "")
    title_cands = [_title_sim(title, project.get("canonical_title") or "")]
    title_cands += [
        _title_sim(title, s.get("title") or "")
        for s in (project.get("stage_history") or [])
    ]
    sim = max(title_cands) if title_cands else 0.0
    auth = signal.get("authority") or ""
    auth_match = 1.0 if auth and _fold_authority(auth) in {
        _fold_authority(a) for a in project.get("authorities") or []
    } else 0.0
    return 0.75 * sim + 0.25 * auth_match


async def link_by_identifiers(db: Any,
                              signal: dict[str, Any]) -> dict[str, Any] | None:
    """DETERMINISTIC: MIS/ΑΔΑ match στο Project Graph — confidence 1.0.

    Τα projects έχουν ``mis_codes``/``ada_refs`` (από ΚΗΜΔΗΣ/ΕΣΠΑ identifiers)·
    τα signals έχουν ``mis``/``ada``. Ίδιο identifier = ίδιο έργο — χωρίς
    title guessing. Προτεραιότητα έναντι του scorer.
    """
    mis = str(signal.get("mis") or "").strip()
    ada = str(signal.get("ada") or "").strip()
    if not mis and not ada:
        return None
    ors = []
    if mis:
        ors.append({"mis_codes": mis})
    if ada:
        ors.append({"ada_refs": ada})
    proj = await db["projects"].find_one(
        {"$or": ors}, {"key": 1, "canonical_title": 1})
    if proj is None:
        return None
    return {"linked_to_project": proj["key"], "link_confidence": 1.0,
            "link_method": "identifier"}


async def link_signal(db: Any, signal: dict[str, Any], *,
                     use_llm: bool = False) -> dict[str, Any]:
    """Επιστρέφει fields προς αποθήκευση (ή {} αν δεν βρέθηκε τίποτα).

    Σειρά: 1) deterministic MIS/ΑΔΑ (conf 1.0) → 2) title scorer.
    Αν το signal έχει authoritative identifier (MIS/ΑΔΑ) και δεν βρεθεί
    match, ΔΕΝ γίνεται title guessing — το MIS/ΑΔΑ ορίζει την ταυτότητα.
    Fail-safe: ποτέ δεν σηκώνει — ο caller (store) δεν κινδυνεύει.
    """
    has_identifier = bool(str(signal.get("mis") or "").strip()
                          or str(signal.get("ada") or "").strip())
    # 1) Deterministic identifiers — ΠΡΟΤΕΡΑΙΟΤΗΤΑ.
    try:
        by_id = await link_by_identifiers(db, signal)
        if by_id:
            return by_id
    except Exception:  # noqa: BLE001 — fail-safe
        pass
    if has_identifier:
        return {}

    title = str(signal.get("title") or "").strip()
    if not title:
        return {}
    tokens = sorted(_title_tokens(title), key=len, reverse=True)[:6]
    if not tokens:
        return {}
    rx = "|".join(re.escape(t) for t in tokens)
    cursor = db["projects"].find(
        {"$or": [
            {"canonical_title": {"$regex": rx, "$options": "i"}},
            {"stage_history.title": {"$regex": rx, "$options": "i"}},
        ]},
        {"key": 1, "canonical_title": 1, "stage_history": 1, "authorities": 1,
         "cpv_all": 1, "budget_current": 1, "first_seen": 1},
    ).limit(_CANDIDATE_LIMIT)
    candidates = [p async for p in cursor]
    if not candidates:
        return {}

    # 🤖 LLM tier (doctrine: το έξυπνο μοντέλο αποφασίζει — όχι Jaccard!)
    if use_llm:
        try:
            from backend.core.investsense.intel import llm_pick

            items = []
            for pj in candidates:
                bits = []
                auths = pj.get("authorities") or []
                if auths:
                    bits.append("Φορέας: " + str(auths[0]))
                if pj.get("budget_current"):
                    bits.append(f"€{float(pj['budget_current']):,.0f}")
                items.append({
                    "name": str(pj.get("canonical_title") or pj.get("key") or ""),
                    "hint": " · ".join(bits) or None})
            res = await llm_pick(title, items, task="project")
            if res is not None:
                idx = res.get("pick_index")
                if idx is None:
                    return {}  # το LLM είπε ΟΧΙ — σεβόμαστε την απόφαση
                project = candidates[idx]
                return {"linked_to_project": project["key"],
                        "link_confidence": 0.9,
                        "link_method": "llm",
                        "link_reason": res.get("reason")}
        except Exception:  # noqa: BLE001 — fail-safe → deterministic scorer
            pass

    best: tuple[float, dict[str, Any]] | None = None
    for project in candidates:
        score = _signal_match_score(signal, project)
        if best is None or score > best[0]:
            best = (score, project)
    if best is None or best[0] < LINK_QUEUE:
        return {}

    score, project = best
    if score > LINK_ACCEPT:
        return {"linked_to_project": project["key"],
                "link_confidence": round(score, 2)}
    # Γκρίζα ζώνη → review queue (ίδιο pattern με G2)
    await db["project_review_queue"].update_one(
        {"source": "invest_signal",
         "source_id": str(signal.get("source_id")),
         "project_key": project["key"]},
        {"$set": {
            "source": "invest_signal",
            "source_id": str(signal.get("source_id")),
            "project_key": project["key"],
            "doc_title": title[:300],
            "project_title": (project.get("canonical_title") or "")[:300],
            "score": score,
            "stage": signal.get("stage"),
            "status": "pending",
            "created_at": now_utc(),
        }},
        upsert=True)
    return {"linked_to_project": "QUEUE", "link_confidence": round(score, 2)}


async def backfill_links(db: Any, *, limit: int = 500, use_llm: bool = True,
                         llm_budget: int = 100,
                         recheck: bool = False) -> dict[str, int]:
    """Συνδέει υπάρχοντα signals που δεν έχουν περάσει (μία φορά/batch).

    Τα «skipped» ΜΑΡΚΑΡΟΝΤΑΙ με ``link_checked_at`` ώστε το επόμενο batch
    να μην τα ξαναπιάνει (χωρίς αυτό = ατέρμων βρόχος στα ίδια docs!).
    🤖 LLM tier με **bounded budget** (cost safety!) — μόνο signals
    ΧΩΡΙΣ identifier· τα υπόλοιπα deterministic. recheck=True → ξαναπιάνει
    και όσα είχαν σημάνει link_checked_at (για LLM pass σε υπάρχοντα!).
    """
    stats = {"checked": 0, "linked": 0, "queued": 0, "skipped": 0,
             "llm_used": 0}
    query: dict[str, Any] = {"linked_to_project": {"$exists": False}}
    if not recheck:
        query["link_checked_at"] = {"$exists": False}
    cursor = db["invest_signals"].find(query).limit(limit)
    async for doc in cursor:
        stats["checked"] += 1
        has_id = bool(str(doc.get("mis") or "").strip()
                      or str(doc.get("ada") or "").strip())
        use = (use_llm and not has_id
               and stats["llm_used"] < max(0, int(llm_budget)))
        if use:
            stats["llm_used"] += 1
        try:
            link = await link_signal(db, doc, use_llm=use)
        except Exception as exc:  # noqa: BLE001
            logger.warning("investsense backfill link failed: {}", exc)
            link = {}
        if not link:
            stats["skipped"] += 1
            await db["invest_signals"].update_one(
                {"_id": doc["_id"]},
                {"$set": {"link_checked_at": now_utc()}})
            continue
        await db["invest_signals"].update_one({"_id": doc["_id"]},
                                              {"$set": link})
        if link.get("linked_to_project") == "QUEUE":
            stats["queued"] += 1
        else:
            stats["linked"] += 1
    return stats
