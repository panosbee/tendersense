"""Word reports for CPV categories — template-compatible 7-row tables."""

from __future__ import annotations

import io
from collections import OrderedDict
from typing import Any

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor

_ROW_LABELS = [
    "ΗΜΕΡΟΜΗΝΙΑ κ ΑΝΤΙΚΕΙΜΕΝΟ ΔΙΑΓΩΝΙΣΜΟΥ",
    "ΔΙΟΡΓΑΝΩΤΗΣ ΔΙΑΓΩΝΙΣΜΟΥ",
    "ΠΡΟΥΠ/ΣΜΟΣ",
    "ΕΙΔΟΣ",
    "ΤΟΠΟΣ-ΧΡΟΝΟΣ ΔΙΑΓΩΝΙΣΜΟΥ",
    "ΠΛΗΡΟΦΟΡΙΕΣ - ΕΝΤΥΠΑ",
    "ΠΑΡΑΠΟΜΠΗ",
]
_KIND_TITLES = {
    "tenders": "Τρέχοντες Διαγωνισμοί",
    "deliberations": "Δημόσιες Διαβουλεύσεις",
    "ted": "TED (ελληνικά)",
}
_KIND_LABELS = {
    "tenders": "Προκήρυξη",
    "deliberations": "Διαβούλευση",
    "ted": "TED",
}


def _eur(value: Any) -> str:
    try:
        return f"{float(value):,.2f} EUR (εξαιρ. ΦΠΑ)".replace(",", ".")
    except (TypeError, ValueError):
        return "—"


def _date(value: Any) -> str:
    if not value:
        return "—"
    text = str(value).replace("T", " ")
    return text[:16]


def _short(value: Any, limit: int = 220) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _row_values(row: dict[str, Any], kind: str) -> list[str]:
    return [
        f"{_date(row.get('published_at') or row.get('deadline'))} "
        f"{_short(row.get('title'))}".strip(),
        _short(row.get("authority") or row.get("source_label")),
        _eur(row.get("value_eur")),
        _KIND_LABELS.get(kind, "—"),
        _date(row.get("deadline") or row.get("published_at")),
        row.get("url") or "—",
        " · ".join(str(x) for x in (
            row.get("source_id"), row.get("source_label")) if x) or "—",
    ]


def _add_pair_table(doc: Document, rows: list[dict[str, Any]],
                    kind: str) -> None:
    table = doc.add_table(rows=len(_ROW_LABELS), cols=3)
    table.style = "Table Grid"
    for index, label in enumerate(_ROW_LABELS):
        cell = table.rows[index].cells[0]
        cell.text = label
        for paragraph in cell.paragraphs:
            for run in paragraph.runs:
                run.bold = True
                run.font.size = Pt(7)
    for col, row in enumerate(rows, start=1):
        values = _row_values(row, kind)
        for index, value in enumerate(values):
            cell = table.rows[index].cells[col]
            cell.text = str(value)
            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(7)
    widths = [4.2, 10.5, 10.5]
    for row in table.rows:
        for index, width in enumerate(widths):
            row.cells[index].width = Cm(width)
    doc.add_paragraph()


def _group_rows(rows: list[dict[str, Any]]) -> OrderedDict[str, list[dict]]:
    groups: OrderedDict[str, list[dict]] = OrderedDict()
    for row in rows:
        region = str(row.get("region") or "Λοιπά").strip() or "Λοιπά"
        groups.setdefault(region, []).append(row)
    return groups


def _add_rows(doc: Document, rows: list[dict], kind: str) -> None:
    if not rows:
        doc.add_paragraph("Δεν βρέθηκαν εγγραφές.")
        return
    for region, group in _group_rows(rows).items():
        doc.add_heading(region, level=2)
        for start in range(0, len(group), 2):
            _add_pair_table(doc, group[start:start + 2], kind)


def build_category_docx(
    report: dict[str, Any], kind: str = "tenders",
) -> bytes:
    kind = kind if kind in _KIND_TITLES else "tenders"
    profile = report.get("profile") or {}
    section_data = (report.get("sections") or {}).get(kind) or {}
    with_value = section_data.get("with_value") or []
    no_value = section_data.get("no_value") or []

    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = (
        section.page_height, section.page_width)
    section.left_margin = Cm(1.1)
    section.right_margin = Cm(1.1)
    section.top_margin = Cm(1.1)
    section.bottom_margin = Cm(1.1)

    title = doc.add_heading(profile.get("name") or "CPV Report", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph()
    run = p.add_run("TenderSense · " + _KIND_TITLES[kind])
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(71, 85, 105)
    doc.add_paragraph(
        f"Ημερομηνία: {_date(report.get('generated_at'))} · "
        f"Περίοδος: τελευταίες {profile.get('recent_days') or 30} ημέρες · "
        f"Όριο: {_eur(profile.get('min_value_eur'))} · "
        f"CPV: {', '.join(profile.get('cpv_prefixes') or []) or '—'}"
    )

    summary = doc.add_table(rows=1, cols=2)
    summary.style = "Table Grid"
    summary.rows[0].cells[0].text = "Με αξία"
    summary.rows[0].cells[1].text = "Χωρίς αξία"
    count_row = summary.add_row()
    count_row.cells[0].text = str(len(with_value))
    count_row.cells[1].text = str(len(no_value))

    doc.add_heading(_KIND_TITLES[kind], level=1)
    doc.add_paragraph(
        f"Με αξία: {len(with_value)} · Χωρίς αξία: {len(no_value)}"
    )
    _add_rows(doc, with_value, kind)
    doc.add_heading("Χωρίς αξία", level=2)
    _add_rows(doc, no_value, kind)

    doc.add_heading("Μεθοδολογία & όρια", level=1)
    doc.add_paragraph(
        "Read-only aggregation από δημόσιες πηγές. Οι διαγωνισμοί είναι "
        "ενεργοί και ταιριάζουν στα CPV της κατηγορίας. Οι δημόσιες "
        "διαβουλεύσεις ταιριάζουν στα CPV και η προθεσμία τους προκύπτει "
        "από τη διάρκεια της διαβούλευσης. Τα TED είναι ελληνικά και "
        "ταιριάζουν στα CPV. Εγγραφές χωρίς αξία εμφανίζονται χωριστά. "
        "Οι σύνδεσμοι οδηγούν στην πηγή."
    )
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


__all__ = ["build_category_docx"]
