"""Εξαγωγές Authority Command Center — Word / Excel / PDF.

Production-ready: τα αρχεία παράγονται server-side από τα ίδια δεδομένα
του overview — ίδια πηγή αλήθειας με την οθόνη. Ελληνικά σε όλες τις
μορφές (DejaVu fallback για PDF).
"""
from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from typing import Any

from loguru import logger


def _euro(v: Any) -> str:
    if isinstance(v, (int, float)):
        return f"{v:,.0f}".replace(",", ".") + " €"
    return "—"


def _date(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        d = datetime.fromisoformat(iso)
        return d.strftime("%d/%m/%Y")
    except ValueError:
        return iso


def _stage_el(stage: str | None) -> str:
    return {
        "funding_call": "Πρόσκληση",
        "included": "Ένταξη",
        "tendered": "Προκήρυξη/Σύμβαση",
        "paid": "Πληρωμές",
    }.get(stage or "", stage or "—")


def _now_label() -> str:
    return datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M")


def build_docx(data: dict[str, Any], *, kind: str, authority: str) -> tuple[bytes, str, str]:
    from docx import Document

    doc = Document()

    if kind == "proposal":
        import re as _re

        doc.add_heading("ΤΕΧΝΙΚΗ ΠΡΟΣΦΟΡΑ — ΠΡΟΣΧΕΔΙΟ", level=1)
        doc.add_paragraph(f"Προς: {data.get('authority') or '—'}")
        doc.add_paragraph(f"Από: {data.get('company') or '—'}")
        doc.add_paragraph(f"Διαγωνισμός: {data.get('tender_title') or '—'}")
        doc.add_paragraph(f"Ημερομηνία εξαγωγής: {_now_label()}")
        if data.get("deadline"):
            doc.add_paragraph(f"Προθεσμία υποβολής: {_date(data['deadline'])}")
        if data.get("summary_gr"):
            doc.add_paragraph(f"Σύνοψη: {data['summary_gr'][:600]}")
        for section in data.get("sections") or []:
            doc.add_heading(section.get("title") or "", level=2)
            body = _re.sub(r"^#{1,4}\s+", "", section.get("body_md") or "",
                           flags=_re.MULTILINE)
            body = body.replace("**", "")
            for line in body.splitlines():
                line = line.strip()
                if not line:
                    continue
                if line.startswith(("- ", "* ")):
                    doc.add_paragraph(line[2:], style="List Bullet")
                else:
                    doc.add_paragraph(line)
        if data.get("suggested_total_price_eur") is not None:
            doc.add_heading("Οικονομική προσφορά", level=2)
            doc.add_paragraph(
                f"Προτεινόμενο σύνολο: {_euro(data['suggested_total_price_eur'])}"
                + (f" (έκπτωση {data['suggested_discount_pct']}%)"
                   if data.get("suggested_discount_pct") is not None else "")
                + (f" — στρατηγική: {data.get('pricing_strategy')}"
                   if data.get("pricing_strategy") else ""))
        if data.get("checklist"):
            doc.add_heading("Checklist δικαιολογητικών", level=2)
            for c in data["checklist"]:
                mark = "☑" if c.get("have_it") else "☐"
                doc.add_paragraph(
                    f"{mark} {c.get('label') or ''}"
                    + (f" — {c.get('notes')}" if c.get("notes") else ""))
        if data.get("gaps"):
            doc.add_heading("Κενά & κίνδυνοι", level=2)
            for g in data["gaps"]:
                doc.add_paragraph(
                    f"[{g.get('severity') or '—'}] {g.get('description') or ''}"
                    + (f" — {g.get('mitigation')}" if g.get("mitigation") else ""),
                    style="List Bullet")
        note = doc.add_paragraph(
            "ΠΡΟΣΧΕΔΙΟ — απαιτεί υποχρεωτικά ανθρώπινο έλεγχο πριν την υποβολή.")
        note.runs[0].bold = True

        buf = BytesIO()
        doc.save(buf)
        return (
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            f"proposal_{datetime.now(timezone.utc).strftime('%Y%m%d')}.docx",
        )

    doc.add_heading(f"{authority} — Authority Command Center", level=1)
    p = doc.add_paragraph(
        "Από τα διάσπαρτα δημόσια έγγραφα σε μία ενιαία, τεκμηριωμένη εικόνα "
        "έργων, υποχρεώσεων και επόμενων ενεργειών."
    )
    p.runs[0].italic = True
    doc.add_paragraph(f"Ημερομηνία εξαγωγής: {_now_label()} — πηγές: Διαύγεια, ΚΗΜΔΗΣ, ΕΣΠΑ, ΕΣΗΔΗΣ.")

    if kind == "report":
        s = data["stats"]
        doc.add_heading("1. Συνολική εικόνα", level=2)
        rows = [
            ("Έργα στον γράφο", s["projects_total"]),
            ("Έργα με ένταξη χωρίς καταγεγραμμένη προκήρυξη", s["projects_half"]),
            ("Έργα με προκήρυξη/σύμβαση", s["projects_tendered"]),
            ("Συμβάσεις ΚΗΜΔΗΣ (ιστορικό)", s["contracts_history"]),
            ("Συνολικό συμβατικό αντικείμενο", _euro(s["contracts_history_value_eur"])),
            ("Συμβάσεις που λήγουν εντός 180 ημερών", s["expiring_180"]),
            ("Ενεργές προκηρύξεις", s["active_tenders"]),
            ("Προθεσμίες εντός 30 ημερών", s["deadlines_30"]),
            ("Εκκρεμότητες (alerts)", s["alerts"]),
        ]
        table = doc.add_table(rows=1, cols=2)
        table.style = "Light Grid Accent 1"
        hdr = table.rows[0].cells
        hdr[0].text = "Μέγεθος"
        hdr[1].text = "Τιμή"
        for label, value in rows:
            cells = table.add_row().cells
            cells[0].text = label
            cells[1].text = str(value)

        doc.add_heading("2. Έργα", level=2)
        for pr in data["projects"][:25]:
            doc.add_paragraph(
                f"{_stage_el(pr['stage'])} — {pr['title']} "
                f"(κωδικός: {pr['key'] or '—'})",
                style="List Bullet",
            )

        doc.add_heading("3. Συμβάσεις που λήγουν", level=2)
        for e in data["expiring"]:
            doc.add_paragraph(
                f"{_date(e['expires_at'])} — {e['title']} "
                f"({', '.join(e['contractors'] or ['—'])}) · {_euro(e['total_cost_eur'])}",
                style="List Bullet",
            )

        doc.add_heading("4. Εκκρεμότητες που απαιτούν την προσοχή της υπηρεσίας", level=2)
        for a in data["alerts"][:20]:
            doc.add_paragraph(f"{a['title']} — {a['project']}", style="List Bullet")
            doc.add_paragraph(f"Τεκμήριο: {a['source']} · Ενέργεια: {a['action']}", style="List Bullet 2")
    else:  # projects / expiring
        doc.add_heading(
            "Πίνακας έργων" if kind == "projects" else "Συμβάσεις που λήγουν", level=2)
        if kind == "projects":
            table = doc.add_table(rows=1, cols=4)
            table.style = "Light Grid Accent 1"
            cells = table.rows[0].cells
            for i, h in enumerate(("Στάδιο", "Έργο", "Επόμενο αναμενόμενο", "Συμβατικό αντικείμενο")):
                cells[i].text = h
            for pr in data["projects"]:
                cells = table.add_row().cells
                cells[0].text = _stage_el(pr["stage"])
                cells[1].text = pr["title"]
                cells[2].text = _stage_el(pr["next_expected"])
                cells[3].text = _euro(pr["contract_value_eur"])
        else:
            table = doc.add_table(rows=1, cols=4)
            table.style = "Light Grid Accent 1"
            cells = table.rows[0].cells
            for i, h in enumerate(("Λήξη", "Σύμβαση", "Ανάδοχοι", "Ποσό")):
                cells[i].text = h
            for e in data["expiring"]:
                cells = table.add_row().cells
                cells[0].text = _date(e["expires_at"])
                cells[1].text = e["title"]
                cells[2].text = ", ".join(e["contractors"] or ["—"])
                cells[3].text = _euro(e["total_cost_eur"])

    doc.add_paragraph()
    note = doc.add_paragraph(
        "Σημείωση: η παρούσα έκθεση παράγεται από δημόσια έγγραφα και δεν "
        "υποκαθιστά διοικητικές διαδικασίες ή αποφάσεις αρμόδιων οργάνων."
    )
    note.runs[0].font.size = None

    buf = BytesIO()
    doc.save(buf)
    return (
        buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        f"authority_{kind}_{datetime.now(timezone.utc).strftime('%Y%m%d')}.docx",
    )


def build_xlsx(data: dict[str, Any], *, kind: str, authority: str) -> tuple[bytes, str, str]:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Φορέας"
    ws.append([f"{authority} — {_now_label()}"])
    ws.append([])
    bold = Font(bold=True)

    if kind == "projects":
        headers = ("Στάδιο", "Έργο", "Επόμενο αναμενόμενο", "Συμβάσεις", "Συμβατικό αντικείμενο", "Κωδικός γράφου")
        ws.append(list(headers))
        for c in ws[3]:
            c.font = bold
        for pr in data["projects"]:
            ws.append([
                _stage_el(pr["stage"]),
                pr["title"],
                _stage_el(pr["next_expected"]),
                pr["contracts_count"],
                pr["contract_value_eur"],
                pr["key"],
            ])
    elif kind == "expiring":
        headers = ("Λήξη", "Ημέρες έως λήξη", "Σύμβαση", "Ανάδοχοι", "Ποσό", "ΑΔΑΜ")
        ws.append(list(headers))
        for c in ws[3]:
            c.font = bold
        for e in data["expiring"]:
            ws.append([
                _date(e["expires_at"]),
                e.get("days_until_expiry"),
                e["title"],
                ", ".join(e["contractors"] or ["—"]),
                e["total_cost_eur"],
                e.get("adam"),
            ])
    else:
        headers = ("Είδος", "Αντικείμενο", "Τεκμήριο", "Προτεινόμενη ενέργεια")
        ws.append(list(headers))
        for c in ws[3]:
            c.font = bold
        for a in data["alerts"]:
            ws.append([a["title"], a["project"], a["source"], a["action"]])

    widths = [18, 60, 24, 22, 18, 26]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    buf = BytesIO()
    wb.save(buf)
    return (
        buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        f"authority_{kind}_{datetime.now(timezone.utc).strftime('%Y%m%d')}.xlsx",
    )


def _register_greek_font() -> tuple[str, str]:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ]
    reg, bold = "Helvetica", "Helvetica-Bold"
    for path, name in zip(candidates[:4], ("DejaVuSans", "DejaVuSans-Bold")):
        try:
            with open(path, "rb") as fh:
                fh.read(4)
            pdfmetrics.registerFont(TTFont(name, path))
            reg, bold = name, name
            break
        except Exception:  # noqa: BLE001
            continue
    if bold == reg:
        bold = reg
    return reg, bold


def build_pdf(data: dict[str, Any], *, kind: str, authority: str) -> tuple[bytes, str, str]:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    reg, bold = _register_greek_font()
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    y = height - 20 * mm

    def line(text: str, size: float = 9.5, font: str | None = None, gap: float = 5):
        nonlocal y
        if y < 22 * mm:
            c.showPage()
            y = height - 20 * mm
        c.setFont(font or reg, size)
        c.drawString(18 * mm, y, text[:130])
        y -= gap

    line(authority + " — Authority Command Center", size=13, font=bold, gap=8)
    line("Παραγωγή: " + _now_label() + " · Πηγές: Διαύγεια, ΚΗΜΔΗΣ, ΕΣΠΑ, ΕΣΗΔΗΣ", size=8, gap=10)

    s = data["stats"]
    line(f"Έργα: {s['projects_total']} · Εκκρεμότητες: {s['alerts']} · "
         f"Λήξεις 180ημ: {s['expiring_180']} · Προθεσμίες 30ημ: {s['deadlines_30']}",
         size=10, font=bold, gap=10)

    if kind in ("report", "projects"):
        line("— ΕΡΓΑ —", size=10, font=bold, gap=5)
        for pr in data["projects"][:30]:
            line(f"[{_stage_el(pr['stage'])}] {pr['title']}", size=9)
            line(f"    Επόμενο: {_stage_el(pr['next_expected'])} · "
                 f"Αντικείμενο: {_euro(pr['contract_value_eur'])}", size=8, gap=7)

    if kind in ("report", "expiring"):
        c.showPage()
        y = height - 20 * mm
        line("— ΣΥΜΒΑΣΕΙΣ ΠΟΥ ΛΗΓΟΥΝ —", size=10, font=bold, gap=5)
        for e in data["expiring"][:30]:
            line(f"{_date(e['expires_at'])} — {e['title']}", size=9)
            line(f"    Ανάδοχοι: {', '.join(e['contractors'] or ['—'])} · {_euro(e['total_cost_eur'])}",
                 size=8, gap=7)

    if kind == "report":
        c.showPage()
        y = height - 20 * mm
        line("— ΕΚΚΡΕΜΟΤΗΤΕΣ (ΑΠΑΙΤΟΥΝ ΠΡΟΣΟΧΗ ΥΠΗΡΕΣΙΑΣ) —", size=10, font=bold, gap=5)
        for a in data["alerts"][:30]:
            line(f"• {a['title']} — {a['project']}", size=9)
            line(f"    Τεκμήριο: {a['source']} · Ενέργεια: {a['action']}", size=8, gap=7)

    line("Η παρούσα δεν υποκαθιστά διοικητικές διαδικασίες ή αποφάσεις αρμόδιων οργάνων.",
         size=7, gap=0)
    c.save()
    return (
        buf.getvalue(),
        "application/pdf",
        f"authority_{kind}_{datetime.now(timezone.utc).strftime('%Y%m%d')}.pdf",
    )


async def build_export(*, type: str, fmt: str, data: dict[str, Any], authority: str) -> tuple[bytes, str, str]:
    try:
        if fmt == "docx":
            return build_docx(data, kind=type, authority=authority)
        if fmt == "xlsx":
            return build_xlsx(data, kind=type, authority=authority)
        return build_pdf(data, kind=type, authority=authority)
    except Exception as exc:  # noqa: BLE001
        logger.exception("authority export failed ({}/{})", type, fmt)
        raise RuntimeError(f"Η εξαγωγή απέτυχε: {exc}") from exc