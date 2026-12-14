"""Temporal decay + PageRank — pure, deterministic, testable.

ΓΙΑΤΙ: όλες οι συμβάσεις δεν μετράνε το ίδιο. Μια δουλειά του 2026 λέει
περισσότερα για το «τώρα» μιας εταιρείας από μία του 2015. Το decay
βαραίνει πρόσφατες δουλειές, και ο PageRank αναδεικνύει ποιος έχει
πραγματική κεντρικότητα στο δίκτυο (όχι απλώς όγκο).
"""
from __future__ import annotations

from typing import Any

# Buckets ηλικίας (ημέρες) → βάρος. ΣΥΜΒΑΤΑ με το $switch του build script!
DECAY_BUCKETS: tuple[tuple[float, float], ...] = (
    (730.0, 1.0),     # ≤ 2 έτη
    (1826.0, 0.5),    # ≤ 5 έτη
    (3653.0, 0.25),   # ≤ 10 έτη
)
DECAY_FLOOR = 0.1


def decay_weight(age_days: float | None) -> float:
    """Βάρος αξίας με βάση την ηλικία — pure (mirror του pipeline $switch)."""
    if age_days is None or age_days != age_days:  # None ή NaN
        return DECAY_FLOOR
    for limit, weight in DECAY_BUCKETS:
        if age_days <= limit:
            return weight
    return DECAY_FLOOR


def edge_weight(row: dict[str, Any]) -> float:
    """Βάρος ακμής για PageRank: decayed_eur αν >0, αλλιώς πλήθος συμβάσεων."""
    d = row.get("decayed_eur")
    if isinstance(d, (int, float)) and d > 0:
        return float(d)
    n = row.get("n_contracts")
    if isinstance(n, (int, float)) and n > 0:
        return float(n)
    return 1.0


def pagerank(
    nodes: list[str],
    edges: list[tuple[str, str, float]],
    *,
    damping: float = 0.85,
    iterations: int = 30,
    tol: float = 1e-10,
    symmetric: bool = False,
) -> dict[str, float]:
    """Weighted PageRank — dangling mass μοιράζεται ομοιόμορφα.

    ``symmetric=True``: κάθε ακμή μετράει και αντίστροφα. ΑΠΑΡΑΙΤΗΤΟ για
    το bipartite company→authority: χωρίς αυτό οι εταιρείες (χωρίς
    εισερχόμενες) παίρνουν ΟΛΕΣ την ίδια τιμή — άχρηστο. Αμφίδρομα, η
    κεντρικότητα ρέει authority→company και ξεχωρίζει ποιος μετράει.
    """
    if symmetric:
        doubled: list[tuple[str, str, float]] = []
        for s, d, w in edges:
            doubled.append((s, d, w))
            doubled.append((d, s, w))
        edges = doubled

    n = len(nodes)
    if n == 0:
        return {}
    idx = {node: i for i, node in enumerate(nodes)}
    out_w = [0.0] * n
    incoming: list[list[tuple[int, float]]] = [[] for _ in range(n)]
    for src, dst, w in edges:
        i = idx.get(src)
        j = idx.get(dst)
        if i is None or j is None:
            continue
        w = float(w)
        if w <= 0:
            continue
        out_w[i] += w
        incoming[j].append((i, w))

    pr = [1.0 / n] * n
    for _ in range(iterations):
        dangling_sum = sum(pr[i] for i in range(n) if out_w[i] <= 0)
        base = (1.0 - damping) / n + damping * dangling_sum / n
        new = [base] * n
        for j in range(n):
            s = 0.0
            for i, w in incoming[j]:
                if out_w[i] > 0:
                    s += pr[i] * w / out_w[i]
            new[j] += damping * s
        delta = sum(abs(new[i] - pr[i]) for i in range(n))
        pr = new
        if delta < tol:
            break
    total = sum(pr) or 1.0
    return {node: pr[idx[node]] / total for node in nodes}


__all__ = ["DECAY_BUCKETS", "DECAY_FLOOR", "decay_weight", "edge_weight",
           "pagerank"]
