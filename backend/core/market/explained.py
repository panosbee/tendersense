"""📉 Γιατί κινήθηκε — evidence pack + αφήγηση ΜΕ citations (ΟΧΙ πρόβλεψη!).

Deterministic evidence (αριθμημένο [1]..[n]): τιμή/z-score, ταυτότητα γράφου,
πρόσφατες συμβάσεις (νέα awards), ειδήσεις 30ημ που ΑΝΑΦΕΡΟΥΝ την εταιρεία
(mentions — deterministic!), κυρώσεις. Το LLM = NARRATOR ΜΟΝΟ: κάθε πρόταση
πρέπει να έχει [n] citation — πρόταση χωρίς απόδειξη ΚΟΒΕΤΑΙ (fallback).
Cache 1/ημέρα/εταιρεία. ΠΟΤΕ πρόβλεψη, ΠΟΤΕ επενδυτική συμβουλή.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

EXPLANATIONS = "market_explanations"
Z_TRIGGER = 2.0
NEWS_DAYS = 30
MAX_NEWS = 5
MAX_CONTRACTS = 6


_GEN_NAME_TOKENS = frozenset({
    "εταιρεια", "εταιρια", "ανωνυμη", "ανωνυμοσ", "εμπορικη", "βιομηχανικη",
    "μονοπροσωπη", "περιορισμενησ", "ελληνικη", "ελληνικησ", "ομιλοσ",
    "συμμετοχων", "συμμετοχησ", "τεχνικη", "κατασκευαστικη",
})


def mentions_any(text: str, names: list[str]) -> bool:
    """Pure: mention-aware matching (ανθεκτικό σε ΕΤΑΙΡΙΑ/ΕΤΑΙΡΕΙΑ κ.λπ.).

    (1) strict full-name (word-bounded) · (2) distinctive brand tokens:
    όλα στο κείμενο (≥2 tokens) ή το μοναδικό brand (π.χ. «JUMBO»).
    Generic εταιρικές λέξεις ΔΕΝ μετράνε (ποτέ false positive από αυτές).
    """
    from backend.core.investsense.darkweb_linking import _norm, mentions

    t = _norm(text)
    toks = set(t.split())
    for nm in names:
        if not nm:
            continue
        if mentions(text, nm):
            return True
        nm_toks = [x for x in _norm(nm).split()
                   if len(x) >= 5 and x not in _GEN_NAME_TOKENS]
        if len(nm_toks) == 1 and nm_toks[0] in toks:
            return True
        if len(nm_toks) >= 2 and sum(
                1 for x in nm_toks if x in toks) >= 2:
            return True
    return False


def _fmt_eur(v: Any) -> str:
    try:
        return f"€{float(v):,.0f}"
    except (TypeError, ValueError):
        return "€—"


def _parse_explained(text: str, n_ev: int) -> dict[str, Any] | None:
    """Pure: JSON → {narrative, confidence, gaps} με VALIDATION citations.

    Αν λιγότερες από τις μισές προτάσεις έχουν έγκυρο [n] → None (fallback!).
    """
    import json as _json

    m = re.search(r"\{[\s\S]*\}", text or "")
    if not m:
        return None
    try:
        data = _json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None
    narrative = str((data or {}).get("narrative") or "").strip()
    if not narrative:
        return None
    conf = str((data or {}).get("confidence") or "low").lower()
    if conf not in ("low", "medium", "high"):
        conf = "low"
    gaps = [str(g)[:160] for g in ((data or {}).get("gaps") or [])[:3]]
    sentences = [s.strip() for s in re.split(r"(?<=[.!;·])\s+", narrative)
                 if s.strip()]
    if not sentences:
        return None
    cited = 0
    for s in sentences:
        ids = [int(x) for x in re.findall(r"\[(\d+)\]", s)]
        if any(1 <= i <= n_ev for i in ids):
            cited += 1
    if cited * 2 < len(sentences):
        return None  # οι μισές+ χωρίς απόδειξη = κόβεται!
    return {"narrative": narrative[:1200], "confidence": conf,
            "gaps": gaps}


def _fallback_narrative(evidence: list[dict[str, Any]]) -> str:
    """Deterministic αφήγηση όταν το LLM λείψει/αποτύχει — ΠΑΝΤΑ με [n]."""
    if not evidence:
        return "Δεν βρέθηκαν επαρκή γεγονότα για εξήγηση της κίνησης."
    parts = ["Η κίνηση συμπίπτει χρονικά με τα παρακάτω γεγονότα:"]
    for e in evidence[:5]:
        parts.append(f"[{e['id']}] {e['text'][:180]}")
    parts.append("Συσχέτιση ≠ αιτιότητα — τα γεγονότα είναι προς διερεύνηση.")
    return " ".join(parts)


_SYSTEM = """Είσαι αναλυτής κεφαλαιαγοράς. Σου δίνονται ΑΡΙΘΜΗΜΕΝΑ evidence
[1]..[n] για κίνηση μετοχής εισηγμένης στο ΧΑΑ. Γράψε 3-5 σύντομες προτάσεις
που συνδέουν την κίνηση με τα ΠΙΟ ΣΧΕΤΙΚΑ evidence.

ΑΥΣΤΗΡΟΙ ΚΑΝΟΝΕΣ:
- ΚΑΘΕ πρόταση ΠΡΕΠΕΙ να περιέχει τουλάχιστον ένα citation [n] από τα evidence.
- ΜΗΝ προβλέπεις τιμή/κατεύθυνση. ΜΗΝ δίνεις επενδυτική συμβουλή.
- Αν τα evidence ΔΕΝ εξηγούν την κίνηση: πες το ρητά («δεν προκύπτει σαφής
  σύνδεση από τα διαθέσιμα γεγονότα [n]») — ΜΗΝ εφευρείς αιτίες!
- Μόνο ελληνικά, χωρίς εισαγωγικά/φλυαρίες. confidence: low|medium|high.

Απάντησε ΜΟΝΟ με JSON:
{"narrative": "...[1]...", "confidence": "low|medium|high",
 "gaps": ["τι θα βοηθούσε να μάθουμε"]}"""


async def build_evidence(
    db: Any, mc: dict[str, Any], quote: dict[str, Any] | None,
    *, days: int = NEWS_DAYS,
) -> list[dict[str, Any]]:
    """Deterministic evidence pack (αριθμημένο) — ΠΟΤΕ LLM εδώ!"""
    ev: list[dict[str, Any]] = []

    def add(kind: str, text: str, url: str | None = None) -> None:
        ev.append({"id": len(ev) + 1, "kind": kind, "text": text,
                   "url": url})

    vat = str(mc.get("vat") or "")
    name = str(mc.get("name") or "")

    if quote:
        add("price",
            f"Μετοχή {quote.get('ticker')} ({name}): "
            f"€{quote.get('last_close')} · "
            f"1ημ {quote.get('pct_1d')}% · 5ημ {quote.get('pct_5d')}% · "
            f"20ημ {quote.get('pct_20d')}% · z20={quote.get('z20')} "
            f"(κλείσιμο {quote.get('last_date')})")

    add("company",
        f"{name} · ΑΦΜ {vat} · {mc.get('n_contracts') or 0} συμβάσεις · "
        f"{_fmt_eur(mc.get('total_eur'))} σύνολο · "
        f"{mc.get('n_orgs') or 0} φορείς"
        + (f" · top {mc.get('top_pct')}% γράφου"
           if mc.get("top_pct") else "")
        + (" · εισηγμένη ΧΑΑ (χωρίς δημόσιες συμβάσεις στο γράφο)"
           if mc.get("listed_only") else ""))

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)

    # 1) Πρόσφατες συμβάσεις (νέα awards!) — deterministic query.
    try:
        cur = db["kimdis_contracts"].find(
            {"contract_signed_date": {"$gte": cutoff},
             "contractors.vat_number": {"$regex": re.escape(vat[-9:]) + "$"}},
            {"title": 1, "contract_budget": 1, "total_cost_without_vat": 1,
             "contract_signed_date": 1, "authority": 1,
             "authority_name": 1, "organization": 1, "adam": 1},
        ).sort("contract_signed_date", -1).limit(MAX_CONTRACTS)
        async for c in cur:
            val = c.get("contract_budget") or c.get("total_cost_without_vat")
            auth = (c.get("authority") or c.get("authority_name")
                    or c.get("organization") or "")
            dt = str(c.get("contract_signed_date"))[:10]
            add("contract",
                f"Σύμβαση {dt}: {str(c.get('title') or '')[:110]}"
                + (f" — {str(auth)[:80]}" if auth else "")
                + f" ({_fmt_eur(val)})")
    except Exception as exc:  # noqa: BLE001
        logger.warning("explained contracts skipped: %s", exc)

    # 2) Ειδήσεις 30ημ που ΑΝΑΦΕΡΟΥΝ την εταιρεία (deterministic mentions!)
    try:
        names = [name] + [str(a) for a in (mc.get("aliases") or [])][:4]
        cur = db["invest_signals"].find(
            {"observed_at": {"$gte": cutoff}},
            {"title": 1, "summary": 1, "authority": 1, "source_url": 1,
             "observed_at": 1, "source": 1},
        ).sort("observed_at", -1).limit(1500)
        found = 0
        async for s in cur:
            text = (f"{s.get('title') or ''} {s.get('summary') or ''} "
                    f"{s.get('authority') or ''}")  # issuer στο authority (ΧΑ!)
            if not mentions_any(text, names):
                continue
            dt = str(s.get("observed_at") or "")[:10]
            add("news",
                f"Είδηση {dt} ({s.get('authority') or s.get('source')}): "
                f"{str(s.get('title') or '')[:120]}",
                url=s.get("source_url") or None)
            found += 1
            if found >= MAX_NEWS:
                break
    except Exception as exc:  # noqa: BLE001
        logger.warning("explained news skipped: %s", exc)

    # 3) Κυρώσεις
    san = mc.get("sanctions") or {}
    if san.get("hit"):
        ents = ", ".join(str(e)[:40] for e in (san.get("entries") or [])[:2])
        add("sanctions", f"⚠️ Αναφορά σε λίστα κυρώσεων: {ents or '—'}")

    return ev


async def explain_move(
    db: Any, vat: str, *, force: bool = False,
) -> dict[str, Any]:
    """«Γιατί κινήθηκε;» — evidence + narrator (cached 1/ημέρα/εταιρεία!)."""
    from backend.core.market_graph.companies import normalize_vat

    vat = normalize_vat(vat)
    if not vat:
        return {"available": False, "reason": "Μη έγκυρο ΑΦΜ."}
    mc = await db["market_companies"].find_one({"vat": vat})
    if not mc:
        # LISTED-ONLY fallback: εισηγμένη ΧΩΡΙΣ γράφο ΚΗΜΔΗΣ (Aegean,
        # Coca-Cola HBC...) — explain από τιμή + ειδήσεις + ανακοινώσεις!
        from backend.core.market.prices import load_listing

        row = next((r for r in load_listing()
                    if str(r.get("afm") or "") == vat), None)
        if not row:
            return {"available": False,
                    "reason": "Η εταιρεία δεν είναι στον γράφο αγοράς."}
        mc = {
            "vat": vat,
            "name": row.get("name") or row.get("ticker"),
            "aliases": [row.get("matched_name")] if row.get("matched_name")
            else [],
            "n_contracts": 0, "total_eur": 0, "decayed_eur": 0,
            "n_orgs": 0, "listed_only": True,
        }
    quote = await db["market_quotes"].find_one({"afm": vat})
    if not quote:
        return {"available": False,
                "reason": "Δεν υπάρχουν δεδομένα μετοχής (εκτός ΧΑΑ ή χωρίς "
                          "τιμές ακόμα).",
                "ticker": None}
    z = quote.get("z20")
    today = date.today().isoformat()
    qdate = quote.get("last_date")

    if not force:
        cached = await db[EXPLANATIONS].find_one(
            {"vat": vat, "date": today})
        if cached and cached.get("quote_date") == qdate:
            return {**{k: v for k, v in cached.items() if k != "_id"},
                    "cached": True}

    base = {"vat": vat, "name": mc.get("name"),
            "ticker": quote.get("ticker"), "z20": z,
            "pct_5d": quote.get("pct_5d"), "date": today,
            "quote_date": qdate}

    if z is None or abs(float(z)) < Z_TRIGGER:
        out = {**base, "available": False,
               "reason": (f"Καμία ασυνήθιστη απόκλιση (z={z}) — "
                          "δεν χρειάζεται εξήγηση κίνησης.")}
        await db[EXPLANATIONS].update_one(
            {"vat": vat, "date": today}, {"$set": out}, upsert=True)
        return out

    evidence = await build_evidence(db, mc, quote)
    narrative = None
    confidence = "low"
    gaps: list[str] = []
    used_llm = False
    if evidence:
        try:
            import asyncio as _asyncio

            from backend.config import get_settings
            from backend.core.ai.llm_client import NO_THINKING, get_llm_client

            payload = "\n".join(
                f"[{e['id']}] {e['text']}" for e in evidence)
            client = get_llm_client()
            resp = await _asyncio.wait_for(
                client.chat.completions.create(
                    model=get_settings().llm_model_flash,
                    messages=[
                        {"role": "system", "content": _SYSTEM},
                        {"role": "user", "content": payload},
                    ],
                    temperature=0.0, max_tokens=700,
                    extra_body=NO_THINKING),
                timeout=40.0)
            parsed = _parse_explained(
                (resp.choices[0].message.content or ""), len(evidence))
            if parsed:
                narrative = parsed["narrative"]
                confidence = parsed["confidence"]
                gaps = parsed["gaps"]
                used_llm = True
        except Exception as exc:  # noqa: BLE001 — ποτέ δεν σπάει
            logger.warning("explained llm skipped: %s", exc)

    if not narrative:
        narrative = _fallback_narrative(evidence)
        confidence = "low"
    out = {**base, "available": True, "narrative": narrative,
           "confidence": confidence, "gaps": gaps,
           "evidence": evidence, "llm": used_llm,
           "created_at": datetime.now(timezone.utc),
           "disclaimer": ("Συσχέτιση ≠ αιτιότητα. Πιθανές συνδέσεις βάσει "
                          "δημοσίων δεδομένων — ΟΧΙ επενδυτική συμβουλή.")}
    try:
        await db[EXPLANATIONS].update_one(
            {"vat": vat, "date": today}, {"$set": out}, upsert=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("explained cache write skipped: %s", exc)
    return out

BRIEFS = "market_briefs"

_BRIEF_SYSTEM = """Είσαι αναλυτής κεφαλαιαγοράς. Σου δίνονται οι σημερινές
αξιόλογες κινήσεις εισηγμένων στο ΧΑΑ (|z|>=2 vs 20ημ) με τα evidence τους.
Γράψε 2-4 προτάσεις σύνοψης: «τι κινήθηκε σήμερα και γιατί».

ΑΥΣΤΗΡΟΙ ΚΑΝΟΝΕΣ:
- ΚΑΘΕ πρόταση ΠΡΕΠΕΙ να περιέχει citation [n] από τις κινήσεις.
- Ανέφερε ticker/εταιρεία + % + z.
- ΜΗΝ προβλέπεις τιμή/κατεύθυνση. ΜΗΝ δίνεις επενδυτική συμβουλή.
- Αν για μια κίνηση δεν προκύπτει αιτία, πες το ρητά — ΜΗΝ εφευρείς.
- Μόνο ελληνικά. JSON: {"narrative": "...", "confidence": "low|medium|high"}"""


async def market_brief(db: Any, *, force: bool = False) -> dict[str, Any]:
    """🧠 Σύνοψη ημέρας (LLM) πάνω στα explained moves — cache/ημέρα."""
    today = date.today().isoformat()
    if not force:
        cached = await db[BRIEFS].find_one({"date": today})
        if cached:
            return {**{k: v for k, v in cached.items() if k != "_id"},
                    "cached": True}

    quotes = await db["market_quotes"].find(
        {"z20": {"$ne": None}},
        {"ticker": 1, "afm": 1, "name": 1, "last_close": 1,
         "last_date": 1, "pct_1d": 1, "pct_5d": 1, "z20": 1},
    ).to_list(500)
    movers = sorted(
        (q for q in quotes
         if q.get("z20") is not None and abs(float(q["z20"])) >= Z_TRIGGER),
        key=lambda q: -abs(float(q.get("z20") or 0)))[:4]
    base = {
        "date": today,
        "movers": [{
            "ticker": q.get("ticker"), "name": q.get("name"),
            "afm": q.get("afm"), "pct_1d": q.get("pct_1d"),
            "pct_5d": q.get("pct_5d"), "z20": q.get("z20"),
        } for q in movers],
    }
    if not movers:
        out = {**base, "available": False,
               "reason": "Καμία αξιόλογη απόκλιση (|z| ≥ 2) σήμερα."}
        await db[BRIEFS].update_one(
            {"date": today}, {"$set": out}, upsert=True)
        return out

    lines: list[str] = []
    for i, q in enumerate(movers, 1):
        try:
            ex = await explain_move(db, str(q.get("afm")))
        except Exception:  # noqa: BLE001
            ex = {}
        txt = (ex.get("narrative") if ex.get("available")
               else ex.get("reason")) or ""
        lines.append(
            f"[{i}] {q.get('name')} ({q.get('ticker')}): "
            f"1ημ {q.get('pct_1d')}%, 5ημ {q.get('pct_5d')}%, "
            f"z={q.get('z20')}. {str(txt)[:400]}")

    narrative = None
    confidence = "low"
    used_llm = False
    try:
        import asyncio as _asyncio

        from backend.config import get_settings
        from backend.core.ai.llm_client import NO_THINKING, get_llm_client

        client = get_llm_client()
        resp = await _asyncio.wait_for(
            client.chat.completions.create(
                model=get_settings().llm_model_flash,
                messages=[
                    {"role": "system", "content": _BRIEF_SYSTEM},
                    {"role": "user", "content": "\n".join(lines)},
                ],
                temperature=0.0, max_tokens=600,
                extra_body=NO_THINKING),
            timeout=40.0)
        parsed = _parse_explained(
            (resp.choices[0].message.content or ""), len(movers))
        if parsed:
            narrative = parsed["narrative"]
            confidence = parsed["confidence"]
            used_llm = True
    except Exception as exc:  # noqa: BLE001
        logger.warning("market brief llm skipped: %s", exc)

    if not narrative:
        narrative = ("Σήμερα ξεχώρισαν οι: "
                     + "; ".join(f"[{i}] {str(l)[:160]}"
                                 for i, l in enumerate(lines, 1))
                     + " Συσχέτιση ≠ αιτιότητα.")
        confidence = "low"
    out = {**base, "available": True, "narrative": narrative,
           "confidence": confidence, "llm": used_llm,
           "created_at": datetime.now(timezone.utc),
           "disclaimer": ("Σύνοψη τεκμηρίων — ΟΧΙ επενδυτική συμβουλή. "
                          "Πηγή εξηγήσεων: explained moves (citations).")}
    try:
        await db[BRIEFS].update_one(
            {"date": today}, {"$set": out}, upsert=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("market brief cache write skipped: %s", exc)
    return out