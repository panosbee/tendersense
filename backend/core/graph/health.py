"""Internal weekly model-health / readiness report for the unified graph."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.core.graph.model import load_active_model
from backend.core.graph.outcomes import ledger_readiness, readiness

REPORT_COLLECTION = "graph_model_health_reports"
REPORT_KINDS = (
    "segment_validation",
    "hierarchical_v3_experiment",
    "hierarchical_bootstrap",
    "hierarchical_2026H2_partial",
)


def _number(row: dict[str, Any], key: str) -> Any:
    value = row.get(key)
    return round(value, 6) if isinstance(value, float) else value


def _summary(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "pr_auc": _number(row, "pr_auc"),
        "lift_at_10pct": _number(row, "lift_at_10pct"),
        "brier": _number(row, "brier"),
        "constant_brier": _number(row, "constant_brier"),
        "prevalence": _number(row, "prevalence"),
        "n": row.get("n"),
        "segments_checked": row.get("segments_checked"),
        "segments_rank_failed": row.get("segments_rank_failed"),
        "segments_brier_failed": row.get("segments_brier_failed"),
    }


async def _latest(db: Any, kind: str) -> dict[str, Any] | None:
    return await db["graph_label_runs"].find_one(
        {"kind": kind},
        {"segments": 1, "overall": 1, "2025H2": 1, "2026H1": 1,
         "models": 1, "period": 1, "created_at": 1, "kind": 1},
        sort=[("created_at", -1)])


async def build_health_report(db: Any, *, persist: bool = True) -> dict[str, Any]:
    active = await load_active_model(db)
    validation = (active or {}).get("validation") or {}
    feedback = await readiness(db)
    ledger = await ledger_readiness(db)
    win_total = await db["bid_outcomes"].count_documents({})
    win_real = await db["bid_outcomes"].count_documents(
        {"demo": {"$ne": True}})
    win_demo = await db["bid_outcomes"].count_documents({"demo": True})
    participant_total = await db["tender_participants"].count_documents({})
    participant_vat = await db["tender_participants"].count_documents(
        {"vat": {"$nin": [None, ""]}})
    participant_groups = await db["tender_participants"].aggregate([
        {"$group": {"_id": "$source_id", "n": {"$sum": 1},
                    "winners": {"$sum": {"$cond": [{"$eq": ["$status", "winner"]}, 1, 0]}},
                    "nonwinners": {"$sum": {"$cond": [{"$ne": ["$status", "winner"]}, 1, 0]}},
                    "vats": {"$sum": {"$cond": [{"$eq": ["$vat", None]}, 0, 1]}}}},
        {"$match": {"n": {"$gte": 2}}},
    ]).to_list(5000)
    multi_groups = len(participant_groups)
    multi_winners = sum(1 for row in participant_groups if row.get("winners"))
    multi_2vat = sum(1 for row in participant_groups if (row.get("vats") or 0) >= 2)
    multi_2vat_nonwinner = sum(
        1 for row in participant_groups
        if (row.get("vats") or 0) >= 2
        and (row.get("winners") or 0) > 0
        and (row.get("nonwinners") or 0) > 0)
    clean_rows = await db["tender_participants"].aggregate([
        {"$match": {"authority": {"$exists": True, "$nin": [None, ""]},
                    "vat": {"$nin": [None, ""]}}},
        {"$group": {"_id": {"source_id": "$source_id",
                            "authority": "$authority",
                            "cpv2": "$cpv2"},
                    "winners": {"$sum": {"$cond": [{"$eq": ["$status", "winner"]}, 1, 0]}},
                    "nonwinners": {"$sum": {"$cond": [{"$ne": ["$status", "winner"]}, 1, 0]}},
                    "winner_vats": {"$sum": {"$cond": [{"$and": [
                        {"$eq": ["$status", "winner"]},
                        {"$ne": ["$vat", None]}]}, 1, 0]}},
                    "nonwinner_vats": {"$sum": {"$cond": [{"$and": [
                        {"$ne": ["$status", "winner"]},
                        {"$ne": ["$vat", None]}]}, 1, 0]}}}},
        {"$match": {"winners": {"$gt": 0}, "nonwinners": {"$gt": 0},
                    "winner_vats": {"$gt": 0}, "nonwinner_vats": {"$gt": 0}}},
    ]).to_list(5000)
    clean_groups = sum(
        1 for row in clean_rows
        if not str((row.get("_id") or {}).get("authority") or "").isdigit())
    actual_eval = await db["graph_label_runs"].find_one(
        {"kind": "actual_participant_eval_features"},
        {"groups_clean": 1, "groups_usable": 1, "top1_event_accuracy": 1,
         "top3_event_accuracy": 1, "top5_event_accuracy": 1},
        sort=[("created_at", -1)])
    candidate = await db["ml_models"].find_one(
        {"kind": "graph_contract_link_hierarchical", "active": False},
        {"version": 1, "status": 1, "production_ready": 1, "saved_at": 1},
        sort=[("saved_at", -1)])
    latest = {kind: await _latest(db, kind) for kind in REPORT_KINDS}

    seg = latest["segment_validation"] or {}
    seg_rows = seg.get("segments") or {}
    checked = sum(len(rows or []) for rows in seg_rows.values())
    failed = sum(
        1 for rows in seg_rows.values() for row in (rows or [])
        if not (row.get("gate") or {}).get("passed"))
    segment = {
        "period": seg.get("period"),
        "overall_gate": (seg.get("overall") or {}).get("gate"),
        "checked": checked,
        "failed": failed,
        "examples": [
            row.get("name") for rows in seg_rows.values() for row in (rows or [])
            if not (row.get("gate") or {}).get("passed")
        ][:8],
    } if seg else None

    v3 = latest["hierarchical_v3_experiment"] or {}
    bootstrap = latest["hierarchical_bootstrap"] or {}
    h2 = latest["hierarchical_2026H2_partial"] or {}
    candidate_validation = {
        "2025H2": _summary((v3.get("2025H2") or {}).get("hierarchical")),
        "2026H1": _summary((v3.get("2026H1") or {}).get("hierarchical")),
        "bootstrap": {
            "2025H2": (bootstrap.get("2025H2") or {}),
            "2026H1": (bootstrap.get("2026H1") or {}),
        } if bootstrap else None,
        "2026H2_partial": {
            "active": _summary((h2.get("models") or {}).get("active")),
            "hierarchical": _summary((h2.get("models") or {}).get("hierarchical")),
        } if h2 else None,
    }

    production_gate = validation.get("production_gate") or {}
    alerts = []
    if not active:
        alerts.append("no_active_model")
    if not (active or {}).get("production_ready"):
        alerts.append("production_ready_false")
    if not production_gate.get("passed"):
        alerts.append("production_gate_failed")
    if feedback.get("resolved", 0) < feedback.get("needed", 50):
        alerts.append("feedback_outcomes_below_threshold")
    if ledger.get("resolved", 0) < ledger.get("needed", 50):
        alerts.append("ledger_outcomes_below_threshold")
    if win_real < 50:
        alerts.append("real_win_outcomes_below_threshold")
    if actual_eval and actual_eval.get("groups_clean") is not None:
        clean_groups = int(actual_eval.get("groups_clean") or 0)
    if clean_groups < 50:
        alerts.append("actual_participant_coverage_low")
    if not actual_eval or (actual_eval.get("groups_usable") or 0) < 50:
        alerts.append("actual_participant_eval_usable_low")
    if segment and segment.get("failed"):
        alerts.append("segment_calibration_failures")
    if candidate:
        alerts.append("candidate_not_active")
    if v3:
        c25 = ((v3.get("2025H2") or {}).get("hierarchical") or {})
        c26 = ((v3.get("2026H1") or {}).get("hierarchical") or {})
        if c25 and c26 and c26.get("pr_auc", 0) > c25.get("pr_auc", 0):
            alerts.append("candidate_period_gain_not_confirmed")

    report = {
        "kind": "graph_model_health",
        "generated_at": datetime.now(timezone.utc),
        "period": datetime.now(timezone.utc).strftime("%Y-W%W"),
        "status": "red" if alerts else "green",
        "active_model": {
            "version": (active or {}).get("version"),
            "status": (active or {}).get("status"),
            "production_ready": bool((active or {}).get("production_ready")),
            "validation_period": validation.get("validation_period"),
            "validation_gate": validation.get("validation_gate"),
            "production_gate": production_gate,
        } if active else None,
        "candidate_model": {
            "version": (candidate or {}).get("version"),
            "status": (candidate or {}).get("status"),
            "production_ready": bool((candidate or {}).get("production_ready")),
            "saved_at": (candidate or {}).get("saved_at"),
        } if candidate else None,
        "outcomes": {
            "feedback": feedback,
            "ledger": ledger,
            "win_outcomes": {
                "total": win_total,
                "real": win_real,
                "demo": win_demo,
                "needed": 50,
            },
            "participants": {
                "total": participant_total,
                "with_vat": participant_vat,
                "multi_groups": multi_groups,
                "multi_with_winner": multi_winners,
                "multi_with_2vat": multi_2vat,
                "multi_with_2vat_and_nonwinner": multi_2vat_nonwinner,
                "clean_groups": clean_groups,
                "needed_clean_groups": 50,
                "actual_eval": actual_eval,
            },
        },
        "segment_validation": segment,
        "candidate_validation": candidate_validation,
        "alerts": alerts,
        "promotion": {
            "allowed": False,
            "reasons": [
                "segment calibration failures" if segment and segment.get("failed") else None,
                "outcomes below threshold" if (
                    feedback.get("resolved", 0) < feedback.get("needed", 50)
                    or ledger.get("resolved", 0) < ledger.get("needed", 50)
                    or win_real < 50
                ) else None,
                "actual participant coverage below threshold" if clean_groups < 50 else None,
                "actual participant evaluation below 50 usable groups" if (
                    not actual_eval or (actual_eval.get("groups_usable") or 0) < 50
                ) else None,
                "2026H2 incomplete" if not production_gate.get("passed") else None,
            ],
        },
    }
    report["promotion"]["reasons"] = [
        reason for reason in report["promotion"]["reasons"] if reason
    ]
    if persist:
        await db[REPORT_COLLECTION].insert_one(dict(report))
    return report


__all__ = ["REPORT_COLLECTION", "build_health_report"]
