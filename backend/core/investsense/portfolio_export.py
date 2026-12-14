"""📤 Portfolio export — CSV (BOM) & XLSX από τα cards (pure rows)."""
from __future__ import annotations

import io
from typing import Any

HEADERS: list[str] = [
    "ΑΦΜ", "Επωνυμία", "Πηγή", "Στον γράφο", "Ticker", "Τιμή",
    "z20", "Συμβάσεις", "Αξία €", "Σταθμισμένη αξία €", "Φορείς",
    "Top %", "Κλάδος", "Εταίροι", "Κυρώσεις", "Intel hits",
]


def rows(cards: list[dict[str, Any]]) -> list[list[Any]]:
    out: list[list[Any]] = []
    for c in cards or []:
        out.append([
            c.get("vat") or "",
            c.get("name") or "",
            c.get("source") or "",
            "Ναι" if c.get("in_graph") else "Όχι",
            c.get("ticker") or "",
            c.get("last_close"),
            c.get("z20"),
            int(c.get("n_contracts") or 0),
            float(c.get("total_eur") or 0.0),
            float(c.get("decayed_eur") or 0.0),
            c.get("n_orgs"),
            c.get("top_pct"),
            c.get("sector") or "",
            int(c.get("partners_n") or 0),
            "Ναι" if c.get("sanctions_hit") else "Όχι",
            int(c.get("intel_hits") or 0),
        ])
    return out


def to_csv_bytes(data: list[list[Any]]) -> bytes:
    import csv

    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(HEADERS)
    w.writerows(data)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def to_xlsx_bytes(data: list[list[Any]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Portfolio"
    fill = PatternFill(start_color="1F4E79", end_color="1F4E79",
                       fill_type="solid")
    font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    ws.append(HEADERS)
    for cell in ws[1]:
        cell.fill = fill
        cell.font = font
    for row in data:
        ws.append(row)
    for i, h in enumerate(HEADERS, 1):
        ws.column_dimensions[get_column_letter(i)].width = max(
            12, min(32, len(h) + 6))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
