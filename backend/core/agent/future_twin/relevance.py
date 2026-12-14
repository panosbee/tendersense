"""AI Relevance Gate για Future Tender Twins — «ταιριάζει με τον ΚΑΤΑΛΟΓΟ;»

Το πρόβλημα: το radar έδειχνε twins «τεκμηριωμένα σχετικά» με κριτήριο μόνο
CPV roots (2ψήφια) ή —χειρότερα, χωρίς profile— τα πιο «γεμάτα» παγκοσμίως
(εκκλησιαστικά έπιπλα, πολιτιστικές εκδηλώσεις σε ICT χρήστη).

Η λύση: για κάθε twin που πρόκειται να εμφανιστεί, ένα LLM prompt που
περιέχει (α) σύνοψη του καταλόγου/υπηρεσιών του χρήστη και (β) τα μηχανικά
δεδομένα του twin (τίτλος έργου, CPV roots, προϋπολογισμός, παράθυρο
δημοσίευσης). Το LLM αποφασίζει relevant true/false/null με αιτιολογία.

Αρχές:
- Ο κατάλογος ΕΙΝΑΙ το κριτήριο· αν δεν υπάρχει κατάλογος → καμία κρίση
  (καμία αλλαγή συμπεριφοράς, τίμια αποχή).
- null = αποχή όταν το AI δεν κρίνει — ΔΕΝ μπαίνει στα κύρια.
- Cache ανά (user, twin, fingerprint) — το fingerprint αλλάζει όταν αλλάξει
  ο twin ή ο κατάλογος, οπότε δεν ξαναπληρώνουμε το ίδιο ερώτημα.
- Bounded: μόνο τα πρώτα MAX_AI twins της σελίδας· δεξαμενή BATCH ανά κλήση.
"""
from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.core.ai.json_utils import loads_lenient
from backend.core.ai.llm_client import NO_THINKING, estimate_cost_eur, get_llm_client
from backend.core.ai import verdict_store
from backend.db.mongo import get_db

BATCH = 20          # twins ανά LLM κλήση
MAX_AI = 60         # πόσα twins αξιολογούνται ανά request (φραγή κόστους)
CATALOG_ITEMS = 50  # πόσα items καταλόγου μπαίνουν στο prompt
PER_CALL_TIMEOUT_SEC = 90.0
MAX_RETRIES = 2

SYSTEM = (
    "Είσαι αναλυτής δημοσίων συμβάσεων. Κρίνεις αν ένας ΠΡΟΒΛΕΠΟΜΕΝΟΣ "
    "διαγωνισμός (Future Tender Twin) μπορεί εύλογα να αφορά τον κατάλογο "
    "υπηρεσιών/προϊόντων του χρήστη. Κριτήριο είναι ΤΟ ΑΝΤΙΚΕΙΜΕΝΟ: αν το "
    "αντικείμενο του διαγωνισμού εμπίπτει στις δηλωμένες υπηρεσίες/προϊόντα "
    "ή στην τεχνογνωσία της εταιρείας. Μην κρίνεις από το CPV μόνο. Αν ο "
    "κατάλογος δεν καλύπτει το αντικείμενο, το twin ΔΕΝ είναι σχετικό. "
    "Απαντάς ΜΟΝΟ JSON."
)

USER = """ΟΝΟΜΑ ΕΤΑΙΡΕΙΑΣ: {company}

ΚΑΤΑΛΟΓΟΣ (υπηρεσίες/προϊόντα — τι μπορεί να αναλάβει η εταιρεία):
{catalog}

ΥΠΟΨΗΦΙΟΙ FUTURE TWINS (προβλεπόμενοι διαγωνισμοί):
{twins}

Για ΚΑΘΕ twin αποφάσισε:
- "relevant": true αν το αντικείμενο του διαγωνισμού εμπίπτει στον κατάλογο,
  false αν είναι άσχετο, null αν πραγματικά δεν μπορείς να κρίνεις.
- "confidence": 0..1
- "reason": σύντομη αιτιολογία (έως 12 λέξεις, ελληνικά).

Επέστρεψε ΜΟΝΟ JSON: {{"items":[{{"key":"...","relevant":true,"confidence":0.9,"reason":"..."}}]}}
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _field(twin: dict[str, Any], name: str) -> dict[str, Any]:
    return (twin.get("fields") or {}).get(name) or {}


def _twin_line(twin: dict[str, Any]) -> str:
    """Μία γραμμή μηχανικών δεδομένων του twin για το prompt."""
    cpv = _field(twin, "cpv_families")
    budget = _field(twin, "budget")
    window = _field(twin, "publication_window")
    cpv_txt = "άγνωστο" if cpv.get("abstained", True) else ",".join(
        str(c) for c in (cpv.get("value") or []))
    b = budget.get("value") or {}
    if budget.get("abstained", True):
        budget_txt = "άγνωστος"
    else:
        budget_txt = f"€{b.get('min', 0):,.0f}"
        if b.get("max") and b["max"] != b.get("min"):
            budget_txt += f"–€{b['max']:,.0f}"
    w = window.get("value") or {}
    window_txt = (f"{str(w.get('from'))[:10]} → {str(w.get('to'))[:10]}"
                  if w else "άγνωστο")
    title = (twin.get("project_title") or "").strip()
    return (f"- key={twin.get('key')} | τίτλος: {title[:180]} | CPV roots: {cpv_txt} "
            f"| προϋπολογισμός: {budget_txt} | παράθυρο: {window_txt}")


def _fingerprint(twin: dict[str, Any], catalog_hash: str) -> str:
    """Σταθερό αποτύπωμα ΟΥΣΙΑΣ — ΜΟΝΟ το αντικείμενο (τίτλος + CPV).

    ΠΡΟΣΟΧΗ: budget/publication_window ΔΕΝ μπαίνουν εδώ — επανυπολογίζονται
    σε κάθε refresh (κινούμενα windows από νέες ανάλογες αλυσίδες) και
    ακύρωναν άσκοπα κάθε κρίση (incident Nova: 22/25 «σχετικά» verdicts
    invalidated → επανα-αξιολόγηση junk → το section εξαφανίστηκε!).
    Η σχετικότητα κρίνει ΤΟ ΑΝΤΙΚΕΙΜΕΝΟ, όχι τα νούμερα.
    """
    f = twin.get("fields") or {}
    raw = "|".join(str(x) for x in (
        twin.get("key"),
        (f.get("cpv_families") or {}).get("value"),
        (twin.get("project_title") or "")[:160],
        catalog_hash,
    ))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


async def _catalog_summary(user_id: Any) -> tuple[str, str, str]:
    """(company, catalog_text, catalog_hash) για το prompt. Χωρίς κατάλογο → κενά."""
    db = get_db()
    company = ""
    user = await db["users"].find_one({"_id": user_id}, {"company_name": 1})
    if user:
        company = (user.get("company_name") or "").strip()
    docs = await db["catalogs"].find(
        {"user_id": user_id, "active": True, "deleted_at": None},
        {"name": 1, "category": 1, "description": 1, "ai_generated_cpv": 1, "kind": 1, "_id": 0},
    ).limit(CATALOG_ITEMS).to_list(CATALOG_ITEMS)
    lines: list[str] = []
    for d in docs:
        parts = [str(d.get("name") or "").strip()]
        if d.get("category"):
            parts.append(f"[{d['category']}]")
        cpvs = [str(c) for c in (d.get("ai_generated_cpv") or []) if c]
        if cpvs:
            parts.append("CPV " + ",".join(c[:4] for c in cpvs))
        desc = (d.get("description") or "").strip()
        if desc and desc != parts[0]:
            parts.append(desc[:160])
        lines.append("- " + " — ".join(p for p in parts if p))
    catalog_text = "\n".join(lines)[:4000]
    catalog_hash = hashlib.sha1(catalog_text.encode("utf-8")).hexdigest()
    return company, catalog_text, catalog_hash


async def _ai_batch(
    company: str, catalog_text: str, twins: list[dict[str, Any]], model: str,
) -> tuple[dict[str, dict[str, Any]], float]:
    """Ένα LLM call για ένα batch twins → {key: verdict}, cost_eur."""
    client = get_llm_client()
    payload = "\n".join(_twin_line(t) for t in twins)
    prompt = USER.format(company=company or "—", catalog=catalog_text, twins=payload)
    cost_total = 0.0
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = await asyncio.wait_for(
                client.chat.completions.create(
                    model=model,
                    messages=[{"role": "system", "content": SYSTEM},
                              {"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                    max_tokens=4000,
                    extra_body=NO_THINKING,
                ),
                timeout=PER_CALL_TIMEOUT_SEC,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("twin relevance: LLM failed (attempt {}): {}", attempt, exc)
            if attempt < MAX_RETRIES:
                await asyncio.sleep(1.5 * attempt)
            continue
        usage = resp.usage
        cost_total += estimate_cost_eur(
            model,
            getattr(usage, "prompt_tokens", 0) or 0,
            getattr(usage, "completion_tokens", 0) or 0,
        )
        try:
            data = loads_lenient(resp.choices[0].message.content or "")
        except Exception as exc:  # noqa: BLE001
            logger.warning("twin relevance: JSON parse failed (attempt {}): {}", attempt, exc)
            continue
        out: dict[str, dict[str, Any]] = {}
        for it in data.get("items", []):
            key = str(it.get("key") or "").strip()
            if not key:
                continue
            rel = it.get("relevant", None)
            out[key] = {
                "relevant": bool(rel) if isinstance(rel, bool) else None,
                "confidence": float(it.get("confidence") or 0.0),
                "reason": str(it.get("reason") or "")[:160],
            }
        return out, cost_total
    return {}, cost_total


async def relevance_first_pool(
    user_id: Any,
    twins: list[dict[str, Any]],
    *,
    size: int,
) -> list[dict[str, Any]]:
    """Δεξαμενή για το AI gate — UNIVERSAL (radar & /twins):

    ΠΡΩΤΑ όσα έχουν ΗΔΗ κρίση «σχετικό» στο verdict store (το σύστημα δεν
    «ξεχνάει» — το refresh των twins δεν πρέπει να εξαφανίζει κρίσεις!),
    μετά τα υπόλοιπα ΜΕ ΤΗ ΣΕΙΡΑ που δόθηκαν (ranking του καλούντος).
    Το ``filter_twins_for_user`` επανα-επικυρώνει με fingerprint.
    """
    if not twins:
        return []
    keys = [str(t.get("key") or "") for t in twins]
    cached = await verdict_store.get_verdicts(user_id, "twin", keys)
    rel_first: list[dict[str, Any]] = []
    rest: list[dict[str, Any]] = []
    for t in twins:
        v = cached.get(str(t.get("key") or ""))
        if v and v.get("relevant") is True:
            rel_first.append(t)
        else:
            rest.append(t)
    return (rel_first + rest)[:size]


async def filter_twins_for_user(
    user_id: Any,
    twins: list[dict[str, Any]],
    *,
    max_ai: int = MAX_AI,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Χωρίζει τα twins σε ΣΧΕΤΙΚΑ (κύρια) και ΛΟΙΠΑ, με AI + cache.

    Χωρίς κατάλογο → καμία κρίση: όλα στη δεξαμενή «λοιπά» του καλούντος
    αποφασίζει (εδώ τα επιστρέφουμε ως έχουν στην πρώτη λίστα για συμβατότητα).
    """
    if not twins:
        return [], []
    company, catalog_text, catalog_hash = await _catalog_summary(user_id)
    if not catalog_text:
        logger.info("twin relevance: no catalog for user {} — gate skipped", user_id)
        return list(twins), []

    keys = [str(t.get("key") or "") for t in twins if t.get("key")]
    cached = await verdict_store.get_verdicts(user_id, "twin", keys)

    verdicts: dict[str, dict[str, Any]] = {}
    to_ask: list[dict[str, Any]] = []
    for t in twins:
        key = str(t.get("key") or "")
        fp = _fingerprint(t, catalog_hash)
        doc = cached.get(key)
        if doc and doc.get("fingerprint") == fp:
            verdicts[key] = {
                "relevant": doc.get("relevant"),
                "confidence": doc.get("score") or 0.0,
                "reason": doc.get("reason") or "",
            }
        elif len(to_ask) < max_ai:
            t["_relevance_fp"] = fp  # noqa: SLF001 — transient, δεν αποθηκεύεται
            to_ask.append(t)

    from backend.config import get_settings

    model = get_settings().llm_model_chat
    total_cost = 0.0
    for start in range(0, len(to_ask), BATCH):
        batch = to_ask[start:start + BATCH]
        out, cost = await _ai_batch(company, catalog_text, batch, model)
        total_cost += cost
        written: list[dict[str, Any]] = []
        for t in batch:
            key = str(t.get("key") or "")
            v = out.get(key)
            if v is None:
                continue
            verdicts[key] = v
            written.append({
                "item_key": key,
                "fingerprint": t.get("_relevance_fp"),
                "relevant": v["relevant"],
                "score": v["confidence"],
                "reason": v["reason"],
                "model": model,
            })
        if written:
            await verdict_store.record_verdicts(user_id, "twin", written, source="ai")
    for t in twins:
        t.pop("_relevance_fp", None)

    if total_cost:
        logger.info("twin relevance: {} twins αξιολογήθηκαν, κόστος €{:.4f}",
                    len(to_ask), total_cost)

    relevant: list[dict[str, Any]] = []
    other: list[dict[str, Any]] = []
    for t in twins:
        v = verdicts.get(str(t.get("key") or ""))
        if v and v.get("relevant") is True:
            t["relevance"] = v  # για UI/έλεγχο
            relevant.append(t)
        else:
            if v:
                t["relevance"] = v
            other.append(t)
    return relevant, other
