from __future__ import annotations

import io
import re
from datetime import datetime, timezone
from typing import Any

from docx import Document
from docx.shared import Pt


def _strip_md(text: str) -> str:
    return re.sub(r"^#{1,4}\s+", "", text or "", flags=re.MULTILINE).replace("**", "")


def build_bid_proposal_docx(*, authority: str, company: str,
                            tender_title: str, sections: list[dict[str, Any]],
                            deadline: Any = None,
                            compliance_summary: str = "") -> tuple[bytes, str]:
    doc = Document()
    doc.add_heading("ΤΕΧΝΙΚΗ ΠΡΟΣΦΟΡΑ", level=1)
    doc.add_paragraph(f"Προς: {authority or '—'}")
    doc.add_paragraph(f"Από: {company or '—'}")
    doc.add_paragraph(f"Διαγωνισμός: {tender_title or '—'}")
    if deadline:
        doc.add_paragraph(f"Προθεσμία: {str(deadline)[:10]}")
    if compliance_summary:
        p = doc.add_paragraph(compliance_summary)
        p.runs[0].italic = True
    for section in sections:
        doc.add_heading(section.get("title") or section.get("section_key") or "", level=2)
        body = _strip_md(str(section.get("body_md") or ""))
        for line in body.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith(("- ", "* ")):
                doc.add_paragraph(line[2:], style="List Bullet")
            else:
                doc.add_paragraph(line)
        citations = section.get("citations") or []
        if citations:
            labels = []
            for citation in citations:
                label = citation.get("label") or ""
                page = citation.get("page_number")
                labels.append(label + (f" (σελ. {page})" if page else ""))
            note = doc.add_paragraph("Πηγές: " + ", ".join(labels))
            for run in note.runs:
                run.font.size = Pt(8)
    note = doc.add_paragraph(
        "Το παρόν παραδοτέο παράγεται από εγκεκριμένη εταιρική γνώση και απαιτεί "
        "υπογραφή/έγκριση των εξουσιοδοτημένων στελεχών πριν την υποβολή.")
    note.runs[0].bold = True
    buf = io.BytesIO()
    doc.save(buf)
    filename = f"bid_proposal_{datetime.now(timezone.utc).strftime('%Y%m%d')}.docx"
    return buf.getvalue(), filename
