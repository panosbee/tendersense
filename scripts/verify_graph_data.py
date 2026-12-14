"""Live data-accuracy verification for unified graph and temporal labels."""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
from collections import Counter, defaultdict
from datetime import datetime, timezone

from backend.core.graph.labels import TARGET
from backend.core.graph.model import load_active_model, predict
from backend.core.graph.schema import company_node
from backend.core.graph.verify import verify_contract_edge, verify_label_row
from backend.db.mongo import get_db


def _dt(value):
    if isinstance(value, datetime):
        return value
    if value:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


async def main() -> None:
    db = get_db()
    random.seed(42)
    checks: dict[str, bool] = {}
    details: dict[str, object] = {}
    failures: list[dict[str, object]] = []

    contract_q = {"relation": "AWARDED_CONTRACT_TO"}
    contract_edges = await db["graph_edges"].count_documents(contract_q)
    details["contract_edges"] = contract_edges
    details["total_edges"] = await db["graph_edges"].count_documents({})
    details["org_edges"] = await db["graph_edges"].count_documents(
        {"tenant_scope": "org"})
    checks["contract_edges_present"] = contract_edges > 600_000
    checks["no_missing_endpoint"] = (
        await db["graph_edges"].count_documents(
            {"$or": [{"src_type": None}, {"dst_type": None}]}) == 0)

    null_dates = await db["graph_edges"].count_documents(
        {"relation": "AWARDED_CONTRACT_TO", "valid_from": None})
    checks["contract_dates_present"] = null_dates == 0
    details["contract_null_dates"] = null_dates

    source_contracts = await db["kimdis_contracts"].count_documents(
        {"contractors.0": {"$exists": True}})
    source_pairs: set[tuple[str, str]] = set()
    invalid_rows = 0
    duplicate_rows = 0
    invalid_keys: set[str] = set()
    async for d in db["kimdis_contracts"].find(
            {"contractors.0": {"$exists": True}},
            {"adam": 1, "contractors": 1}):
        seen = set()
        for contractor in d.get("contractors") or []:
            node = company_node((contractor or {}).get("vat_number"))
            if not node:
                invalid_rows += 1
                raw_vat = str((contractor or {}).get("vat_number") or "").strip()
                name = str((contractor or {}).get("name") or "").strip()
                invalid_keys.add(hashlib.sha256(
                    f"kimdis_contracts|{d.get('adam')}|{raw_vat}|{name}".encode()
                ).hexdigest())
                continue
            if node in seen:
                duplicate_rows += 1
                continue
            seen.add(node)
            source_pairs.add((str(d.get("adam")), node))
    graph_pairs = set()
    async for edge in db["graph_edges"].find(
            contract_q, {"source_id": 1, "src": 1}):
        graph_pairs.add((str(edge.get("source_id")), str(edge.get("src"))))
    details["source_contracts"] = source_contracts
    details["source_valid_pairs"] = len(source_pairs)
    details["graph_contract_pairs"] = len(graph_pairs)
    details["invalid_contractor_rows"] = invalid_rows
    details["duplicate_contractor_rows"] = duplicate_rows
    quarantine_keys = {str(q["_id"]) async for q in db["graph_edge_quarantine"].find(
        {"source": "kimdis_contracts"}, {"_id": 1})}
    details["quarantine_rows"] = len(quarantine_keys)
    checks["invalid_rows_quarantined"] = invalid_keys <= quarantine_keys
    checks["contract_valid_pairs_exact"] = graph_pairs == source_pairs
    checks["contract_edges_match_valid_pairs"] = (
        contract_edges == len(source_pairs))
    checks["no_duplicate_contract_contractor"] = (
        contract_edges == len(graph_pairs))

    sample = await db["graph_edges"].aggregate([
        {"$match": contract_q}, {"$sample": {"size": 2000}},
    ]).to_list(2000)
    adams = [str((e.get("properties") or {}).get("adam") or "")
             for e in sample]
    source_rows = await db["kimdis_contracts"].find(
        {"adam": {"$in": adams}}).to_list(5000)
    source_by_adam = {str(d.get("adam")): d for d in source_rows}
    exact = 0
    for edge in sample:
        adam = str((edge.get("properties") or {}).get("adam") or "")
        contract = source_by_adam.get(adam)
        if not contract:
            failures.append({"kind": "missing_source", "adam": adam})
            continue
        errors = verify_contract_edge(edge, contract)
        if errors:
            failures.append({"kind": "contract_mismatch", "adam": adam,
                             "errors": errors})
        else:
            exact += 1
    details["contract_sample_checked"] = len(sample)
    details["contract_sample_exact"] = exact
    details["contract_sample_failure"] = len(failures)
    checks["contract_sample_exact"] = exact == len(sample)

    # Label truth: build target-year pairs from the same edge ledger.
    edge_pairs = defaultdict(set)
    async for e in db["graph_edges"].find(
            contract_q, {"src": 1, "dst": 1, "valid_from": 1}):
        when = _dt(e.get("valid_from"))
        if when:
            edge_pairs[when.year].add((e.get("src"), e.get("dst")))
    labels = await db["graph_labels"].find({}).to_list(5000)
    label_errors = []
    for row in labels[:2000]:
        year = int(row.get("as_of_year") or 0)
        errs = verify_label_row(
            row, edge_pairs.get(year, set()),
            set().union(*(edge_pairs[y] for y in (year - 1, year - 2))))
        if errs:
            label_errors.append({"label_key": row.get("label_key"),
                                 "year": year, "errors": errs})
    details["label_rows"] = await db["graph_labels"].count_documents({})
    candidate_counts = {}
    async for r in db["graph_labels"].aggregate([
            {"$group": {"_id": "$candidate_type", "n": {"$sum": 1}}}]):
        candidate_counts[str(r["_id"])] = r["n"]
    details["label_candidate_types"] = candidate_counts
    details["label_sample_checked"] = min(2000, len(labels))
    details["label_errors"] = len(label_errors)
    checks["label_truth_sample"] = not label_errors
    if label_errors:
        failures.extend([{"kind": "label", **x} for x in label_errors[:10]])

    bad_features = await db["graph_labels"].count_documents({
        "$or": [
            {"features.pair_recency_years": {"$lte": 0}},
            {"features.company_recency_years": {"$lte": 0}},
        ]
    })
    details["bad_recency_features"] = bad_features
    checks["no_recency_leakage"] = bad_features == 0
    bad_cpv = await db["graph_labels"].count_documents({
        "candidate_type": "cpv_negative",
        "features.cpv_overlap_count": {"$lte": 0}})
    details["bad_cpv_negatives"] = bad_cpv
    checks["cpv_negatives_have_overlap"] = bad_cpv == 0

    # Temporal split and model run sanity.
    split_counts = {}
    async for r in db["graph_labels"].aggregate([
        {"$group": {"_id": {"year": "$as_of_year", "split": "$split"},
                    "n": {"$sum": 1}}},
        {"$sort": {"_id.year": 1}},
    ]):
        split_counts[f"{r['_id']['year']}:{r['_id']['split']}"] = r["n"]
    details["label_splits"] = split_counts
    checks["train_test_years"] = (
        split_counts.get("2024:train", 0) > 0
        and split_counts.get("2025:test", 0) > 0)

    run = await db["graph_label_runs"].find_one({}, sort=[("created_at", -1)])
    artifact = await load_active_model(db)
    if artifact:
        sample = await db["graph_labels"].find_one(
            {"target": TARGET, "as_of_year": 2025})
        score = predict(artifact["bundle"], sample.get("features") or {})
        validation = artifact.get("validation") or {}
        details["model_artifact"] = {
            "version": artifact.get("version"),
            "status": artifact.get("status"),
            "production_ready": artifact.get("production_ready"),
            "features": len(artifact.get("feature_names") or []),
            "sample_score": round(score, 6),
            "validation_gate": validation.get("validation_gate"),
        }
        checks["model_artifact_loads"] = 0.0 <= score <= 1.0
        checks["model_artifact_not_production"] = (
            artifact.get("production_ready") is False)
        checks["model_validation_present"] = bool(validation)
    else:
        details["model_artifact"] = None
        checks["model_artifact_loads"] = False
        checks["model_artifact_not_production"] = False
        checks["model_validation_present"] = False
    if run:
        details["latest_run"] = {
            "target": run.get("target"),
            "train_year": run.get("train_year"),
            "test_year": run.get("test_year"),
            "test_model": run.get("test_model"),
            "test_calibrated": run.get("test_calibrated"),
            "calibration_gate": run.get("calibration_gate"),
            "test_new_link_model": run.get("test_new_link_model"),
            "test_new_link_logistic": run.get("test_new_link_logistic"),
            "new_link_ranking_gate": run.get("new_link_ranking_gate"),
            "h2_raw": run.get("h2_raw"),
            "h2_calibrated": run.get("h2_calibrated"),
            "h1": run.get("h1"),
            "h2": run.get("h2"),
            "validation_gate": run.get("validation_gate"),
            "probability_gate": run.get("probability_gate"),
            "decision_mode": run.get("decision_mode"),
            "test_prior_pair_rule": run.get("test_prior_pair_rule"),
            "test_prevalence_baseline": run.get("test_prevalence_baseline"),
        }
        checks["run_has_temporal_split"] = bool(
            run.get("validation_period")
            or int(run.get("test_year") or 0) > int(run.get("train_year") or 0))
        checks["run_has_metrics"] = bool(
            run.get("test_model") or run.get("h2_calibrated")
            or run.get("h1"))
    else:
        checks["run_has_temporal_split"] = False
        checks["run_has_metrics"] = False

    ok = all(checks.values())
    report = {
        "ok": ok,
        "checks": checks,
        "details": details,
        "failures": failures[:20],
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
