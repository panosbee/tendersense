"""Tests: Ontology Runtime (pure — catalogs + preconditions!)."""
from __future__ import annotations

from backend.core.investsense.runtime import (action_catalog,
                                              function_catalog)


def test_function_catalog() -> None:
    cat = function_catalog()
    names = {f["name"] for f in cat}
    for must in ("distress_probability", "hidden_concentration",
                 "propagate_shock", "resolve_object"):
        assert must in names
    assert len(cat) >= 8


def test_action_catalog() -> None:
    cat = action_catalog()
    names = {a["name"] for a in cat}
    assert "approve_bid" in names
    assert "record_outcome" in names
    for a in cat:
        assert a["preconditions"] >= 1  # ΟΛΑ τα actions: preconditions!


def test_every_function_has_handler() -> None:
    from backend.core.investsense.runtime import FUNCTIONS

    for name, spec in FUNCTIONS.items():
        assert callable(spec["handler"]), name
        assert spec["description"], name


def test_every_action_has_execute_and_pre() -> None:
    from backend.core.investsense.runtime import ACTIONS

    for name, spec in ACTIONS.items():
        assert callable(spec["execute"]), name
        assert spec["preconditions"], name
        for pre in spec["preconditions"]:
            assert callable(pre), name
