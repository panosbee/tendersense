"""Υπολογισμός PageRank στις market_companies (μετά το build_market_graph).

    python scripts/compute_market_ranks.py --dry-run
    python scripts/compute_market_ranks.py --apply

Pure μηχανή: backend/core/market_graph/ranks.py. Γράφει ΜΟΝΟ το πεδίο
``pagerank`` (+ ranks_built_at) στα market_companies — additive.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.core.market_graph.ranks import edge_weight, pagerank  # noqa: E402


def _load_env() -> None:
    for env in (Path("/var/www/tendersense/.env"), REPO_ROOT / ".env"):
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    _load_env()
    from pymongo import MongoClient

    db = MongoClient(os.environ["MONGO_URI"])[
        os.environ.get("MONGO_DB_NAME", "tendersense")]

    edges_rows = list(db["market_graph_edges"].find(
        {}, {"src_key": 1, "dst_key": 1, "decayed_eur": 1,
             "n_contracts": 1, "_id": 0}))
    print(f"[ranks] edges: {len(edges_rows)}", flush=True)

    node_set: set[str] = set()
    edges: list[tuple[str, str, float]] = []
    for r in edges_rows:
        src, dst = r.get("src_key"), r.get("dst_key")
        if not src or not dst:
            continue
        s, d = f"c:{src}", f"a:{dst}"
        node_set.add(s)
        node_set.add(d)
        edges.append((s, d, edge_weight(r)))
    nodes = sorted(node_set)
    print(f"[ranks] nodes: {len(nodes)} (companies: "
          f"{sum(1 for n in nodes if n.startswith('c:'))})", flush=True)

    pr = pagerank(nodes, edges, symmetric=True)
    print(f"[ranks] pagerank computed (sum={sum(pr.values()):.4f})",
          flush=True)

    names = {}
    for c in db["market_companies"].find({}, {"vat": 1, "name": 1, "_id": 0}):
        names[str(c.get("vat"))] = c.get("name") or ""

    top = sorted(((f"c:{v}", names.get(str(v), "")) for v in names),
                 key=lambda t: -pr.get(t[0], 0.0))[:15]
    print("[ranks] top 15 εταιρείες by pagerank:")
    for key, name in top:
        print(f"  {pr.get(key, 0):.6f}  {name[:60]}")

    if args.dry_run or not args.apply:
        print("[dry-run] καμία εγγραφή.")
        return

    now = datetime.now(timezone.utc)
    written = 0
    ops = []
    from pymongo import UpdateOne

    for vat, name in names.items():
        val = pr.get(f"c:{vat}")
        if val is None:
            continue
        ops.append(UpdateOne({"vat": vat},
                             {"$set": {"pagerank": round(val, 9),
                                       "ranks_built_at": now}}))
        if len(ops) >= 1000:
            res = db["market_companies"].bulk_write(ops, ordered=False)
            written += (res.modified_count or 0) + (res.upserted_count or 0)
            ops = []
    if ops:
        res = db["market_companies"].bulk_write(ops, ordered=False)
        written += (res.modified_count or 0) + (res.upserted_count or 0)
    print(f"[ranks] APPLIED: {written} εταιρείες ενημερώθηκαν", flush=True)


if __name__ == "__main__":
    main()
