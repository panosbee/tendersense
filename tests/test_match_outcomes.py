"""Tests για auto-outcome closer (AΦΜ × ΚΗΜΔΗΣ)."""
from __future__ import annotations

from backend.core.company_bi.outcomes import decide_outcome, link_auction_keys


def test_link_auction_keys() -> None:
    sid, keys = link_auction_keys({
        "adam": "25AWRD1",
        "refs": {"notice_adam": "26PROC9", "contract_adam": ["26SYMV1", "26SYMV2"]},
    })
    assert sid == "26PROC9"
    assert keys == ["26SYMV1", "26SYMV2"]
    sid2, keys2 = link_auction_keys({"adam": "x", "refs": {"notice_adam": None}})
    assert sid2 is None and keys2 == []
    sid3, keys3 = link_auction_keys({"refs": {"contract_adam": "single"}})
    assert sid3 is None and keys3 == ["single"]


def _contract(adam: str, contractors: list[dict], **extra):
    return {"adam": adam, "contractors": contractors, "cancelled": False, **extra}


def test_won_when_user_vat_matches() -> None:
    contracts = [
        _contract("C1", [{"vat_number": "999", "name": "Άλλος"}]),
        _contract("C2", [{"vat_number": "111", "name": "ΕΜΑΣ"}],
                  contract_budget=1000),
    ]
    out = decide_outcome(contracts, "111")
    assert out["outcome"] == "won"
    assert out["contract_adam"] == "C2"
    assert out["value_eur"] == 1000.0


def test_awarded_elsewhere_uses_first_active_contractor() -> None:
    contracts = [
        _contract("C0", [{"vat_number": "222", "name": "Ακυρωμένος"}]),
        _contract("C1", [{"vat_number": "999", "name": "Νικητής"}],
                  total_cost_without_vat=500),
    ]
    contracts[0]["cancelled"] = True
    out = decide_outcome(contracts, "111")
    assert out["outcome"] == "awarded_elsewhere"
    assert out["winner_vat"] == "999"
    assert out["value_eur"] == 500.0


def test_none_without_contracts_or_vat() -> None:
    assert decide_outcome([], "111") is None
    assert decide_outcome([_contract("C1", [{"vat_number": "111"}])], None) is None
    assert decide_outcome([_contract("C1", [])], "111") is None


def test_cancelled_only_contracts_return_none() -> None:
    c = _contract("C1", [{"vat_number": "111"}])
    c["cancelled"] = True
    assert decide_outcome([c], "111") is None


def test_vat_whitespace_tolerated() -> None:
    out = decide_outcome([_contract("C1", [{"vat_number": " 111 ", "name": "X"}])], "111")
    assert out["outcome"] == "won"
