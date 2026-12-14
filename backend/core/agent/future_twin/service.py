"""Future Tender Twin — Generator & Service (Phase 3).

Κάθε project του γράφου με χρηματοδότηση γίνεται «δίδυμος διαγωνισμός»:
τι θα γίνει, πότε, με τι προϋπολογισμό, ποια CPV — με ρητή αποχή όπου το
δείγμα δεν αντέχει. ΟΛΑ ντετερμινιστικά στο v1 (το spec: «deterministic
baselines first») — κανένα LLM, καμία εφεύρεση.

Ο πυρήνας: PredictedField envelope (evidence, confidence, abstention)
+ immutable snapshots πριν την επίλυση.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from backend.core.agent.future_twin import (
    MODEL_VERSION,
    PredictedField,
    abstained_field,
    deterministic_field,
    statistical_field,
)
from backend.db.mongo import get_db

TWINS = "future_twins"
SNAPSHOTS = "forecast_snapshots"

MIN_N = 10  # το τίμιο κατώφλι — ίδιο με τον πίνακα μεταβάσεων

# ── Ποσά μέσα στο κείμενο των αποφάσεων ──────────────────────────────────
_AMOUNT_WORD = re.compile(
    r"(?:προϋπολογισμ\S*|δαπάν\S*|ποσ\S+|ύψους|budget|ανέρχεται\S*|κόστους\S*)"
    r"\s*[:.·–\-]?\s*(?:€\s?)?([\d][\d.,]{1,20})",
    re.IGNORECASE,
)


_CPV_RE = re.compile(r"\b(\d{8}(?:-\d)?)\b")


def extract_cpv_from_text(text: str) -> list[str]:
    """8ψήφιοι CPV κωδικοί μέσα στο κείμενο — ντετερμινιστικό.

    Φίλτρο: το ψηφίο των χιλιάδων περιορίζει ψευδή (τηλέφωνα/ημερομηνίες
    είναι 8ψήφια σπάνια, αλλά το «CPV» context βοηθά). Κρατάμε μόνο
    κωδικούς που ξεκινούν με λογικά CPV divisions (03-98).
    """
    if not text:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for m in _CPV_RE.finditer(text):
        code = m.group(1)
        div = int(code[:2])
        if 3 <= div <= 98 and code not in seen:
            # ψευδή: ημερομηνίες 20260605 (20 + μήνας + μέρα)
            if div == 20 and 1 <= int(code[2:4]) <= 12 and 1 <= int(code[4:6]) <= 31:
                continue
            seen.add(code)
            out.append(code)
    return out[:20]


def extract_amount_from_text(text: str) -> float | None:
    if not text:
        return None
    best: float | None = None
    for m in _AMOUNT_WORD.finditer(text):
        raw = m.group(1) or ""
        clean = raw.replace("€", "").replace(" ", "")
        if not clean:
            continue
        # ελληνικές/ευρωπαϊκές μορφές: 4.200.000,00 ή 4,200,000.00 ή 4200000
        if "," in clean and "." in clean:
            if clean.rfind(",") > clean.rfind("."):
                clean = clean.replace(".", "").replace(",", ".")
            else:
                clean = clean.replace(",", "")
        elif "," in clean:
            # 4200000,00 → δεκαδικό· 4,2 (σύντομο) → πιθανό λάθος· κράτα μόνο αν 1-2 ψηφία μετά
            if re.fullmatch(r"\d+,\d{1,2}", clean):
                clean = clean.replace(",", ".")
            else:
                clean = clean.replace(",", "")
        elif "." in clean:
            # 4200000.00 → δεκαδικό μόνο αν 1-2 ψηφία μετά το τελευταίο
            if re.fullmatch(r"\d+\.\d{1,2}", clean):
                pass
            else:
                clean = clean.replace(".", "")
        try:
            v = float(clean)
        except ValueError:
            continue
        if v >= 1000 and v <= 2_000_000_000:  # εύρος λογικό για δημόσια έργα
            if best is None or v > best:
                best = v
    return best


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_dt(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


async def _median_transition(from_stage: str, to_stage: str) -> tuple[int | None, int | None, int | None, int]:
    """(median, p25, p75, n) από τον πίνακα μεταβάσεων — None αν n<MIN_N."""
    db = get_db()
    rows = await db["project_transitions"].find(
        {"from_stage": from_stage, "to_stage": to_stage}).to_list(100_000)
    n = len(rows)
    if n < MIN_N:
        return None, None, None, n
    s = sorted(r["days_elapsed"] for r in rows)
    return s[n // 2], s[int(n * 0.25)], s[int(n * 0.75)], n


async def _project_evidence(project: dict[str, Any]) -> list[str]:
    """Γραμμές απόδειξης: κάθε στάδιο με πηγή."""
    out: list[str] = []
    for s in project.get("stage_history") or []:
        out.append(f"project:{project.get('key')}:stage:{s.get('stage')}:{s.get('source')}:{s.get('source_id')}")
    return out


async def _project_budget(project: dict[str, Any]) -> list[float]:
    """Ποσά από τα έγγραφα του project — structured field Ή κείμενο."""
    db = get_db()
    amounts: list[float] = []
    seen: set[str] = set()
    for s in project.get("stage_history") or []:
        sid = s.get("source_id")
        src = s.get("source")
        if not sid or src not in ("funding_calls", "pre_tender_signals"):
            continue
        key = f"{src}:{sid}"
        if key in seen:
            continue
        seen.add(key)
        try:
            doc = await db[src].find_one({"_id": _oid(sid)})
        except Exception:  # noqa: BLE001
            doc = None
        if not doc:
            continue
        if doc.get("amount_eur"):
            try:
                amounts.append(float(doc["amount_eur"]))
            except (TypeError, ValueError):
                pass
        else:
            # το ποσό είναι μέσα στο κείμενο της απόφασης
            v = extract_amount_from_text(doc.get("enriched_text") or doc.get("description") or "")
            if v:
                amounts.append(v)
    return amounts


def _oid(v: Any) -> Any:
    try:
        from bson import ObjectId

        return ObjectId(v)
    except Exception:
        return v


async def generate_twin(project_key: str, *, force: bool = False) -> dict[str, Any]:
    """Φτιάχνει/ανανεώνει το twin ενός project. Idempotent — versioned."""
    db = get_db()
    project = await db["projects"].find_one({"key": project_key})
    if not project:
        raise LookupError(f"project {project_key} δεν υπάρχει στον γράφο")
    now = _now()
    stages = project.get("stage_history") or []
    stage_set = {s.get("stage") for s in stages}

    # Ήδη published → το twin επιλύεται αντί να προβλέπει
    if "tendered" in stage_set:
        now = _now()
        await db[TWINS].update_one(
            {"key": project_key},
            {"$set": {"status": "RESOLVED", "resolved_by_project": True,
                      "updated_at": now},
             "$setOnInsert": {"key": project_key,
                              "project_title": project.get("canonical_title"),
                              "created_at": now}},
            upsert=True,
        )
        return await db[TWINS].find_one({"key": project_key})

    base_evidence = await _project_evidence(project)
    abstentions: list[str] = []

    # ── 1. Occurrence: P(προκήρυξη) — από κλειστές αλυσίδες ─────────────
    med, p25, p75, n = await _median_transition("included", "tendered")
    occ_evidence = [f"transitions:included→tendered:n={n}"]
    if n >= MIN_N:
        # πιθανότητα εμφάνισης = ιστορικό ποσοστό κλεισίματος (Wilson στο
        # publication_probability· εδώ κρατάμε το μετρημένο εύρος)
        occurrence = statistical_field(
            value=None, lower=None, upper=None, n=n,
            evidence_ids=occ_evidence,
            assumptions=[f"n={n} κλειστές αλυσίδες ένταξη→προκήρυξη"],
        )
        occurrence.probability = None
        occurrence.confidence = min(0.9, 0.35 + 0.05 * min(n, 10))
    else:
        occurrence = abstained_field(f"ανεπαρκείς κλειστές αλυσίδες (n={n}<{MIN_N})")
        abstentions.append("occurrence")

    # ── 2. Publication window: τελευταίο στάδιο + μετρημένη διάρκεια ───
    anchors = [s for s in stages if s.get("stage") in
               ("included", "commitment", "technical_sheet", "consultation")]
    latest_anchor = None
    for s in anchors:
        dt = _as_dt(s.get("date"))
        if dt and (latest_anchor is None or dt > latest_anchor[1]):
            latest_anchor = (s, dt)
    if latest_anchor and n >= MIN_N:
        anchor_stage, anchor_dt = latest_anchor
        window_from = anchor_dt + timedelta(days=p25)
        window_to = anchor_dt + timedelta(days=p75)
        publication_window = statistical_field(
            value={"from": window_from.isoformat(), "to": window_to.isoformat()},
            lower=window_from.isoformat(), upper=window_to.isoformat(), n=n,
            evidence_ids=occ_evidence,
            assumptions=[f"από στάδιο «{anchor_stage}» + διάμεσος {med} μέρες (P25-P75)"],
        )
    else:
        reason = "χωρίς μετρημένη μετάβαση (n<10)" if n < MIN_N else "χωρίς στάδιο-άγκυρα"
        publication_window = abstained_field(reason)
        abstentions.append("publication_window")

    # ── 3. Budget: ποσά από τα έγγραφα του project ──────────────────────
    amounts = await _project_budget(project)
    if amounts:
        budget = deterministic_field(
            value={"min": min(amounts), "max": max(amounts),
                   "last": amounts[-1], "observations": len(amounts)},
            evidence_ids=[f"project:{project_key}:funding_amounts"],
            assumptions=["ποσά από αποφάσεις ένταξης/ανάληψης του ίδιου έργου"],
        )
    else:
        budget = abstained_field("δεν βρέθηκε ποσό στα έγγραφα του έργου")
        abstentions.append("budget")

    # ── 4. CPV families: από τα ίδια τα έγγραφα + τις ΠΡΟΚΗΡΥΞΕΙΣ του γράφου ─
    # Η ροή: ο γράφος συνδέει το έργο με τις διακηρύξεις του (proclamations).
    # Οι διακηρύξεις (tenders) ΕΧΟΥΝ αξιόπιστα CPV — εκεί πάει η ΤΝ, όπως
    # πάει πρώτα στον κατάλογο του χρήστη και μετά στο γράφο.
    cpv_roots: set[str] = set()
    cpv_evidence: list[str] = []
    for s in stages:
        sid, src = s.get("source_id"), s.get("source")
        if not sid or src not in ("tenders", "funding_calls", "pre_tender_signals"):
            continue
        try:
            doc = await db[src].find_one({"_id": _oid(sid)})
        except Exception:  # noqa: BLE001
            doc = None
        if not doc:
            continue
        doc_cpvs: list[str] = list(doc.get("cpv_codes") or [])
        # το κείμενο της απόφασης αναφέρει συχνά τα CPV — fallback
        if not doc_cpvs:
            doc_cpvs = extract_cpv_from_text(
                doc.get("enriched_text") or doc.get("description") or "")
        for c in doc_cpvs:
            cpv_roots.add((c or "")[:2])
        if doc_cpvs:
            cpv_evidence.append(f"project:{project_key}:cpv_roots")

    # Οι ΠΡΟΚΗΡΥΞΕΙΣ του έργου (αριθμοί διακήρυξης από τον γράφο) → tenders
    proclamations = [str(p) for p in (project.get("proclamations") or []) if p]
    if proclamations:
        tdocs = await db["tenders"].find(
            {"$or": [{"source_id": {"$in": proclamations}},
                     {"refs.proclamation_no": {"$in": proclamations}}]},
            {"cpv_codes": 1, "_id": 1},
        ).limit(50).to_list(50)
        for t in tdocs:
            for c in (t.get("cpv_codes") or []):
                cpv_roots.add((c or "")[:2])
        if tdocs:
            cpv_evidence.append(f"project:{project_key}:proclamation_cpvs")

    if cpv_roots:
        cpv_families = deterministic_field(
            value=sorted(cpv_roots),
            evidence_ids=cpv_evidence or [f"project:{project_key}:cpv_roots"],
            assumptions=["CPV roots από τα συνδεδεμένα έγγραφα + προκηρύξεις του έργου"],
        )
    else:
        cpv_families = abstained_field("δεν υπάρχουν CPV στα συνδεδεμένα έγγραφα")
        abstentions.append("cpv_families")

    # ── 5-7. Lots & eligibility ΑΠΟ ΑΝΑΛΟΓΑ ΙΣΤΟΡΙΚΑ (v1.1) ─────────────
    # analogues: κλειστά projects ίδιου CPV root → τα tenders τους
    analogues: list[str] = []
    analogue_tenders: list[dict[str, Any]] = []
    if cpv_roots:
        seen_keys: set[str] = set()
        cursor = db["projects"].find(
            {"key": {"$ne": project_key},
             "stage_history.stage": "tendered"}).sort("last_seen", -1).limit(300)
        async for p in cursor:
            p_roots: set[str] = set()
            p_tenders: list[dict[str, Any]] = []
            for s in p.get("stage_history") or []:
                if s.get("source") != "tenders" or not s.get("source_id"):
                    continue
                try:
                    d = await db["tenders"].find_one({"_id": _oid(s.get("source_id"))})
                except Exception:  # noqa: BLE001
                    d = None
                if not d:
                    continue
                p_tenders.append(d)
                for c in d.get("cpv_codes") or []:
                    p_roots.add((c or "")[:2])
            if not (p_roots & cpv_roots):
                continue
            if p["key"] not in seen_keys:
                seen_keys.add(p["key"])
                analogues.append(p["key"])
            analogue_tenders.extend(p_tenders)
            if len(analogues) >= 8:
                break

    # Lots: μέσος αριθμός ειδών (items) των ανάλογων διακηρύξεων
    lot_counts = [len(t.get("items") or []) for t in analogue_tenders
                  if t.get("items")]
    if lot_counts and len(lot_counts) >= 3:
        avg = sum(lot_counts) / len(lot_counts)
        lots = deterministic_field(
            value={"estimated_lots": round(avg), "analogues": len(lot_counts),
                   "range": [min(lot_counts), max(lot_counts)]},
            evidence_ids=[f"analogue:tender:{t.get('_id')}" for t in analogue_tenders[:8]],
            assumptions=["μέσος αριθμός ειδών από ανάλογες διακηρύξεις ίδιου CPV"],
            method="STATISTICAL",
        )
    else:
        lots = abstained_field("δεν υπάρχουν αρκετά ανάλογα ιστορικά για διάρθρωση (v1.1)")
        abstentions.append("lots")

    # Eligibility: απαιτήσεις από analyzer reports των ανάλογων
    eligibility_refs: list[dict[str, Any]] = []
    for t in analogue_tenders[:6]:
        rep = await db["agent_reports"].find_one(
            {"tender_id": t.get("_id"), "kind": "tender_analyzer",
             "status": "completed"})
        payload = (rep or {}).get("payload") or {}
        req_docs = payload.get("required_documents") or []
        if req_docs:
            eligibility_refs.append({
                "tender": (t.get("title") or "")[:120],
                "required_documents": req_docs[:8],
            })
    if eligibility_refs:
        eligibility = deterministic_field(
            value={"from_analogues": eligibility_refs[:4]},
            confidence=0.6,
            evidence_ids=[f"analogue:tender:{t.get('_id')}" for t in analogue_tenders[:6]],
            assumptions=["οικογένειες απαιτήσεων από αναλυμένες ανάλογες διακηρύξεις"],
            method="RETRIEVAL_AUGMENTED_MODEL",
        )
    else:
        eligibility = abstained_field(
            "δεν υπάρχουν αναλυμένα ανάλογα ιστορικά ακόμα — το πεδίο γεμίζει όσο κλείνουν αλυσίδες")
        abstentions.append("eligibility")

    incumbents = abstained_field("δεν προβλέπονται κάτοχοι στο v1")
    competitors = abstained_field("δεν προβλέπονται ανταγωνιστές στο v1")

    # Ανάλογα ιστορικά έργα (evidence) — ήδη γεμάτο από πάνω

    existing = await db[TWINS].find_one({"key": project_key})

    non_abstained = [f for f in (occurrence, publication_window, budget, cpv_families)
                     if not f.abstained]
    overall = round(sum(f.confidence for f in non_abstained) / len(non_abstained), 3) \
        if non_abstained else 0.0

    doc = {
        "key": project_key,
        "project_title": project.get("canonical_title"),
        "authority": (project.get("authorities") or [""])[0],
        "status": "ACTIVE",
        "version": 0,  # συμπληρώνεται παρακάτω (change detection)
        "fields": {
            "occurrence": occurrence.to_dict(),
            "publication_window": publication_window.to_dict(),
            "budget": budget.to_dict(),
            "cpv_families": cpv_families.to_dict(),
            "lots": lots.to_dict(),
            "eligibility": eligibility.to_dict(),
            "incumbents": incumbents.to_dict(),
            "competitors": competitors.to_dict(),
        },
        "overall_confidence": overall,
        "abstention_reasons": abstentions,
        "analogues": analogues,
        "evidence": base_evidence,
        "model_version": MODEL_VERSION,
        "created_at": existing.get("created_at") if existing else now,
        "updated_at": now,
    }

    # ── Change detection ────────────────────────────────────────────────────
    # Χωρίς αλλαγή δεδομένων ΔΕΝ αυξάνεται η έκδοση ούτε γράφεται snapshot —
    # (αλλιώς ~48 άχρηστα snapshots/ημέρα ανά twin από τον 30λεπτο κύκλο).
    payload_for_hash = {
        "fields": doc["fields"],
        "overall_confidence": doc["overall_confidence"],
        "evidence": doc["evidence"],
        "abstention_reasons": doc["abstention_reasons"],
    }
    new_digest = hashlib.sha256(str(payload_for_hash).encode("utf-8")).hexdigest()
    if existing and existing.get("payload_hash") == new_digest:
        doc["version"] = existing.get("version") or 0
        doc["created_at"] = existing.get("created_at")
        await db[TWINS].update_one(
            {"key": project_key},
            {"$set": {"updated_at": now}})
        return doc
    version = (existing.get("version") or 0) + 1 if existing else 1
    doc["version"] = version
    doc["payload_hash"] = new_digest
    await db[TWINS].update_one({"key": project_key}, {"$set": doc}, upsert=True)
    await _snapshot(project_key, version, doc)
    return doc


async def _snapshot(twin_key: str, version: int, doc: dict[str, Any]) -> None:
    """Immutable snapshot — μόνο INSERT, ποτέ update (spec §10.1)."""
    db = get_db()
    payload = {"fields": doc["fields"], "overall_confidence": doc["overall_confidence"]}
    digest = hashlib.sha256(str(payload).encode("utf-8")).hexdigest()[:16]
    existing = await db[SNAPSHOTS].find_one({"twin_key": twin_key, "twin_version": version})
    if existing:
        return  # idempotent — δεν ξαναγράφουμε ιστορικό
    await db[SNAPSHOTS].insert_one({
        "twin_key": twin_key,
        "twin_version": version,
        "forecast_as_of": _now(),
        "payload_hash": digest,
        "payload": payload,
        "registered_before_outcome": True,
    })


async def list_twins(*, status: str | None = None, limit: int = 50) -> dict[str, Any]:
    db = get_db()
    q: dict[str, Any] = {}
    if status:
        q["status"] = status
    cursor = db[TWINS].find(q).sort("updated_at", -1).limit(limit)
    items = []
    async for d in cursor:
        d.pop("_id", None)
        for k in ("created_at", "updated_at"):
            if isinstance(d.get(k), datetime):
                d[k] = d[k].isoformat()
        items.append(d)
    return {"items": items, "total": await db[TWINS].count_documents(q)}


async def get_twin(project_key: str) -> dict[str, Any] | None:
    db = get_db()
    d = await db[TWINS].find_one({"key": project_key})
    if not d:
        return None
    d.pop("_id", None)
    for k in ("created_at", "updated_at"):
        if isinstance(d.get(k), datetime):
            d[k] = d[k].isoformat()
    return d


async def refresh_all_twins(*, limit: int = 0) -> dict[str, Any]:
    """Ξαναγεννά twins για ενεργά projects (όχι tendered)."""
    db = get_db()
    q = {"current_stage": {"$ne": "tendered"},
         "$or": [{"stage_history.stage": {"$in": ["included", "commitment", "technical_sheet"]}},
                 {"stage_history.stage": "consultation"}]}
    cursor = db["projects"].find(q)
    if limit:
        cursor = cursor.limit(limit)
    generated = 0
    failed = 0
    async for p in cursor:
        try:
            await generate_twin(p["key"])
            generated += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("twin generation failed for {}: {}", p["key"], exc)
            failed += 1
    logger.info("twins refresh: generated={} failed={}", generated, failed)
    return {"generated": generated, "failed": failed,
            "total_twins": await db[TWINS].count_documents({})}
