from backend.core.ingestion.normalizer import _coerce_drafts
from backend.core.ingestion.canonicalizer import _coerce as canonical_coerce


def test_construction_defaults_to_service_kind():
    drafts = _coerce_drafts({"products": [{"name": "Κατασκευές κτιρίων",
                                             "description": "Δημόσια έργα και οδοποιία"}]})
    assert drafts and drafts[0].kind == "service"


def test_product_defaults_to_product_kind():
    drafts = _coerce_drafts({"products": [{"name": "Γάζα αποστειρωμένη",
                                             "description": "Ιατρικό αναλώσιμο"}]})
    assert drafts and drafts[0].kind == "product"


def test_canonicalizer_infers_service_kind():
    drafts = canonical_coerce({"products": [{"name": "Υπηρεσίες συντήρησης",
                                              "description": "Τεχνική υποστήριξη"}]})
    assert drafts and drafts[0].kind == "service"
