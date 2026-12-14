"""Small, honest benchmark harness for matching quality.

No synthetic data is treated as ground truth. Cases carry ``label_source`` and
``needs_review`` so bootstrap (CPV-rule) labels are visibly different from human
or customer-feedback labels.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable


@dataclass(frozen=True)
class BenchmarkCase:
    sector: str
    product_text: str
    tender_text: str
    label: bool
    label_source: str = "human"
    tender_source: str = ""
    tender_id: str = ""
    needs_review: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


def evaluate(cases: Iterable[BenchmarkCase],
             predict: Callable[[BenchmarkCase], bool]) -> dict[str, Any]:
    """Return confusion counts, precision/recall/F1, overall and by sector."""
    rows = list(cases)
    per: dict[str, dict[str, int]] = {}
    tp = fp = tn = fn = 0
    for case in rows:
        bucket = per.setdefault(case.sector, {"tp": 0, "fp": 0, "tn": 0, "fn": 0})
        try:
            pred = bool(predict(case))
        except Exception:  # noqa: BLE001
            pred = False
        if pred and case.label:
            bucket["tp"] += 1
            tp += 1
        elif pred and not case.label:
            bucket["fp"] += 1
            fp += 1
        elif not pred and not case.label:
            bucket["tn"] += 1
            tn += 1
        else:
            bucket["fn"] += 1
            fn += 1

    def _score(b: dict[str, int]) -> dict[str, Any]:
        p = b["tp"] / (b["tp"] + b["fp"]) if b["tp"] + b["fp"] else None
        r = b["tp"] / (b["tp"] + b["fn"]) if b["tp"] + b["fn"] else None
        f = (2 * p * r / (p + r)) if p is not None and r is not None and p + r else None
        return {**b, "precision": p, "recall": r, "f1": f,
                "n": sum(b.values())}

    return {
        "n": len(rows),
        "overall": _score({"tp": tp, "fp": fp, "tn": tn, "fn": fn}),
        "by_sector": {k: _score(v) for k, v in sorted(per.items())},
        "weak_labels": sum(1 for c in rows if c.label_source != "human"),
        "needs_review": sum(1 for c in rows if c.needs_review),
    }


async def bootstrap_cases(db: Any, *, per_sector: int = 50) -> list[BenchmarkCase]:
    """Build cheap CPV-rule bootstrap cases from public tenders.

    These are NOT human ground truth. Both classes may contain errors; every
    case is marked `needs_review` and `label_source=cpv_rule_bootstrap`.
    """
    from backend.core.sectors.playbooks import all_playbooks

    tenders = []
    async for d in db["tenders"].find(
        {"cpv_codes.0": {"$exists": True},
         "duplicate_of": {"$exists": False}},
        {"title": 1, "description": 1, "cpv_codes": 1, "source": 1,
         "source_id": 1},
    ).limit(5000):
        tenders.append(d)
    cases: list[BenchmarkCase] = []
    for playbook in all_playbooks():
        roots = set(playbook.cpv_roots)
        pos = [t for t in tenders if {
            str(c)[:2] for c in (t.get("cpv_codes") or [])
        } & roots][:per_sector]
        neg = [t for t in tenders if not ({
            str(c)[:2] for c in (t.get("cpv_codes") or [])
        } & roots)][:per_sector]
        for i, tender in enumerate(pos):
            product = (playbook.sample_products[i % len(playbook.sample_products)]
                       if playbook.sample_products else playbook.label)
            cases.append(BenchmarkCase(
                sector=playbook.slug, product_text=product,
                tender_text=f"{tender.get('title') or ''} {tender.get('description') or ''}",
                label=True, label_source="cpv_rule_bootstrap",
                tender_source=str(tender.get("source") or ""),
                tender_id=str(tender.get("source_id") or ""),
                needs_review=True))
        for i, tender in enumerate(neg):
            product = (playbook.sample_products[i % len(playbook.sample_products)]
                       if playbook.sample_products else playbook.label)
            cases.append(BenchmarkCase(
                sector=playbook.slug, product_text=product,
                tender_text=f"{tender.get('title') or ''} {tender.get('description') or ''}",
                label=False, label_source="cpv_rule_bootstrap",
                tender_source=str(tender.get("source") or ""),
                tender_id=str(tender.get("source_id") or ""),
                needs_review=True))
    return cases
