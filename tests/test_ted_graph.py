"""TED graph parser tests (no network)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from bson import ObjectId

from backend.core.investsense import ted_graph as tg
from backend.core.investsense.ted_graph import parse_ted_xml

XML = """<ContractAwardNotice
 xmlns="urn:oasis:names:specification:ubl:schema:xsd:ContractAwardNotice-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
 xmlns:efac="http://data.europa.eu/p27/eforms-ubl-extension-aggregate-components/1"
 xmlns:efbc="http://data.europa.eu/p27/eforms-ubl-extension-basic-components/1">
 <cac:ProcurementProject><cbc:Name>Test TED notice</cbc:Name>
  <cac:MainCommodityClassification>
   <cbc:ItemClassificationCode>48000000</cbc:ItemClassificationCode>
  </cac:MainCommodityClassification>
 </cac:ProcurementProject>
 <efac:Organizations><efac:Organization><efac:Company>
  <cac:PartyIdentification><cbc:ID schemeName="organization">ORG-1</cbc:ID></cac:PartyIdentification>
  <cac:PartyName><cbc:Name>Test Buyer</cbc:Name></cac:PartyName>
  <cac:PostalAddress><cbc:CityName>Athens</cbc:CityName>
   <cac:Country><cbc:IdentificationCode>GRC</cbc:IdentificationCode></cac:Country>
  </cac:PostalAddress>
  <cac:PartyLegalEntity><cbc:CompanyID>123</cbc:CompanyID></cac:PartyLegalEntity>
 </efac:Company></efac:Organization></efac:Organizations>
 <cac:ContractingParty><cac:Party>
  <cac:PartyIdentification><cbc:ID schemeName="organization">ORG-1</cbc:ID></cac:PartyIdentification>
 </cac:Party></cac:ContractingParty>
</ContractAwardNotice>"""


def test_parse_ted_xml_buyer_title_cpv():
    d = parse_ted_xml(XML)
    assert d["title"] == "Test TED notice"
    assert d["buyer_name"] == "Test Buyer"
    assert d["buyer_country"] == "GRC"
    assert d["cpv_codes"] == ["48000000"]

class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.updates = []

    async def find_one(self, query, projection=None):
        if "$or" in query:
            return None
        for d in self.docs:
            if all(d.get(k) == v for k, v in query.items()
                   if not isinstance(v, dict)):
                return d
        return None

    async def update_one(self, query, update, upsert=False, **kw):
        self.updates.append((query, update))
        return SimpleNamespace(modified_count=1, upserted_id="x")


class _Db(dict):
    def __getattr__(self, name):
        return self[name]


@pytest.mark.asyncio
async def test_accept_ted_review_writes_verified_link():
    review = _Col([{
        "_id": "review1", "kind": "ted_tender_link", "status": "pending",
        "ted_publication_number": "735034-2026", "tender_id": "507f1f77bcf86cd799439011",
        "score": 0.82,
    }])
    links = _Col()
    db = _Db({"graph_review_queue": review, tg.LINKS: links})

    ok = await tg.decide_ted_review(db, "review1", accept=True,
                                    decided_by="admin")
    assert ok is True
    assert review.updates[0][1]["$set"]["status"] == "approved"
    assert links.updates[0][1]["$set"]["source"] == "ted_fuzzy_reviewed"
    assert links.updates[0][1]["$set"]["tender_id"] == "507f1f77bcf86cd799439011"


@pytest.mark.asyncio
async def test_build_ted_chain_uses_reviewed_link():
    oid = ObjectId("507f1f77bcf86cd799439011")
    notices = _Col([{
        "publication_number": "735034-2026", "title": "TED title",
        "buyer_name": "Buyer", "cpv_codes": ["48000000"],
        "html_url": "https://ted.example/1",
    }])
    tenders = _Col([{"_id": oid, "title": "Reviewed tender"}])
    links = _Col([{"ted_publication_number": "735034-2026",
                   "tender_id": str(oid), "review_id": "review1",
                   "score": 0.82}])
    db = _Db({"ted_notices": notices, "tenders": tenders, tg.LINKS: links})

    out = await tg.build_ted_chain(db, "735034-2026")
    same = [e for e in out["edges"] if e["relation"] == "SAME_AS"]
    assert same and same[0]["source"] == "human_reviewed"
    assert same[0]["confidence"] == 1.0
    assert any(n["type"] == "tender" and n["label"] == "Reviewed tender"
               for n in out["nodes"])
