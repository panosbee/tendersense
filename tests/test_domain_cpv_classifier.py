"""Tests — ντετερμινιστικός CPV domain ταξινομητής (αντικατέστησε το Jina)."""
from bson import ObjectId

from backend.core.ai.domain_detector import _scores_from_cpv_products
from backend.models.catalog import CatalogProduct


def _product(sku: str, cpvs: list[str]) -> CatalogProduct:
    return CatalogProduct(
        user_id=ObjectId(), sku=sku, name=sku, active=True, ai_generated_cpv=cpvs
    )


def test_medical_products_map_to_medical():
    prods = [
        _product("a", ["33141100-1"]),  # γάντια
        _product("b", ["33141200-2"]),  # καθετήρας
    ]
    s = _scores_from_cpv_products(prods)
    assert s["medical_equipment"] == 1.0


def test_pharma_vs_medical_distinction():
    prods = [_product("a", ["33600000-6"]), _product("b", ["33141100-1"])]
    s = _scores_from_cpv_products(prods)
    assert s["pharmaceuticals"] == 0.5
    assert s["medical_equipment"] == 0.5


def test_unknown_cpv_falls_to_root_then_general():
    # 33 root → medical (από DOMAIN_TAXONOMY), χωρίς 3ψήφιο match
    prods = [_product("a", ["33999999-9"])]  # 339 → medical (3ψήφιο)
    s = _scores_from_cpv_products(prods)
    assert s["medical_equipment"] == 1.0
    # χωρίς καθόλου CPV → general_supplies
    prods2 = [_product("b", [])]
    s2 = _scores_from_cpv_products(prods2)
    assert s2["general_supplies"] == 1.0


def test_scores_normalized():
    prods = [_product("a", ["33600000-6"]), _product("b", ["30200000-0"])]
    s = _scores_from_cpv_products(prods)
    total = sum(s.values())
    assert abs(total - 1.0) < 1e-9
    assert s["pharmaceuticals"] == 0.5
    assert s["it_hardware"] == 0.5

def test_construction_products_map_to_construction():
    s = _scores_from_cpv_products([_product("a", ["45200000-9"])])
    assert s["construction"] == 1.0


def test_energy_products_map_to_energy():
    s = _scores_from_cpv_products([_product("a", ["09100000-9"])])
    assert s["energy_fuel"] == 1.0

