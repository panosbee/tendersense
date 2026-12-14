"""🔎 Ο ΣΥΝΔΕΤΗΡΑΣ — Tender Intelligence (Dark Room → Drawer + Κάλχας!).

ΔΕΙΧΝΕΙ τι «χρυσάφι» αφορά ένα έργο/φορέα/ανάδοχο:
  • signals (isolated!) με VERIFIED entity match (3499 entities του γράφου!)
  • reports (συνθέσεις) που αναφέρουν τα ονόματα
  • themes + πηγές — ΠΑΝΤΑ «προς διερεύνηση»!

ΓΡΑΜΜΗ ΕΜΠΙΣΤΟΣΥΝΗΣ (η απόφαση του χρήστη!):
  • ΜΟΝΟ entity-verified matches — ΠΟΤΕ raw dump, ΠΟΤΕ LLM proposals!
  • Normalized matching (accent-fold: «ΑΘΗΝΑΙΩΝ» == «Αθηναίων»!)
  • Πάντα με πηγή + «η αξιολόγηση ανήκει στον άνθρωπο»!
"""
from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


def _s_variants(nn: str) -> list[str]:
    """ς/σ word-final variants: το canonical του build = casefold-only
    («γενικο νοσοκομειο λαμιας»!) αλλά το _norm κάνει ς→σ («...λαμιασ»!) —
    τα edges ψάχνονται ΚΑΙ ΜΕ ΤΙΣ ΔΥΟ μορφές (αλλιώς χάνονται τα μισά!).
    """
    return list({nn, re.sub(r"σ(?=\s|$)", "ς", nn)})


def _matches(names_n: list[str], text_n: str) -> bool:
    """Pure: normalized containment (όνομα μέσα στο κείμενο)."""
    return any(n in text_n for n in names_n if len(n) >= 5)


async def _tender_names(db: Any, tender_id: str) -> dict[str, Any]:
    """Τα ονόματα/ΑΦΜ του tender (authority + ανάδοχος!)."""
    from bson import ObjectId

    doc = None
    try:
        doc = await db["tenders"].find_one(
            {"_id": ObjectId(tender_id)},
            {"title": 1, "authority_name": 1, "awarded_supplier_name": 1,
             "source_id": 1})
    except Exception:  # noqa: BLE001
        pass
    if not doc:
        return {}
    names: list[str] = []
    for k in ("authority_name", "awarded_supplier_name"):
        v = str(doc.get(k) or "").strip()
        if len(v) >= 5 and v not in names:
            names.append(v)
    # + από tender_awards (real awards!)
    try:
        aw = await db["tender_awards"].find_one(
            {"$or": [{"tender_id": str(doc.get("_id"))},
                     {"tender_source_id": str(doc.get("source_id") or "")}]},
            {"award_contractor": 1, "tender_authority": 1})
        if aw:
            for k in ("award_contractor", "tender_authority"):
                v = str(aw.get(k) or "").strip()
                if len(v) >= 5 and v not in names:
                    names.append(v)
    except Exception:  # noqa: BLE001
        pass
    return {"title": str(doc.get("title") or "")[:160], "names": names}


async def _graph_chain(
    db: Any, names_n: list[str], signals_for: Any = None,
) -> list[dict[str, Any]]:
    """🔗 V3+V4 MULTI-HOP: τι αγοράζει → ποιοι ΑΛΛΟΙ το ίδιο (market_edges!).

    «ΠΓΝΘ ΑΧΕΠΑ → PROCURES → συντήρηση αιμοκάθαρσης» (με evidence_quote!) —
    και ποιοι άλλοι (NIKKISO κ.ά.) το αγοράζουν/προμηθεύουν.
    V4: τα signals των «άλλων» (signals_for callback — ΩΣΤΕ «ο προμηθευτής
    έχει σήμα?» σε ΕΝΑ ταξίδι, in-memory, μηδέν extra queries!).
    """
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for nn in names_n[:3]:
        try:
            edges = await db["market_edges"].find(
                {"src_canonical": {"$in": _s_variants(nn)},
                 "relation": {"$in": ["PROCURES", "SUPPLIES", "FUNDED_BY"]},
                 "dst_canonical": {"$exists": True, "$ne": ""}},
                {"relation": 1, "src_text": 1, "src_canonical_name": 1,
                 "dst_text": 1, "dst_canonical": 1, "confidence": 1,
                 "evidence_quote": 1}).sort("confidence", -1).limit(3).to_list(3)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[TenderIntel] chain edges failed: %s", exc)
            continue
        for e in edges:
            dn = str(e.get("dst_canonical") or "")
            obj = str(e.get("dst_text") or "").strip()
            if not dn or not obj or dn in seen:
                continue
            seen.add(dn)
            others: list[dict[str, Any]] = []
            try:
                rows = await db["market_edges"].find(
                    {"dst_canonical": {"$in": _s_variants(dn)},
                     "relation": e.get("relation"),
                     "src_canonical": {"$nin": _s_variants(nn)}},
                    {"src_text": 1, "src_canonical_name": 1}).limit(8).to_list(8)
                seen_names: set[str] = set()
                for o in rows:
                    oname = str(o.get("src_canonical_name")
                                or o.get("src_text") or "").strip()
                    key = oname.casefold()
                    if (oname and len(oname) >= 5
                            and key not in seen_names
                            and key != str(e.get("src_text") or "").casefold()):
                        seen_names.add(key)
                        entry: dict[str, Any] = {"name": oname[:60]}
                        # V4: Ο «άλλος» έχει ΣΗΜΑΤΑ? (in-memory!)
                        if signals_for is not None:
                            try:
                                oh = signals_for([oname])
                                if oh:
                                    entry["signal_count"] = len(oh)
                                    entry["signals"] = [
                                        {"summary": str(h.get("summary") or "")}
                                        for h in oh[:1]]
                            except Exception:  # noqa: BLE001
                                pass
                        others.append(entry)
                # Τα «άλλα» ΜΕ σήματα = ΠΡΩΤΑ (το χρυσάφι!)
                others.sort(key=lambda x: -(x.get("signal_count") or 0))
            except Exception:  # noqa: BLE001
                pass
            out.append({
                "subject": str(e.get("src_canonical_name")
                               or e.get("src_text") or "")[:60],
                "relation": e.get("relation"),
                "object": obj[:80],
                "evidence": str(e.get("evidence_quote") or ""),
                "confidence": e.get("confidence"),
                "others": others[:4],
            })
    return out


async def tender_intelligence(
    db: Any, *,
    tender_id: str = "",
    names: list[str] | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Ο συνδετήρας: tender/ονόματα → signals + reports (verified-only!).

    V2 MULTI-HOP: tender → αγορά (top contractors CPV!) → τα signals ΤΟΥΣ
    («οι παίκτες της αγοράς σου — έχουν ιστορικό?»).
    """
    from backend.core.investsense.darkweb_linking import (
        _norm,
        is_generic_entity,
    )

    meta: dict[str, Any] = {}
    if tender_id:
        meta = await _tender_names(db, tender_id)
        names = list(meta.get("names") or [])
    names = [str(n) for n in (names or []) if n and len(str(n)) >= 5]
    if not names:
        return {"available": False,
                "reason": "Χωρίς επαρκή ονόματα για επαληθεύσιμη συσχέτιση."}

    names_n = [_norm(n) for n in names]

    # Φόρτωσε τα linked signals ΜΙΑ φορά (verified!) — match in-memory!
    linked_docs: list[dict[str, Any]] = []
    try:
        cursor = db["dark_signals_raw"].find(
            {"linked_entities.0": {"$exists": True}},
            {"title": 1, "article_title": 1, "sanitized_summary": 1, "text": 1,
             "channel_name": 1, "source_type": 1, "collected_at": 1,
             "source_url": 1, "linked_entities": 1, "triage_result": 1},
        ).sort("collected_at", -1).limit(400)
        async for d in cursor:
            linked_docs.append(d)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[TenderIntel] signal load failed: %s", exc)

    def _strong_name_match(entity_n: str, target_n: str) -> bool:
        """Whole-phrase match only; no arbitrary substring or legal boilerplate."""
        if not entity_n or len(entity_n) < 4 or is_generic_entity(entity_n):
            return False
        if not target_n or is_generic_entity(target_n):
            return False
        if entity_n == target_n:
            return True
        padded_en = f" {entity_n} "
        padded_tn = f" {target_n} "
        return padded_en in padded_tn or padded_tn in padded_en

    def _hits_for(target_n: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for d in linked_docs:
            matched = []
            for e in (d.get("linked_entities") or []):
                en = _norm(str(e.get("name") or ""))
                if any(_strong_name_match(en, tn) for tn in target_n):
                    matched.append(str(e.get("name") or ""))
            if not matched:
                continue
            tr = d.get("triage_result") or {}
            out.append({
                "title": (d.get("title") or d.get("article_title") or ""),
                "summary": (d.get("sanitized_summary")
                            or d.get("text") or ""),
                "source": d.get("channel_name") or d.get("source_type"),
                "source_type": d.get("source_type"),
                "collected_at": d.get("collected_at"),
                "url": d.get("source_url") or "",
                "entities": matched[:5],
                "themes": (tr.get("themes") or d.get("themes") or []),
                "verdict": tr.get("verdict"),
            })
        return out

    hits = _hits_for(names_n)

    # Market-player signals are deliberately not returned in Phase 0. The
    # same global items were previously broadcast to every contractor; they
    # are only shown after a per-tender LLM relevance assessment.
    related: list[dict[str, Any]] = []

    # REPORTS — συνθέσεις που αναφέρουν τα ονόματα!
    reports: list[dict[str, Any]] = []
    try:
        cursor = db["dark_whisper_syntheses"].find(
            {}, {"hypothesis": 1, "reasoning": 1, "attribution_text": 1,
                 "verdict": 1, "confidence": 1, "created_at": 1,
                 "research_papers": 1},
        ).sort("created_at", -1).limit(250)
        async for d in cursor:
            text_n = _norm(
                str(d.get("hypothesis") or "") + " "
                + str(d.get("reasoning") or "") + " "
                + str(d.get("attribution_text") or ""))
            if not _matches(names_n, text_n):
                continue
            reports.append({
                "headline": (d.get("hypothesis") or ""),
                "verdict": d.get("verdict"),
                "confidence": d.get("confidence"),
                "created_at": d.get("created_at"),
                "research_papers": (d.get("research_papers") or [])[:3],
            })
    except Exception as exc:  # noqa: BLE001
        logger.warning("[TenderIntel] reports failed: %s", exc)

    # THEMES κατανομή!
    themes: dict[str, int] = {}
    for h in hits:
        for t in (h.get("themes") or []):
            themes[t] = themes.get(t, 0) + 1

    # 🔗 V3+V4 MULTI-HOP: τι αγοράζει (edges!) + ποιοι άλλοι το ίδιο —
    # με τα ΔΙΚΑ ΤΟΥΣ signals (signals_for=_hits_for — in-memory, μηδέν queries!)
    chain = await _graph_chain(db, names_n, signals_for=_hits_for)

    if not hits and not reports and not related and not chain:
        return {"available": False,
                "reason": ("Δεν βρέθηκαν άμεσες, μη-γενικές αναφορές για τον "
                           "φορέα/ανάδοχο. Τα σήματα παικτών αγοράς εμφανίζονται "
                           "μόνο μετά από αξιολόγηση συνάφειας."),
                "names_checked": names[:4]}

    return {
        "available": True,
        "subject": (meta.get("title") or " — ".join(names[:2])),
        "names": names[:4],
        "signals": hits[:limit],
        "signals_total": len(hits),
        "related_players": related[:4],
        "chain": chain[:4],
        "reports": reports[:limit],
        "reports_total": len(reports),
        "themes": themes,
        "assessment_status": "pending",
        "note": ("Υποψήφιες αναφορές από δημόσιες πηγές, προς διερεύνηση — "
                 "η συνάφεια δεν έχει αξιολογηθεί από LLM· η τελική αξιολόγηση "
                 "ανήκει στον άνθρωπο."),
    }
