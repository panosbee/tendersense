"""InvestSense — export AI briefs σε Word (.docx) με branding (Φάση 5 #48)."""
from __future__ import annotations

import io
import re
from datetime import datetime, timezone
from typing import Any

_BRAND = "InvestSense"
_DISCLAIMER = ("InvestSense — AI draft από τα δεδομένα μας. Απαιτείται "
               "έλεγχος/έγκριση αναλυτή πριν από οποιαδήποτε χρήση. "
               "ΔΕΝ αποτελεί επενδυτική συμβουλή.")


def _add_rich(paragraph: Any, text: str) -> None:
    """**bold** → πραγματικά bold runs (απλό inline markdown)."""
    for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        if not part:
            continue
        run = paragraph.add_run(part)
        if i % 2 == 1:
            run.bold = True


def brief_to_docx(title: str, markdown: str, *,
                  subtitle: str | None = None) -> bytes:
    """Markdown brief → branded .docx (headings, bullets, bold, disclaimer)."""
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    doc.add_heading(title, level=0)
    p = doc.add_paragraph()
    run = p.add_run((subtitle or _BRAND) + " · "
                    + datetime.now(timezone.utc).strftime("%d/%m/%Y"))
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x63, 0x66, 0xF1)

    for raw in (markdown or "").splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("### "):
            doc.add_heading(stripped[4:].strip(), level=3)
        elif stripped.startswith("## "):
            doc.add_heading(stripped[3:].strip(), level=2)
        elif stripped.startswith("# "):
            doc.add_heading(stripped[2:].strip(), level=1)
        elif stripped.startswith(("- ", "* ", "\u2022 ")):
            _add_rich(doc.add_paragraph(style="List Bullet"),
                      stripped[2:].strip())
        elif re.match(r"^\d+[.)]\s", stripped):
            _add_rich(doc.add_paragraph(style="List Number"),
                      re.sub(r"^\d+[.)]\s+", "", stripped))
        else:
            _add_rich(doc.add_paragraph(), stripped)

    p = doc.add_paragraph()
    run = p.add_run(_DISCLAIMER)
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x9C, 0xA3, 0xAF)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
