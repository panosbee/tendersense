"""Margin Sentinel — τιμολόγια αγοράς → πραγματικό κόστος → γράφος!

Ο χρήστης ανεβάζει τιμολόγια (από knowledge/onboarding — ΧΩΡΙΣ νέο tab!)
→ OCR (υπάρχει!) → LLM extraction (1 prompt!) → Πίνακας επιβεβαίωσης
(Ο ΑΝΘΡΩΠΟΣ = τελική δικλείδα!) → margin_costs → BI τμήμα + γράφος.

Η αμφίδρομη γνώση: τα confirmed κόστη τροφοδοτούν το γράφο (προμηθευτές,
τιμές, κατηγορίες!) → future καλύτερες προβλέψεις κόστους/ρίσκου.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from fastapi import (APIRouter, Depends, File, Form, HTTPException,
                     Response, UploadFile, status)

from backend.config import get_settings
from backend.db.mongo import get_db
from backend.deps import require_supplier as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/margin", tags=["margin"])


_INVOICE_SYSTEM = (
    "Είσαι ο εξαγωγέας τιμολογίων αγοράς του TenderSense. Παίρνεις το "
    "κείμενο ενός ελληνικού ΤΙΜΟΛΟΓΙΟΥ ΑΓΟΡΑΣ (υλικά/προμήθειες) και "
    "εξάγεις ΜΟΝΟ ό,τι υπάρχει στο κείμενο. ΠΟΤΕ μην εφευρίσκεις τιμές ή "
    "ποσότητες. Αν μια τιμή είναι καθαρή (χωρίς ΦΠΑ), κράτα τη — το "
    "σύστημα ξεχωρίζει ΦΠΑ. Απαντάς αυστηρά με JSON."
)

_INVOICE_USER = (
    "ΤΙΜΟΛΟΓΙΟ:\n{text}\n\n"
    'Εξήγαγε JSON: {{"supplier": "επωνυμία", "supplier_afm": "9 ψηφία ή null", '
    '"invoice_number": "...", "invoice_date": "YYYY-MM-DD", "currency": "EUR", '
    '"items": [{{"description": "είδος ΑΚΡΙΒΩΣ όπως γράφεται", '
    '"quantity": 0.0, "unit": "tn|kg|m3|m2|m|lt|τεμ|ώρα|...", '
    '"unit_price_eur": 0.0, "total_eur": 0.0}}]}}\n'
    "ΚΑΝΟΝΕΣ: 1) Είδος = όπως γράφεται (π.χ. «ΠΙΣΣΑ 50/70»). 2) Αν λείπει "
    "κάτι → null (όχι μαντεψιές!). 3) Μονάδα: tn, kg, m3, m2, m, lt, τεμ. "
    "4) Οι γραμμές εκπτώσεων/ΦΠΑ/μεταφορικών ΔΕΝ είναι items. "
    "5) ΠΟΤΕ γραμμές-ΑΘΡΟΙΣΜΑΤΑ (subtotal/total/σύνολο/grand total!): αν "
    "υπάρχουν, κράτα ΜΟΝΟ τις συνιστώσες (π.χ. καθαρές αποδοχές + "
    "εργοδοτικές εισφορές — ΟΧΙ και το τελικό σύνολο μαζί!). "
    "6) ΜΟΝΟ JSON."
)


def _clean_items(items: Any) -> list[dict[str, Any]]:
    """Sanitize τα items (numbers!, caps!) — pure, testable."""
    out: list[dict[str, Any]] = []
    for it in (items or [])[:60]:
        if not isinstance(it, dict):
            continue
        desc = str(it.get("description") or "").strip()[:160]
        if not desc:
            continue

        def _num(v: Any) -> float | None:
            try:
                f = float(v)
                return f if f >= 0 else None
            except (TypeError, ValueError):
                return None

        qty = _num(it.get("quantity"))
        price = _num(it.get("unit_price_eur"))
        total = _num(it.get("total_eur"))
        if total is None and qty is not None and price is not None:
            total = round(qty * price, 4)
        out.append({
            "description": desc,
            "quantity": qty,
            "unit": str(it.get("unit") or "").strip()[:12] or None,
            "unit_price_eur": price,
            "total_eur": total,
        })
    return out


VALID_CATEGORIES = ("purchase", "payroll", "expense")


@router.post("/extract")
async def extract_invoices(
    files: list[UploadFile] = File(...),
    category: str = Form("purchase"),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """🧾 Ανέβασε ΤΙΜΟΛΟΓΙΑ/ΜΙΣΘΟΔΟΣΙΕΣ/ΕΞΟΔΑ → OCR + LLM (pending review!).

    Κατηγορίες: purchase (αγορές υλικών/services!), payroll (μισθοδοσίες!),
    expense (γενικά έξοδα!). Ο χρήστης ανεβάζει καθημερινά — η ροή τα
    περνάει από confirm → κόστη → BI → alerts.
    """
    cat = category if category in VALID_CATEGORIES else "purchase"
    from backend.core.ai.json_utils import loads_lenient
    from backend.core.ai.llm_client import NO_THINKING, get_llm_client
    from backend.core.documents.pdf_extractor import extract_pdf_text
    from backend.core.product_knowledge.service import save_bytes_sharded

    settings = get_settings()
    db = get_db()
    client = get_llm_client()
    out: list[dict[str, Any]] = []

    for up in files[:10]:
        filename = up.filename or "invoice.pdf"
        if not filename.lower().endswith(".pdf"):
            out.append({"filename": filename,
                        "error": "Μόνο PDF (σκανάρισμα ή ψηφιακό)."})
            continue
        blob = await up.read()
        if not blob or len(blob) > settings.ingestion_max_file_mb * 1024 * 1024:
            out.append({"filename": filename, "error": "Άκυρο ή πολύ μεγάλο αρχείο."})
            continue
        digest, path = save_bytes_sharded(
            settings.upload_dir / "invoices", blob, ext="pdf")
        try:
            doc = await asyncio.to_thread(extract_pdf_text, path)
        except Exception:  # noqa: BLE001
            out.append({"filename": filename, "error": "Δεν αναγνωρίστηκε το PDF."})
            continue
        text = doc.text[:12000]
        if len(text.strip()) < 20:
            out.append({"filename": filename,
                        "error": "Δεν διαβάστηκε κείμενο (σκανάρισμα χωρίς OCR?)."})
            continue
        try:
            resp = await client.chat.completions.create(
                model=settings.llm_model_reasoner,
                messages=[
                    {"role": "system", "content": _INVOICE_SYSTEM},
                    {"role": "user", "content": _INVOICE_USER.format(text=text)},
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=2000,
                extra_body=NO_THINKING,
            )
            parsed = loads_lenient(resp.choices[0].message.content or "")
        except Exception:  # noqa: BLE001
            out.append({"filename": filename, "error": "Η εξαγωγή απέτυχε — δοκίμασε ξανά."})
            continue

        items = _clean_items(parsed.get("items"))
        if not items:
            out.append({"filename": filename,
                        "error": "Δεν βρέθηκαν γραμμές υλικών (είναι τιμολόγιο αγοράς;)."})
            continue
        extraction = {
            "supplier": str(parsed.get("supplier") or "")[:120] or None,
            "supplier_afm": str(parsed.get("supplier_afm") or "")[:20] or None,
            "invoice_number": str(parsed.get("invoice_number") or "")[:40] or None,
            "invoice_date": str(parsed.get("invoice_date") or "")[:10] or None,
            "currency": str(parsed.get("currency") or "EUR")[:5],
            "items": items,
        }
        rec = {
            "user_id": user.id, "filename": filename, "sha256": digest,
            "path": str(path), "category": cat, "extraction": extraction,
            "status": "pending", "created_at": datetime.now(timezone.utc),
        }
        ins = await db["margin_invoices"].insert_one(rec)
        out.append({"id": str(ins.inserted_id), "filename": filename,
                    "category": cat, "status": "pending",
                    "extraction": extraction})
    return {"documents": out}


@router.post("/confirm")
async def confirm_invoice(
    payload: dict[str, Any],
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """✅ Ο ΑΝΘΡΩΠΟΣ επιβεβαιώνει (ή διορθώνει) — ΤΟΤΕ γίνονται κόστη."""
    db = get_db()
    raw_id = str(payload.get("id") or "")
    if not ObjectId.is_valid(raw_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Χρειάζεται έγκυρο id.")
    doc = await db["margin_invoices"].find_one(
        {"_id": ObjectId(raw_id), "user_id": user.id})
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Δεν βρέθηκε το τιμολόγιο.")
    if doc.get("status") == "confirmed":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Έχει ήδη επιβεβαιωθεί.")

    base = doc.get("extraction") or {}
    supplier = str(payload.get("supplier") or base.get("supplier") or "")[:120]
    invoice_date = str(payload.get("invoice_date") or
                       base.get("invoice_date") or "")[:10] or None
    items = _clean_items(payload.get("items") or base.get("items"))
    if not items:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Δεν υπάρχουν γραμμές.")
    project = str(payload.get("project") or "").strip()[:120] or None

    now = datetime.now(timezone.utc)
    costs = []
    for it in items:
        costs.append({
            "user_id": user.id, "invoice_id": doc["_id"],
            "filename": doc.get("filename"), "supplier": supplier or None,
            "category": doc.get("category") or "purchase",
            "project": project, "invoice_date": invoice_date,
            "description": it["description"], "quantity": it["quantity"],
            "unit": it["unit"], "unit_price_eur": it["unit_price_eur"],
            "total_eur": it["total_eur"], "created_at": now,
        })
    if costs:
        await db["margin_costs"].insert_many(costs)
    await db["margin_invoices"].update_one(
        {"_id": doc["_id"]},
        {"$set": {"status": "confirmed", "confirmed_at": now,
                  "extraction": {**base, "supplier": supplier,
                                 "invoice_date": invoice_date, "items": items}}})
    total = sum(c["total_eur"] or 0 for c in costs)
    return {"ok": True, "id": raw_id, "lines": len(costs),
            "total_eur": round(total, 2)}


@router.get("/invoices")
async def list_invoices(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db()
    docs = await db["margin_invoices"].find(
        {"user_id": user.id},
        {"filename": 1, "status": 1, "created_at": 1, "extraction": 1}
    ).sort("created_at", -1).limit(50).to_list(50)
    items = []
    for d in docs:
        ex = d.get("extraction") or {}
        items.append({
            "id": str(d["_id"]), "filename": d.get("filename"),
            "category": d.get("category") or "purchase",
            "status": d.get("status"), "supplier": ex.get("supplier"),
            "invoice_date": ex.get("invoice_date"),
            "lines": len(ex.get("items") or []),
            "total_eur": round(sum((i.get("total_eur") or 0)
                                   for i in (ex.get("items") or [])), 2),
            "created_at": str(d.get("created_at"))[:19],
        })
    return {"items": items}


@router.delete("/invoices/{invoice_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_pending_invoice(
    invoice_id: str,
    user: User = Depends(get_current_user),
) -> Response:
    """Delete a pending invoice before it becomes an immutable cost line."""
    if not ObjectId.is_valid(invoice_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Μη έγκυρο invoice id.")
    res = await get_db()["margin_invoices"].delete_one(
        {"_id": ObjectId(invoice_id), "user_id": user.id,
         "status": "pending"})
    if res.deleted_count == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "Δεν βρέθηκε εκκρεμές τιμολόγιο.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _norm_item(desc: Any) -> str:
    """Canonical key υλικού (τόνοι/πεζά/κενά/σύμβολα) — pure, testable."""
    import unicodedata

    s = " ".join(str(desc or "").upper().split())
    s = "".join(c for c in unicodedata.normalize("NFD", s)
                if not unicodedata.combining(c))
    for ch in ("(", ")", ",", ".", ":", ";", "\u00ab", "\u00bb", '"'):
        s = s.replace(ch, " ")
    return " ".join(s.split())[:80]


def _iso_week(dt: datetime | None = None) -> str:
    """«2026-W41» — canonical εβδομάδα (pure!)."""
    d = dt or datetime.now(timezone.utc)
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


@router.get("/tender-options")
async def tender_options(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Bid-to-delivery: τα matched tenders για το dropdown του έργου."""
    from backend.db.repositories import match_repo

    try:
        matches, _ = await match_repo.list_for_user(
            user.id, user_status=None, min_score=0.5, tender_id=None,
            limit=20, skip=0)
    except Exception:  # noqa: BLE001
        matches = []
    items = []
    for m in matches or []:
        items.append({
            "tender_id": str(m.get("tender_id") or ""),
            "title": str(m.get("tender_title") or m.get("title") or "")[:120],
            "value_eur": m.get("tender_value_eur") or m.get("estimated_value_eur"),
        })
    return {"items": [i for i in items if i["tender_id"]][:20]}


# ═══ 🏗️ PROJECTS (το έργο: budget vs πραγματικό!) — η βάση όλων! ═══


@router.post("/projects")
async def create_project(
    payload: dict[str, Any],
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Νέο έργο: όνομα + προϋπολογισμός (από τη σύμβαση που κέρδισες!)."""
    db = get_db()
    name = str(payload.get("name") or "").strip()[:120]
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Χρειάζεται όνομα έργου.")

    def _num(v: Any) -> float | None:
        try:
            f = float(v)
            return f if f >= 0 else None
        except (TypeError, ValueError):
            return None

    now = datetime.now(timezone.utc)
    doc = {
        "user_id": user.id, "name": name,
        "budget_eur": _num(payload.get("budget_eur")),
        "tender_id": str(payload.get("tender_id") or "")[:64] or None,
        "status": "active", "created_at": now, "updated_at": now,
    }
    res = await db["margin_projects"].insert_one(doc)
    return {"ok": True, "id": str(res.inserted_id), "name": name}


@router.get("/projects")
async def list_projects(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Έργα με πραγματικό κόστος: invoices (allocated) + timesheets (%)."""
    db = get_db()
    projs = await db["margin_projects"].find(
        {"user_id": user.id}).sort("created_at", -1).limit(50).to_list(50)
    out = []
    for pr in projs:
        pname = pr.get("name") or ""
        agg = await db["margin_costs"].aggregate([
            {"$match": {"user_id": user.id, "project": pname}},
            {"$group": {"_id": None, "sum": {"$sum": "$total_eur"},
                        "n": {"$sum": 1}}},
        ]).to_list(1)
        spend = (agg[0]["sum"] if agg else 0) or 0
        ts = await db["margin_timesheets"].aggregate([
            {"$match": {"user_id": user.id, "entries.project": pname}},
            {"$unwind": "$entries"},
            {"$match": {"entries.project": pname}},
            {"$group": {"_id": None, "pct": {"$sum": "$entries.pct"}}},
        ]).to_list(1)
        pct = (ts[0]["pct"] if ts else 0) or 0
        ch = await db["margin_changes"].aggregate([
            {"$match": {"user_id": user.id, "project": pname}},
            {"$group": {"_id": None, "sum": {"$sum": "$estimated_eur"},
                        "n": {"$sum": 1}}},
        ]).to_list(1)
        out.append({
            "id": str(pr["_id"]), "name": pname,
            "budget_eur": pr.get("budget_eur"),
            "spent_eur": round(spend, 2),
            "remaining_eur": (round((pr.get("budget_eur") or 0) - spend, 2)
                              if pr.get("budget_eur") else None),
            "hours_pct": round(pct, 1),
            "changes_eur": round((ch[0]["sum"] if ch else 0) or 0, 2),
            "changes_count": (ch[0]["n"] if ch else 0),
            "status": pr.get("status"),
        })
    return {"items": out}


# ═══ ⏱️ TIMESHEET (20 δευτερόλεπτα/εβδομάδα — «63% στο έργο Α»!) ═══


@router.post("/timesheet")
async def save_timesheet(
    payload: dict[str, Any],
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Οι ώρες της εβδομάδας σε ΕΚΑΤΟΣΤΙΑ (όχι ώρες — δεν μισείται!)."""
    db = get_db()
    week = str(payload.get("week") or _iso_week())[:10]
    entries = []
    total = 0.0
    for e in (payload.get("entries") or [])[:12]:
        if not isinstance(e, dict):
            continue
        proj = str(e.get("project") or "").strip()[:120]
        if not proj:
            continue
        try:
            pct = float(e.get("pct") or 0)
        except (TypeError, ValueError):
            continue
        pct = max(0.0, min(100.0, pct))
        if pct <= 0:
            continue
        entries.append({"project": proj, "pct": round(pct, 1)})
        total += pct
    if not entries:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Δώσε τουλάχιστον ένα έργο με ποσοστό.")
    now = datetime.now(timezone.utc)
    await db["margin_timesheets"].update_one(
        {"user_id": user.id, "week": week},
        {"$set": {"entries": entries, "total_pct": round(total, 1),
                  "updated_at": now},
         "$setOnInsert": {"created_at": now}},
        upsert=True)
    return {"ok": True, "week": week, "entries": len(entries),
            "total_pct": round(total, 1)}


@router.get("/timesheet")
async def get_timesheet(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db()
    week = _iso_week()
    doc = await db["margin_timesheets"].find_one(
        {"user_id": user.id, "week": week})
    recent = await db["margin_timesheets"].find(
        {"user_id": user.id}).sort("week", -1).limit(8).to_list(8)
    return {
        "week": week,
        "entries": (doc or {}).get("entries") or [],
        "total_pct": (doc or {}).get("total_pct") or 0,
        "history": [{"week": r.get("week"), "entries": r.get("entries")}
                    for r in recent],
    }


# ═══ 🚩 SCOPE CHANGES («αυτό ΔΕΝ πληρώνεται!») ═══


@router.post("/changes")
async def add_change(
    payload: dict[str, Any],
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db()
    desc = str(payload.get("description") or "").strip()[:300]
    if not desc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Χρειάζεται περιγραφή.")

    def _num(v: Any) -> float | None:
        try:
            f = float(v)
            return f if f >= 0 else None
        except (TypeError, ValueError):
            return None

    now = datetime.now(timezone.utc)
    doc = {
        "user_id": user.id,
        "project": str(payload.get("project") or "").strip()[:120] or None,
        "description": desc,
        "estimated_eur": _num(payload.get("estimated_eur")),
        "status": "open", "created_at": now,
    }
    res = await db["margin_changes"].insert_one(doc)
    return {"ok": True, "id": str(res.inserted_id)}


@router.get("/changes")
async def list_changes(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db()
    docs = await db["margin_changes"].find(
        {"user_id": user.id}).sort("created_at", -1).limit(100).to_list(100)
    total = sum((d.get("estimated_eur") or 0) for d in docs)
    return {"items": [{
        "id": str(d["_id"]), "project": d.get("project"),
        "description": d.get("description"),
        "estimated_eur": d.get("estimated_eur"),
        "status": d.get("status"), "at": str(d.get("created_at"))[:19],
    } for d in docs], "total_eur": round(total, 2), "count": len(docs)}


@router.get("/price-watch")
async def price_watch(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """📈 Μεταβολές τιμών ανά υλικό — «η πίσσα +4%!» (από τα τιμολόγιά ΣΟΥ!).

    Η αμφίδρομη γνώση: οι τιμές που ανεβάζεις τροφοδοτούν τον γράφο —
    και ο γράφος τροφοδοτεί τις επόμενες προσφορές/προβλέψεις ρίσκου.
    """
    db = get_db()
    rows = await db["margin_costs"].aggregate([
        {"$match": {"user_id": user.id, "unit_price_eur": {"$ne": None}}},
        {"$sort": {"invoice_date": 1, "created_at": 1}},
        {"$group": {"_id": "$description",
                    "prices": {"$push": {"d": "$invoice_date",
                                         "p": "$unit_price_eur",
                                         "u": "$unit"}}}},
    ]).to_list(300)

    merged: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = _norm_item(r["_id"])
        if not key:
            continue
        entry = merged.setdefault(key, {"description": r["_id"], "points": []})
        entry["points"].extend(r.get("prices") or [])

    items = []
    alerts = []
    for key, e in merged.items():
        pts = sorted((p for p in e["points"] if p.get("p") is not None),
                     key=lambda x: str(x.get("d") or ""))
        if not pts:
            continue
        latest = pts[-1]
        prev = pts[-2] if len(pts) > 1 else None
        change = None
        if prev and prev.get("p"):
            change = round((latest["p"] - prev["p"]) / prev["p"] * 100, 1)
        row = {
            "item": e["description"],
            "unit": latest.get("u"),
            "latest_price_eur": latest.get("p"),
            "latest_date": latest.get("d"),
            "previous_price_eur": (prev or {}).get("p"),
            "change_pct": change,
            "points": len(pts),
        }
        items.append(row)
        if change is not None and abs(change) >= 5.0:
            alerts.append({
                "item": e["description"], "change_pct": change,
                "from_eur": prev.get("p"), "to_eur": latest.get("p"),
                "unit": latest.get("u"), "date": latest.get("d"),
            })
    alerts.sort(key=lambda a: -abs(a["change_pct"] or 0))
    items.sort(key=lambda x: -(abs(x["change_pct"] or 0)))
    return {"items": items[:40], "alerts": alerts[:10],
            "tracked_items": len(items)}


@router.get("/summary")
async def margin_summary(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """📊 Το τμήμα του BI: σύνολα ανά προμηθευτή/μήνα + top υλικά."""
    db = get_db()
    match = {"user_id": user.id}
    total = await db["margin_costs"].aggregate([
        {"$match": match},
        {"$group": {"_id": None, "sum": {"$sum": "$total_eur"},
                    "n": {"$sum": 1}}},
    ]).to_list(1)
    by_supplier = await db["margin_costs"].aggregate([
        {"$match": match},
        {"$group": {"_id": "$supplier", "sum": {"$sum": "$total_eur"},
                    "n": {"$sum": 1}}},
        {"$sort": {"sum": -1}}, {"$limit": 10},
    ]).to_list(10)
    by_month = await db["margin_costs"].aggregate([
        {"$match": {**match, "invoice_date": {"$ne": None}}},
        {"$group": {"_id": {"$substr": ["$invoice_date", 0, 7]},
                    "sum": {"$sum": "$total_eur"}}},
        {"$sort": {"_id": 1}}, {"$limit": 24},
    ]).to_list(24)
    by_category = await db["margin_costs"].aggregate([
        {"$match": match},
        {"$group": {"_id": "$category", "sum": {"$sum": "$total_eur"},
                    "n": {"$sum": 1}}},
        {"$sort": {"sum": -1}},
    ]).to_list(6)
    top_items = await db["margin_costs"].aggregate([
        {"$match": match},
        {"$group": {"_id": "$description", "sum": {"$sum": "$total_eur"},
                    "qty": {"$sum": "$quantity"}}},
        {"$sort": {"sum": -1}}, {"$limit": 10},
    ]).to_list(10)
    pending = await db["margin_invoices"].count_documents(
        {"user_id": user.id, "status": "pending"})
    return {
        "total_eur": round((total[0]["sum"] if total else 0) or 0, 2),
        "lines": total[0]["n"] if total else 0,
        "pending_invoices": pending,
        "by_supplier": [{"name": s["_id"] or "—", "total_eur":
                         round(s["sum"] or 0, 2), "lines": s["n"]}
                        for s in by_supplier],
        "by_month": [{"month": m["_id"], "total_eur":
                      round(m["sum"] or 0, 2)} for m in by_month],
        "by_category": [{"category": c["_id"] or "purchase",
                         "total_eur": round(c["sum"] or 0, 2),
                         "lines": c["n"]} for c in by_category],
        "top_items": [{"description": t["_id"], "total_eur":
                       round(t["sum"] or 0, 2), "quantity": t["qty"]}
                      for t in top_items],
    }
