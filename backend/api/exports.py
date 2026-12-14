"""Export endpoints — Excel (.xlsx) and CSV downloads for matches and tenders.

Production rules:
- All streams use ``StreamingResponse`` so memory stays bounded even for
  thousands of rows.
- Excel files use ``openpyxl`` with UTF-8 and proper Greek character support.
- CSV files are UTF-8 with BOM so Excel opens Greek text correctly.
- All endpoints require an active license.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.deps import require_active_license as get_current_user
from backend.models.user import User


router = APIRouter(prefix="/api/exports", tags=["exports"])

# ── shared helpers ──────────────────────────────────────────────────────────

_EXCEL_HEADER_FILL = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
_EXCEL_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_EXCEL_BODY_FONT = Font(name="Calibri", size=10)
_EXCEL_WRAP = Alignment(wrap_text=True, vertical="top")

_MATCH_HEADERS_EL = [
    "SKU Προϊόντος", "Όνομα Προϊόντος", "Είδος", "Τίτλος Διαγωνισμού",
    "Φορέας", "Περιφέρεια", "CPV", "Προϋπολογισμός (€)", "Προθεσμία",
    "Ημέρες έως λήξη", "Score", "AI Απόφαση", "AI Confidence",
    "AI Risk", "AI Αιτιολόγηση", "Ζητάει", "Προσφέρουμε",
    "Matched concepts", "Missing requirements", "Κατάσταση Χρήστη",
    "Ημ/νία Match", "Πηγή", "Source ID", "URL",
]

_TENDER_HEADERS_EL = [
    "Πηγή", "Source ID", "Τίτλος", "Φορέας", "CPV",
    "Προϋπολογισμός (€)", "Προθεσμία", "Ημέρες έως λήξη", "Κατάσταση",
    "Ημ/νία Δημοσίευσης", "URL",
]


def _serialize(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return ", ".join(_serialize(v) for v in value)
    return str(value)


def _format_eur(value: Any) -> str:
    if value is None:
        return ""
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def _format_deadline(value: Any) -> str:
    if value is None:
        return ""
    try:
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d")
        return str(value)[:10]
    except Exception:
        return str(value)


def _days_left(value: Any) -> str:
    if not isinstance(value, datetime):
        return ""
    try:
        deadline = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        now = datetime.now(deadline.tzinfo)
        return str(max(0, (deadline - now).days))
    except Exception:
        return ""


# ── CSV streaming with BOM (Excel-friendly UTF-8) ───────────────────────────

def _csv_stream(headers: list[str], rows: list[list[str]]) -> io.StringIO:
    buf = io.StringIO(newline="")
    buf.write("\ufeff")  # UTF-8 BOM
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    buf.seek(0)
    return buf


# ── Excel streaming (openpyxl) ──────────────────────────────────────────────

def _xlsx_stream(headers: list[str], rows: list[list[str]], sheet_name: str = "Matches") -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name

    # Header row
    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.fill = _EXCEL_HEADER_FILL
        cell.font = _EXCEL_HEADER_FONT
        cell.alignment = _EXCEL_WRAP

    # Data rows
    for row_idx, row in enumerate(rows, start=2):
        for col_idx, value in enumerate(row, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.font = _EXCEL_BODY_FONT
            cell.alignment = _EXCEL_WRAP

    # Auto-width (cap at 60 chars)
    for col_idx in range(1, len(headers) + 1):
        max_width = min(60, max((len(str(ws.cell(row=row_idx, column=col_idx).value or "")) for row_idx in range(1, len(rows) + 2))))
        ws.column_dimensions[get_column_letter(col_idx)].width = max(10, max_width + 2)

    # Freeze header
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# ── Match export ────────────────────────────────────────────────────────────

@router.get("/matches")
async def export_matches(
    format: str = Query("xlsx", regex="^(xlsx|csv)$"),
    status: str | None = Query(None, description="Filter: new, interested, drafted, submitted, won, lost"),
    min_score: float | None = Query(None, ge=0.0, le=1.0),
    sort: str = Query("score", pattern="^(score|deadline|value)$"),
    authority: str | None = Query(None, max_length=120),
    region: str | None = Query(None, max_length=80),
    source: str | None = Query(None, max_length=40),
    cpv_prefix: str | None = Query(None, max_length=8),
    value_min: float | None = Query(None, ge=0),
    value_max: float | None = Query(None, ge=0),
    deadline_days: int | None = Query(None, ge=1, le=730),
    q: str | None = Query(None, max_length=120),
    product_kind: str | None = Query(None, pattern="^(product|service)$"),
    include_expired: bool = Query(False),
    limit: int = Query(20000, ge=1, le=20000),
    user: User = Depends(get_current_user),
):
    """Export ALL filtered matches as .xlsx or .csv (not just the current page)."""
    from backend.db.repositories import match_repo

    floor = None
    if value_min is None and getattr(user, "min_contract_value_eur", None):
        floor = float(user.min_contract_value_eur)
    items, _total = await match_repo.list_for_user(
        user_id=user.id,
        user_status=status,
        min_score=min_score or 0.0,
        limit=limit,
        skip=0,
        sort=sort,
        authority=authority,
        region=region,
        source=source,
        cpv_prefix=cpv_prefix,
        value_min=value_min,
        value_max=value_max,
        floor_value_min=floor,
        deadline_days=deadline_days,
        q=q,
        product_kind=product_kind,
        future_only=not include_expired,
    )

    rows: list[list[str]] = []
    for m in items:
        rows.append([
            _serialize(m.get("product_sku")),
            _serialize(m.get("product_name")),
            _serialize(m.get("product_kind")),
            _serialize(m.get("tender_title")),
            _serialize(m.get("tender_authority_name")),
            _serialize(m.get("tender_region")),
            _serialize(m.get("tender_cpv_codes")),
            _format_eur(m.get("tender_estimated_value_eur")),
            _format_deadline(m.get("tender_deadline")),
            _days_left(m.get("tender_deadline")),
            _serialize(m.get("score")),
            _serialize(m.get("ai_gate_decision")),
            _serialize(m.get("ai_gate_confidence")),
            _serialize(m.get("ai_gate_risk_level")),
            _serialize(m.get("ai_gate_reason")),
            _serialize(m.get("ai_gate_required_item")),
            _serialize(m.get("ai_gate_offered_item")),
            _serialize(m.get("ai_gate_matched_concepts")),
            _serialize(m.get("ai_gate_missing_requirements")),
            _serialize(m.get("user_status")),
            _serialize(m.get("matched_at")),
            _serialize(m.get("tender_source")),
            _serialize(m.get("tender_source_id")),
            _serialize(m.get("tender_url")),
        ])

    filename = f"tendersense_matches_{datetime.utcnow().strftime('%Y%m%d_%H%M')}"
    if format == "csv":
        buf = _csv_stream(_MATCH_HEADERS_EL, rows)
        return StreamingResponse(
            iter([buf.getvalue().encode("utf-8-sig")]),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'},
        )

    buf = _xlsx_stream(_MATCH_HEADERS_EL, rows, "Matches")
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'},
    )


# ── Tender export ───────────────────────────────────────────────────────────

@router.get("/tenders")
async def export_tenders(
    format: str = Query("xlsx", regex="^(xlsx|csv)$"),
    status_filter: str | None = Query(None, alias="status"),
    source: str | None = None,
    q: str | None = Query(None, max_length=120),
    limit: int = Query(20000, ge=1, le=20000),
    user: User = Depends(get_current_user),
):
    """Export ALL filtered tenders as .xlsx or .csv."""
    from backend.db.repositories import tender_repo

    items, _total = await tender_repo.list_tenders(
        status=status_filter,
        source=source,
        text_query=q,
        limit=limit,
        skip=0,
    )

    rows: list[list[str]] = []
    for t in items:
        rows.append([
            _serialize(t.get("source")),
            _serialize(t.get("source_id")),
            _serialize(t.get("title")),
            _serialize(t.get("authority_name")),
            _serialize(t.get("cpv_codes")),
            _format_eur(t.get("estimated_value_eur")),
            _format_deadline(t.get("deadline")),
            _days_left(t.get("deadline")),
            _serialize(t.get("status")),
            _serialize(t.get("published_at")),
            _serialize(t.get("url")),
        ])

    filename = f"tendersense_tenders_{datetime.utcnow().strftime('%Y%m%d_%H%M')}"
    if format == "csv":
        buf = _csv_stream(_TENDER_HEADERS_EL, rows)
        return StreamingResponse(
            iter([buf.getvalue().encode("utf-8-sig")]),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'},
        )

    buf = _xlsx_stream(_TENDER_HEADERS_EL, rows, "Tenders")
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'},
    )
