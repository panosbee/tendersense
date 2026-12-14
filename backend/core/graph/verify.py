"""Pure data-accuracy checks for unified graph edges and labels."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from backend.core.graph.schema import authority_node, company_node


def _day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value:
        try:
            return datetime.fromisoformat(
                str(value).replace("Z", "+00:00")).date()
        except ValueError:
            return None
    return None


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _cpvs(doc: dict[str, Any]) -> list[str]:
    out = set()
    for obj in doc.get("objects") or []:
        if isinstance(obj, dict):
            out.update(str(c) for c in (obj.get("cpvs") or []) if c)
    return sorted(out)


def verify_contract_edge(edge: dict[str, Any],
                         contract: dict[str, Any]) -> list[str]:
    """Return human-readable mismatches; empty means exact on checked fields."""
    errors: list[str] = []
    props = edge.get("properties") or {}
    if str(props.get("adam") or "") != str(contract.get("adam") or ""):
        errors.append("adam")
    if edge.get("source_id") != contract.get("adam"):
        errors.append("source_id")
    vat = None
    for contractor in contract.get("contractors") or []:
        if company_node(contractor.get("vat_number")) == edge.get("src"):
            vat = contractor.get("vat_number")
            break
    if not vat:
        errors.append("contractor_vat")
    expected_authority = authority_node(
        contract.get("organization_name") or contract.get("organization_vat"))
    if expected_authority != edge.get("dst"):
        errors.append("authority")
    if _day(edge.get("valid_from")) != _day(contract.get("contract_signed_date")):
        errors.append("signed_date")
    expected_value = (_num(contract.get("total_cost_without_vat"))
                      or _num(contract.get("contract_budget")))
    actual_value = _num(props.get("value_eur"))
    if expected_value is not None and actual_value is not None:
        if abs(expected_value - actual_value) > 0.01:
            errors.append("value")
    expected_cpvs = _cpvs(contract)
    actual_cpvs = sorted({str(c) for c in (props.get("cpvs") or [])})
    if expected_cpvs and actual_cpvs != expected_cpvs:
        errors.append("cpvs")
    return errors


def verify_label_row(row: dict[str, Any], target_contracts: set[tuple[str, str]],
                     other_contracts: set[tuple[str, str]]) -> list[str]:
    """Check label truth for one (company, authority, year) row."""
    errors: list[str] = []
    pair = (str(row.get("src") or ""), str(row.get("dst") or ""))
    if row.get("label") == 1 and pair not in target_contracts:
        errors.append("positive_without_target_contract")
    if row.get("label") == 0 and pair in target_contracts:
        errors.append("negative_with_target_contract")
    if row.get("label") not in (0, 1):
        errors.append("invalid_label")
    features = row.get("features") or {}
    for key in ("pair_recency_years", "company_recency_years"):
        value = features.get(key)
        if value is not None and value <= 0 and value != 0:
            errors.append(f"bad_{key}")
    if row.get("label") == 0 and pair not in target_contracts and pair not in other_contracts:
        if row.get("candidate_type") == "hard_negative":
            errors.append("hard_negative_without_history")
    if row.get("candidate_type") == "cpv_negative":
        if float(features.get("cpv_overlap_count") or 0) <= 0:
            errors.append("cpv_negative_without_overlap")
    return errors
