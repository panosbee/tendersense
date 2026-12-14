"""Tests for the additive unified graph edge layer."""
from __future__ import annotations

import pytest

from backend.core.graph.adapters import (
    from_chain,
    from_contract,
    from_dark,
    from_group,
    from_invest_signal,
    from_market,
    from_project,
    from_semantic,
    from_tender,
)
from backend.core.graph.query import current_filter, serialize, tenant_filter
from backend.core.graph.schema import (
    authority_node,
    build_edge,
    company_node,
    edge_key,
    tender_node,
)


def test_canonical_nodes():
    assert company_node("094289349") == "company:094289349"
    assert company_node("bad") is None
    assert authority_node("ΠΕΡ.ΓΕΝ. ΝΟΣΟΚΟΜΕΙΟ ΠΕΙΡΑΙΩΣ") == (
        "authority:περ.γεν. νοσοκομειο πειραιως")
    assert tender_node("kimdis", "26PROC1") == "tender:kimdis:26PROC1"


def test_chain_edge_preserves_event_time():
    doc = {
        "src": {"type": "tender", "id": "tender:old", "label": "Tender"},
        "dst": {"type": "company", "id": "company:094289349",
                "label": "Company"},
        "relation": "AWARDED_TO", "source": "tenders",
        "source_id": "26PROC1", "source_url": "https://example.test/t",
        "valid_from": "2026-01-01T00:00:00+00:00",
        "observed_at": "2026-01-02T00:00:00+00:00",
        "status": "current", "confidence": 1.0,
    }
    edge = from_chain(doc)
    assert edge["src"] == "tender:tenders:26PROC1"
    assert edge["dst"] == "company:094289349"
    assert edge["temporal_quality"] == "event"
    assert edge["source_tier"] == "A"
    assert edge["status"] == "observed"
    assert edge_key(edge)


def test_chain_superseded_status():
    doc = {
        "src": {"type": "tender", "id": "tender:1"},
        "dst": {"type": "company", "id": "company:094289349"},
        "relation": "AWARDED_TO", "status": "superseded",
        "valid_from": "2026-01-01T00:00:00+00:00",
    }
    assert from_chain(doc)["status"] == "superseded"


def test_market_edge_is_snapshot():
    doc = {
        "src_kind": "company", "src_key": "094289349",
        "src_label": "Company", "dst_kind": "authority",
        "dst_key": "authority", "dst_label": "ΑΡΧΗ",
        "relation": "AWARDED_TO", "source": "kimdis_contracts",
        "first_at": "2025-01-01T00:00:00+00:00",
        "last_at": "2026-01-01T00:00:00+00:00",
        "built_at": "2026-10-28T00:00:00+00:00",
        "total_eur": 100.0, "n_contracts": 1,
    }
    edge = from_market(doc)
    assert edge["src"] == "company:094289349"
    assert edge["dst"].startswith("authority:")
    assert edge["relation"] == "SUPPLIED_TO"
    assert edge["temporal_quality"] == "aggregate"
    assert edge["granularity"] == "aggregate"
    assert edge["properties"]["total_eur"] == 100.0


def test_tender_graph_edge():
    doc = {
        "src_kind": "tender", "src_key": "kimdis:26PROC1",
        "src_label": "Tender", "dst_kind": "cpv", "dst_key": "30",
        "dst_label": "30", "relation": "TENDER_CPV",
        "source": "tender_graph", "built_at": "2026-10-28T00:00:00+00:00",
    }
    edge = from_tender(doc)
    assert edge["src"] == "tender:kimdis:26PROC1"
    assert edge["dst"] == "cpv:30"
    assert edge["temporal_quality"] == "snapshot"
    dated = from_tender(doc, {"kimdis:26PROC1": "2026-01-01T00:00:00+00:00"})
    assert dated["temporal_quality"] == "event"
    assert dated["valid_from"] is not None


def test_semantic_edge_is_inferred_tier_d():
    doc = {
        "src_type": "organization", "src_canonical": "νοσοκομειο",
        "src_text": "Νοσοκομείο", "dst_type": "product",
        "dst_canonical": "εξοπλισμος", "dst_text": "Εξοπλισμός",
        "relation": "PROCURES", "confidence": 0.9,
        "extracted_at": "2026-09-23T19:28:13+00:00",
        "source_id": "2026DIAB1", "doc_kind": "deliberation",
        "model": "deepseek-flash",
    }
    edge = from_semantic(doc)
    assert edge["src"].startswith("entity:organization:")
    assert edge["dst"].startswith("entity:product:")
    assert edge["status"] == "inferred"
    assert edge["source_tier"] == "D"


def test_group_edge_is_org_scoped_and_honest():
    parent = {"key": "parent", "vat": "094289349", "org_id": "o1"}
    doc = {"key": "child", "vat": None, "org_id": "o1",
           "entity_type": "participation", "parent_key": "parent",
           "verification_status": "unverified", "ownership_pct": 20}
    edge = from_group(doc, parent)
    assert edge["tenant_scope"] == "org"
    assert edge["org_id"] == "o1"
    assert edge["status"] == "hypothesis"
    assert edge["relation"] == "PARTICIPATION_IN"
    with pytest.raises(ValueError):
        build_edge(src="a:1", dst="b:1", relation="X",
                   tenant_scope="org")


def test_dark_name_only_is_hypothesis():
    doc = {"_id": "d1", "source_type": "telegram",
           "source_url": "https://t.me/x/1", "text": "mention",
           "linked_entities": [{"name": "Company X", "kind": "organization",
                                "afm": ""}],
           "published_at": "2026-10-01T00:00:00+00:00",
           "collected_at": "2026-10-01T00:00:00+00:00"}
    edges = from_dark(doc)
    assert len(edges) == 1
    assert edges[0]["status"] == "hypothesis"
    assert edges[0]["source_tier"] == "C"


def test_invest_signal_link():
    doc = {"source": "espa", "source_id": "s1",
           "linked_to_project": "ops:1", "link_confidence": 0.9,
           "link_method": "identifier", "observed_at": "2026-01-01T00:00:00+00:00"}
    edge = from_invest_signal(doc)
    assert edge["src"] == "signal:espa:s1"
    assert edge["dst"] == "project:ops:1"
    assert edge["status"] == "observed"


def test_project_stage_edges():
    doc = {"key": "ops:1", "stage_history": [
        {"stage": "included", "date": "2026-01-01T00:00:00+00:00",
         "source": "funding_calls", "source_id": "f1", "title": "T"}]}
    edges = from_project(doc)
    assert {e["relation"] for e in edges} == {"HAS_STAGE", "HAS_DOCUMENT"}
    assert all(e["temporal_quality"] == "event" for e in edges)


def test_edge_key_is_stable_for_same_source_snapshot():
    a = build_edge(src="company:094289349", dst="authority:x",
                   relation="AWARDED_TO", source="kimdis_contracts",
                   temporal_quality="snapshot", observed_at="2026-01-01T00:00:00+00:00")
    b = build_edge(src="company:094289349", dst="authority:x",
                   relation="AWARDED_TO", source="kimdis_contracts",
                   temporal_quality="snapshot", observed_at="2026-01-03T00:00:00+00:00")
    assert edge_key(a) == edge_key(b)
    c = build_edge(src="company:094289349", dst="authority:x",
                   relation="AWARDED_TO", source="kimdis_contracts",
                   valid_from="2026-01-02T00:00:00+00:00",
                   temporal_quality="event")
    assert edge_key(c) != edge_key(a)

def test_tenant_filter_public_and_org():
    assert tenant_filter(None) == {"tenant_scope": "public"}
    f = tenant_filter("org1")
    assert f["$or"][1] == {"org_id": "org1"}


def test_as_of_filter_is_temporal():
    f = current_filter(as_of="2026-01-01", org_id="org1")
    assert any("observed_at" in x for x in f["$and"])


def test_serialize_object_id_and_datetime():
    from bson import ObjectId
    from datetime import datetime, timezone

    out = serialize({"org_id": ObjectId("6ac28914dc243d4b9765f87c"),
                     "at": datetime(2026, 1, 1, tzinfo=timezone.utc)})
    assert isinstance(out["org_id"], str)
    assert out["at"].startswith("2026-01-01")

def test_llm_project_link_is_hypothesis():
    doc = {"source": "athex", "source_id": "s2",
           "linked_to_project": "ops:2", "link_confidence": 0.9,
           "link_method": "llm", "observed_at": None,
           "first_seen": "2026-01-01T00:00:00+00:00"}
    edge = from_invest_signal(doc)
    assert edge["status"] == "hypothesis"
    assert edge["valid_from"] is not None

def test_canonical_key_ignores_source_but_identity_does_not():
    a = build_edge(src="company:094289349", dst="authority:x",
                   relation="SUPPLIED_TO", source="kimdis_contracts",
                   temporal_quality="aggregate",
                   valid_from="2026-01-01T00:00:00+00:00",
                   granularity="aggregate")
    b = build_edge(src="company:094289349", dst="authority:x",
                   relation="SUPPLIED_TO", source="other_source",
                   temporal_quality="aggregate",
                   valid_from="2026-01-01T00:00:00+00:00",
                   granularity="aggregate")
    assert a["canonical_key"] == b["canonical_key"]
    assert a["identity_key"] != b["identity_key"]

def test_chain_award_uses_award_date_not_build_time():
    doc = {
        "src": {"type": "award", "id": "award:ADA1", "label": "ADA1"},
        "dst": {"type": "company", "id": "company:094289349"},
        "relation": "AWARDED_TO", "status": "current",
        "valid_from": "2026-10-24T00:00:00+00:00",
        "source": "tender_awards",
    }
    edge = from_chain(doc, {"ADA1": "2026-03-26T00:00:00+00:00"})
    assert edge["valid_from"].isoformat().startswith("2026-03-26")


def test_contract_award_is_historical_event():
    doc = {
        "adam": "24SYMV1", "contract_signed_date": "2024-08-28T00:00:00+00:00",
        "organization_name": "TEST AUTHORITY",
        "organization_vat": "090273987",
        "contractors": [{"vat_number": "099356797", "name": "TEST CONTRACTOR"}],
        "objects": [{"cost_without_vat": 5650, "cpvs": ["79950000-8"]}],
        "created_at": "2026-10-01T00:00:00+00:00",
    }
    edges = from_contract(doc)
    assert len(edges) == 1
    edge = edges[0]
    assert edge["relation"] == "AWARDED_CONTRACT_TO"
    assert edge["src"] == "company:099356797"
    assert edge["valid_from"].isoformat().startswith("2024-08-28")
    assert edge["temporal_quality"] == "event"
    assert edge["properties"]["value_eur"] == 5650


def test_contract_duplicate_contractor_is_deduped():
    doc = {
        "adam": "X1", "contract_signed_date": "2024-01-01T00:00:00+00:00",
        "organization_name": "TEST AUTHORITY",
        "contractors": [
            {"vat_number": "099356797", "name": "A"},
            {"vat_number": "099356797", "name": "A duplicate"},
        ],
        "objects": [{"cpvs": ["30100000"]}],
    }
    assert len(from_contract(doc)) == 1



def test_snapshot_edge_key_stable_when_content_changes():
    a = build_edge(src="company:094289349", dst="authority:x",
                   relation="SUPPLIED_TO", source="kimdis_contracts",
                   temporal_quality="aggregate",
                   valid_from="2026-01-01T00:00:00+00:00",
                   granularity="aggregate",
                   properties={"total_eur": 10})
    b = build_edge(src="company:094289349", dst="authority:x",
                   relation="SUPPLIED_TO", source="kimdis_contracts",
                   temporal_quality="aggregate",
                   valid_from="2026-02-01T00:00:00+00:00",
                   granularity="aggregate",
                   properties={"total_eur": 20})
    assert a["edge_key"] == b["edge_key"]
    assert a["content_hash"] != b["content_hash"]


def test_semantic_edges_keep_distinct_source_evidence():
    def make(source_id):
        return build_edge(src="entity:organization:a", dst="entity:product:b",
                          relation="PROCURES", domain="semantic",
                          source="market_edges", source_id=source_id,
                          temporal_quality="extraction",
                          granularity="claim",
                          observed_at="2026-01-01T00:00:00+00:00")
    a = make("doc-1")
    b = make("doc-2")
    assert a["edge_key"] != b["edge_key"]
    assert a["canonical_key"] == b["canonical_key"]
