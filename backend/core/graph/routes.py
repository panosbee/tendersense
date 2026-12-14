"""Deterministic route alternatives for the Graph Workspace.

The graph proposes paths; the UI shows their evidence status. It is not an
LLM-generated route and it is not a win probability.
"""
from __future__ import annotations

from typing import Any

from backend.core.graph.query import current_filter, serialize_edge
from backend.core.graph.schema import EDGE_COLLECTION


def _is_verified(edge: dict[str, Any]) -> bool:
    return (
        str(edge.get("status") or "") in ("observed", "human_verified")
        and str(edge.get("source_tier") or "") in ("A", "B")
    )


def _edge_key(edge: dict[str, Any]) -> str:
    return "|".join([
        str(edge.get("src") or ""),
        str(edge.get("relation") or ""),
        str(edge.get("dst") or ""),
        str(edge.get("edge_key") or edge.get("id") or ""),
    ])


def _classify(edges: list[dict[str, Any]]) -> tuple[str, int, int, float]:
    verified = sum(1 for edge in edges if _is_verified(edge))
    hypothesis = sum(
        1 for edge in edges
        if str(edge.get("status") or "") in ("hypothesis", "predicted"))
    inferred = max(0, len(edges) - verified - hypothesis)
    if hypothesis:
        kind = "speculative"
    elif inferred:
        kind = "probable"
    elif verified == len(edges):
        kind = "verified"
    else:
        kind = "unverified"
    score = (verified * 3.0) + inferred - (hypothesis * 2.0) - (len(edges) * 0.2)
    return kind, verified, hypothesis, round(score, 3)


async def find_routes(
    db: Any,
    *,
    src: str,
    dst: str,
    max_hops: int = 3,
    limit: int = 5,
    as_of: Any = None,
    org_id: Any = None,
) -> dict[str, Any]:
    """Return up to `limit` simple directed paths, best evidence first."""
    src = str(src or "").strip()
    dst = str(dst or "").strip()
    if not src or not dst:
        return {"found": False, "paths": [], "src": src, "dst": dst}
    if src == dst:
        return {"found": True, "paths": [{
            "nodes": [src], "edges": [], "hops": 0,
            "kind": "verified", "verified_edges": 0,
            "hypothesis_edges": 0, "score": 0.0,
        }], "src": src, "dst": dst}
    max_hops = max(1, min(int(max_hops), 4))
    limit = max(1, min(int(limit), 10))
    base = current_filter(as_of=as_of, org_id=org_id)
    paths: list[dict[str, Any]] = []
    seen: set[tuple[str, ...]] = set()
    stack: list[tuple[str, list[str], list[dict[str, Any]]]] = [
        (src, [src], [])
    ]
    expansions = 0
    dead_nodes: set[str] = set()
    source_outgoing = 0

    while stack and len(paths) < limit and expansions < 20000:
        node, nodes, edges = stack.pop()
        if len(edges) >= max_hops:
            continue
        q = {"$and": [base, {"$or": [
            {"src": node}, {"dst": node},
        ]}]}
        rows = await db[EDGE_COLLECTION].find(q).limit(2000).to_list(2000)
        expansions += 1
        if node == src:
            source_outgoing = len(rows)
        if not rows and node != dst:
            dead_nodes.add(node)
        for row in rows:
            src_id = str(row.get("src") or "")
            dst_id = str(row.get("dst") or "")
            if src_id == node:
                nxt = dst_id
            elif dst_id == node:
                nxt = src_id
            else:
                continue
            if not nxt or nxt in nodes:
                continue
            edge = serialize_edge(row)
            edge["_traversed"] = "forward" if src_id == node else "reverse"
            next_edges = edges + [edge]
            if nxt == dst:
                key = tuple(str(e.get("src")) + ">" + str(e.get("dst"))
                            for e in next_edges)
                if key in seen:
                    continue
                seen.add(key)
                kind, verified, hypothesis, score = _classify(next_edges)
                paths.append({
                    "nodes": nodes + [nxt],
                    "edges": next_edges,
                    "hops": len(next_edges),
                    "kind": kind,
                    "verified_edges": verified,
                    "hypothesis_edges": hypothesis,
                    "score": score,
                })
                continue
            if len(next_edges) < max_hops:
                stack.append((nxt, nodes + [nxt], next_edges))

    paths.sort(key=lambda item: (
        {"verified": 0, "probable": 1, "unverified": 2,
         "speculative": 3}.get(item["kind"], 9),
        -item["score"],
        item["hops"],
    ))
    paths = paths[:limit]
    for index, path in enumerate(paths, start=1):
        path["rank"] = index

    dead_ends: list[dict[str, Any]] = []
    unlock_actions: list[dict[str, Any]] = []
    seen_actions: set[tuple[str, str]] = set()

    def add_action(kind: str, label: str, detail: str,
                   *, entity: str | None = None,
                   edge: dict[str, Any] | None = None) -> None:
        key = (kind, str((edge or {}).get("id") or entity or ""))
        if key in seen_actions:
            return
        seen_actions.add(key)
        action: dict[str, Any] = {"kind": kind, "label": label, "detail": detail}
        if entity:
            action["entity"] = entity
        if edge:
            action["edge"] = {
                "src": edge.get("src"), "relation": edge.get("relation"),
                "dst": edge.get("dst"), "status": edge.get("status"),
                "source_tier": edge.get("source_tier"),
            }
        unlock_actions.append(action)

    if not paths:
        if source_outgoing == 0:
            dead_ends.append({
                "node": src, "reason": "no_outgoing_edges",
                "detail": "Δεν υπάρχουν εξερχόμενες σχέσεις από τον κόμβο αφετηρίας.",
            })
            add_action("attach_evidence", "Πρόσθεσε στοιχεία στον κόμβο",
                       "Έλεγξε ΓΕΜΗ/συμβάσεις ή άνοιξε το hypothesis layer.",
                       entity=src)
        else:
            dead_ends.append({
                "node": dst, "reason": "no_path_within_limit",
                "detail": "Δεν βρέθηκε διαδρομή έως " + str(max_hops) + " hops.",
            })
            if max_hops < 4:
                add_action("expand_depth", "Αύξησε το βάθος σε 4 hops",
                           "Η διαδρομή μπορεί να υπάρχει ένα βήμα πιο πέρα.")
            add_action("check_hypothesis", "Έλεγξε το hypothesis layer",
                       "Πιθανή σχέση μπορεί να υπάρχει ως inferred/hypothesis.")
            for node in list(dead_nodes)[:5]:
                add_action("inspect_dead_end", "Έλεγξε το αδιέξοδο",
                           "Ο κόμβος " + node + " δεν έχει συνέχεια στα τρέχοντα δεδομένα.",
                           entity=node)
    else:
        for path in paths:
            for edge in path.get("edges") or []:
                status = str(edge.get("status") or "")
                tier = str(edge.get("source_tier") or "")
                if status in ("hypothesis", "predicted"):
                    add_action("verify_edge", "Επιβεβαίωσε τη σχέση",
                               "Η διαδρομή περιέχει " + status + " edge και χρειάζεται evidence.",
                               edge=edge)
                elif tier in ("C", "D"):
                    add_action("attach_evidence", "Πρόσθεσε ανεξάρτητη πηγή",
                               "Το edge είναι tier " + tier + ".",
                               edge=edge)
                if status in ("hypothesis", "predicted") or tier in ("C", "D"):
                    if str(edge.get("relation") or "") in (
                            "SHAREHOLDER_OF", "CONTROLLED_BY", "PARTNERED_WITH",
                            "CO_BID_WITH"):
                        add_action("verify_ownership", "Επιβεβαίωσε την εταιρική σχέση",
                                   "Έλεγξε ΓΕΜΗ/επίσημο έγγραφο για " + str(edge.get("relation")),
                                   edge=edge)

    return {
        "found": bool(paths),
        "src": src,
        "dst": dst,
        "paths": paths,
        "dead_ends": dead_ends[:10],
        "unlock_actions": unlock_actions[:10],
        "max_hops": max_hops,
        "note": ("Deterministic graph routes. Dashed/speculative paths "
                 "require evidence before being treated as fact."),
    }
