from __future__ import annotations

from backend.core.bid_proposal.export import build_bid_proposal_docx


def test_build_bid_proposal_docx():
    content, filename = build_bid_proposal_docx(
        authority="?????",
        company="BYTE",
        tender_title="?????????",
        sections=[{
            "title": "??????? ????",
            "body_md": "????????? ????? [CO-1]",
            "citations": [{"label": "CO-1", "page_number": 3, "quote": "evidence"}],
        }],
    )
    assert content[:2] == b"PK"
    assert filename.startswith("bid_proposal_")
    assert filename.endswith(".docx")
