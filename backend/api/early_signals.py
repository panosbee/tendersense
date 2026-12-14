"""Early signals API — pre-tender επενδυτικά σήματα για TenderSense users.

GET /api/early-signals?limit=12 — personalized (stemmed overlap με τον
κατάλογο του χρήστη). Καμία αλλαγή σε υπάρχοντα endpoints.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from backend.core.ai.domain_scope import effective_scope
from backend.core.investsense.early import HOT_STAGES, rank_signals, signal_in_scope
from backend.db.mongo import get_db
from backend.deps import require_active_license
from backend.models.user import User
from backend.utils.greek_morph import stem_set
from backend.utils.greek_text import normalize as gnorm

router = APIRouter(prefix="/api", tags=["early-signals"])

_CATALOG_PROJECTION = {
    "name": 1, "category": 1, "description": 1, "manufacturer": 1,
    "ai_generated_synonyms": 1, "ai_generated_keywords": 1,
}


async def build_user_vocab(user_id) -> set[str]:
    """Stemmed λεξιλόγιο από τον ενεργό κατάλογο του χρήστη."""
    vocab: set[str] = set()
    cursor = get_db().catalogs.find(
        {"user_id": user_id, "active": True}, _CATALOG_PROJECTION)
    async for p in cursor:
        parts = [
            p.get("name"), p.get("category"), p.get("description"),
            p.get("manufacturer"),
            " ".join(p.get("ai_generated_synonyms") or []),
            " ".join(p.get("ai_generated_keywords") or []),
        ]
        for src in parts:
            if src:
                vocab |= stem_set(gnorm(str(src)))
    return vocab


@router.get("/early-signals")
async def early_signals(
    limit: int = Query(12, ge=1, le=50),
    user: User = Depends(require_active_license),
):
    db = get_db()
    total = await db.invest_signals.count_documents(
        {"stage": {"$in": list(HOT_STAGES)}})
    cursor = db.invest_signals.find(
        {"stage": {"$in": list(HOT_STAGES)}}).sort(
        [("observed_at", -1), ("first_seen", -1)]).limit(150)
    signals = [s async for s in cursor]
    try:
        vocab = await build_user_vocab(user.id)
    except Exception:  # noqa: BLE001 — ποτέ δεν σπάει το feed
        vocab = set()
    try:
        scope = await effective_scope(user.id)
    except Exception:  # noqa: BLE001 — scope is an enhancement, not a hard dependency
        scope = None
    signals = [s for s in signals if signal_in_scope(s, scope)]
    items = rank_signals(signals, vocab, limit=limit)
    try:
        from backend.core.graph.schema import signal_node

        nodes = {}
        for item in items:
            node = signal_node(item.get("source"), item.get("source_id"))
            if node:
                nodes[node] = item
        paths = {}
        if nodes:
            async for edge in db["graph_edges"].find(
                    {"relation": "SIGNAL_LINKED_TO_PROJECT",
                     "src": {"$in": list(nodes)}},
                    {"src": 1, "dst": 1, "relation": 1, "source_tier": 1,
                     "status": 1, "confidence": 1}):
                paths.setdefault(edge.get("src"), []).append({
                    "from": edge.get("src"), "to": edge.get("dst"),
                    "relation": edge.get("relation"),
                    "source_tier": edge.get("source_tier"),
                    "status": edge.get("status"),
                    "confidence": edge.get("confidence"),
                })
        for node, item in nodes.items():
            item["graph_paths"] = paths.get(node, [])
            if not item["graph_paths"] and item.get("linked_to_project"):
                item["graph_paths"] = [{
                    "from": node,
                    "to": "project:" + str(item.get("linked_to_project")),
                    "relation": "SIGNAL_LINKED_TO_PROJECT",
                    "source_tier": "B", "status": "observed",
                    "confidence": 1.0,
                }]
        if not any(item.get("graph_paths") for item in items):
            extra = []
            async for doc in db["invest_signals"].find(
                    {"linked_to_project": {"$exists": True, "$ne": "QUEUE"}}).sort(
                        "observed_at", -1).limit(3):
                if not signal_in_scope(doc, scope):
                    continue
                source = str(doc.get("source") or "signal")
                source_id = str(doc.get("source_id") or "")
                extra.append({
                    "id": str(doc.get("_id") or ""),
                    "title": doc.get("title"), "stage": doc.get("stage"),
                    "signal_type": doc.get("signal_type"),
                    "budget_eur": doc.get("budget_eur"),
                    "authority": doc.get("authority"), "source": source,
                    "source_id": source_id,
                    "source_url": doc.get("source_url"),
                    "linked_to_project": doc.get("linked_to_project"),
                    "contractors": [], "matched_terms": [],
                    "relevance_score": 0,
                    "graph_paths": [{
                        "from": f"signal:{source}:{source_id}",
                        "to": "project:" + str(doc.get("linked_to_project")),
                        "relation": "SIGNAL_LINKED_TO_PROJECT",
                        "source_tier": "B", "status": "observed",
                        "confidence": 1.0,
                    }],
                })
            items.extend(extra)
    except Exception:  # noqa: BLE001
        for item in items:
            item["graph_paths"] = []
    return {"signals": items, "personalized": bool(vocab), "total": total}
