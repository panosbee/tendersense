"""Unified Relevance Gate — ντετερμινιστικό φίλτρο → AI επιβεβαίωση.

Αρχιτεκτονική (ίδια παντού, για κάθε πηγή crawler/API):

  1. ΔΕΔΟΜΕΝΑ: τα items ζουν στη Mongo (και, όπου υπάρχει, στο RAG).
  2. ΝΤΕΤΕΡΜΙΝΙΣΤΙΚΟ: CPV roots του item vs τα επιτρεπτά roots του χρήστη
     (DomainScope). Αποδεδειγμένα άσχετο → εκτός, χωρίς κόστος.
  3. AI ΕΠΙΒΕΒΑΙΩΣΗ: prompt που περιέχει
       (α) τον ΚΑΤΑΛΟΓΟ του χρήστη (υπηρεσίες/προϊόντα),
       (β) τα CPV ΤΟΥ ΧΡΗΣΤΗ με τις επίσημες περιγραφές τους από τη βάση,
       (γ) τα CPV του item με τις επίσημες περιγραφές τους,
     και επιστρέφει relevant true/false/null + score 0..1 + αιτιολογία.
     null = αποχή (δεν κρίνεται) — ΔΕΝ μπαίνει στα κύρια.
  4. CACHE ανά (user, namespace, item, fingerprint) — το fingerprint αλλάζει
     όταν αλλάξει το item ή ο κατάλογος, οπότε δεν πληρώνουμε ξανά το ίδιο
     ερώτημα. Επόμενες φορτώσεις είναι δωρεάν.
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

BATCH = 12
MAX_AI = 24
CATALOG_ITEMS = 40
PER_CALL_TIMEOUT_SEC = 90.0
MAX_RETRIES = 2

SYSTEM = (
    "Είσαι αναλυτής δημοσίων προμηθειών. Κρίνεις αν ένα στοιχείο (είδηση "
    "προκήρυξης, χρηματοδότηση, διαβούλευση, έργο) αφορά τον κατάλογο "
    "υπηρεσιών/προϊόντων του χρήστη. Κρίνεις από ΤΟ ΑΝΤΙΚΕΙΜΕΝΟ: αν αυτό "
    "εμπίπτει στις δηλωμένες υπηρεσίες/προϊόντα ή στην τεχνογνωσία της "
    "εταιρείας. Οι περιγραφές CPV βοηθούν αλλά δεν αποφασίζουν μόνες τους. "
    "Απαντάς ΜΟΝΟ JSON."
)

USER = """ΕΤΑΙΡΕΙΑ: {company}

ΚΑΤΑΛΟΓΟΣ ΧΡΗΣΤΗ (τι μπορεί να αναλάβει):
{catalog}

CPV ΧΡΗΣΤΗ (επίσημες περιγραφές):
{user_cpvs}

ΥΠΟΨΗΦΙΑ ΣΤΟΙΧΕΙΑ:
{items}

Για ΚΑΘΕ στοιχείο (κρίνε με το key):
- "relevant": true αν αφορά τον κατάλογο, false αν είναι άσχετο, null αν δεν κρίνεται.
- "score": 0..1 — ΠΟΣΟ σχετικό (1 = ακριβώς το αντικείμενο, 0.3 = οριακά).
- "reason": σύντομη αιτιολογία (έως 12 λέξεις, ελληνικά).

Επέστρεψε ΜΟΝΟ JSON: {{"items":[{{"key":"...","relevant":true,"score":0.9,"reason":"..."}}]}}
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _strip(s: Any, n: int) -> str:
    return " ".join(str(s or "").split())[:n]


def item_key(item: dict[str, Any]) -> str:
    """Σταθερό κλειδί item — ό,τι ταυτοποιεί το στοιχείο στη Mongo."""
    for k in ("key", "id", "guid", "ada", "ΑΔΑ", "publication_number", "url"):
        v = item.get(k)
        if v:
            return f"{k}:{str(v)[:64]}"
    raw = "|".join(str(item.get(k) or "") for k in (
        "title", "subject", "description", "url", "authority",
        "cpv6", "cpv_codes", "publication_number",
    ))
    return "sha1:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()


async def expand_cpvs(codes: list[str], *, limit: int = 5) -> list[str]:
    """CPV κωδικοί → «code — επίσημη περιγραφή» από τη βάση (τίμια αποχή αν λείπουν)."""
    clean = []
    for c in codes:
        c = str(c or "").strip()
        if c and c not in clean:
            clean.append(c)
    if not clean:
        return []
    db = get_db()
    rows = await db["cpv_codes"].find(
        {"code": {"$in": clean[:limit]}},
        {"code": 1, "description_el": 1, "_id": 0},
    ).to_list(limit)
    by_code = {str(r.get("code")): (r.get("description_el") or "") for r in rows}
    out: list[str] = []
    for c in clean[:limit]:
        desc = _strip(by_code.get(c), 70)
        out.append(f"{c} — {desc}" if desc else c)
    return out


async def _user_context(user_id: Any) -> tuple[str, str, str, str]:
    """(company, catalog_text, user_cpvs_text, context_hash)."""
    db = get_db()
    user = await db["users"].find_one({"_id": user_id}, {"company_name": 1})
    company = _strip((user or {}).get("company_name"), 120)

    docs = await db["catalogs"].find(
        {"user_id": user_id, "active": True, "deleted_at": None},
        {"name": 1, "category": 1, "ai_generated_cpv": 1, "_id": 0},
    ).limit(CATALOG_ITEMS).to_list(CATALOG_ITEMS)
    lines: list[str] = []
    cpv_codes: list[str] = []
    for d in docs:
        parts = [_strip(d.get("name"), 90)]
        if d.get("category"):
            parts.append(f"[{_strip(d['category'], 40)}]")
        lines.append("- " + " — ".join(p for p in parts if p))
        for c in (d.get("ai_generated_cpv") or []):
            c = str(c or "").strip()
            if c and c not in cpv_codes:
                cpv_codes.append(c)
    user_cpvs_text = "\n".join(f"- {x}" for x in await expand_cpvs(cpv_codes, limit=12)) or "- (δεν έχουν δηλωθεί CPV)"
    catalog_text = "\n".join(lines)[:3500]
    ctx_hash = hashlib.sha1((catalog_text + user_cpvs_text).encode("utf-8")).hexdigest()
    return company, catalog_text, user_cpvs_text, ctx_hash


def _item_line(item: dict[str, Any], text_keys: tuple[str, ...],
               cpv_descs: list[str]) -> str:
    text = _strip(" ".join(str(item.get(k) or "") for k in text_keys), 170)
    cpv_txt = "; ".join(cpv_descs) if cpv_descs else "—"
    return f"- key={item_key(item)} | {text} | CPV: {cpv_txt}"


def _fingerprint(item: dict[str, Any], text_keys: tuple[str, ...], cpv_key: str,
                 ctx_hash: str) -> str:
    raw = "|".join(str(x) for x in (
        item_key(item),
        [item.get(k) for k in text_keys],
        item.get(cpv_key),
        ctx_hash,
    ))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


async def _ai_batch(company: str, catalog_text: str, user_cpvs_text: str,
                    lines: list[str], model: str) -> tuple[dict[str, dict[str, Any]], float]:
    client = get_llm_client()
    prompt = USER.format(company=company or "—", catalog=catalog_text or "—",
                         user_cpvs=user_cpvs_text, items="\n".join(lines))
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
            logger.warning("relevance gate: LLM failed (attempt {}): {}", attempt, exc)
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
            logger.warning("relevance gate: JSON parse failed (attempt {}): {}", attempt, exc)
            continue
        out: dict[str, dict[str, Any]] = {}
        for it in data.get("items", []):
            key = str(it.get("key") or "").strip()
            if not key:
                continue
            rel = it.get("relevant", None)
            try:
                score = max(0.0, min(1.0, float(it.get("score") or 0.0)))
            except (TypeError, ValueError):
                score = 0.0
            out[key] = {
                "relevant": bool(rel) if isinstance(rel, bool) else None,
                "score": score,
                "reason": _strip(it.get("reason"), 140),
            }
        return out, cost_total
    return {}, cost_total


def _det_cpv_verdict(item: dict[str, Any], cpv_key: str, roots: set[str]) -> bool | None:
    """Ντετερμινιστικό: True=σχετικό CPV, False=αποδεδειγμένα εκτός, None=άγνωστο."""
    codes = [str(c) for c in (item.get(cpv_key) or []) if c]
    if not codes or not roots:
        return None
    item_roots = {c[:2] for c in codes}
    return bool(item_roots & roots)


async def gate_items_for_user(
    user_id: Any,
    items: list[dict[str, Any]],
    *,
    namespace: str,
    text_keys: tuple[str, ...],
    cpv_key: str = "cpv_codes",
    max_ai: int = MAX_AI,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Ντετερμινιστικό → AI επιβεβαίωση. Επιστρέφει (σχετικά, λοιπά).

    Χωρίς κατάλογο χρήστη → καμία κρίση (επιστρέφονται όλα ως έχουν, δεν
    αλλάζει η συμπεριφορά για χρήστες χωρίς δεδομένα).
    """
    if not items:
        return [], []

    company, catalog_text, user_cpvs_text, ctx_hash = await _user_context(user_id)
    if not catalog_text:
        return list(items), []

    from backend.core.ai.domain_scope import effective_scope

    scope = await effective_scope(user_id)
    roots = set(scope.roots)

    keys = [item_key(i) for i in items]
    cached = await verdict_store.get_verdicts(user_id, namespace, keys)

    verdicts: dict[str, dict[str, Any]] = {}
    to_ask: list[dict[str, Any]] = []
    det_rejected: list[dict[str, Any]] = []
    for item in items:
        key = item_key(item)
        det = _det_cpv_verdict(item, cpv_key, roots)
        if det is False:
            item["relevance"] = {"relevant": False, "score": 0.0,
                                 "reason": "CPV εκτός πεδίου χρήστη", "source": "cpv"}
            verdicts[key] = item["relevance"]
            det_rejected.append({
                "item_key": key,
                "fingerprint": _fingerprint(item, text_keys, cpv_key, ctx_hash),
                "relevant": False, "score": 0.0,
                "reason": "CPV εκτός πεδίου χρήστη",
            })
            continue
        fp = _fingerprint(item, text_keys, cpv_key, ctx_hash)
        doc = cached.get(key)
        if doc and doc.get("fingerprint") == fp:
            v = {"relevant": doc.get("relevant"), "score": doc.get("score") or 0.0,
                 "reason": doc.get("reason") or "", "source": "cache",
                 "fingerprint": fp}
            verdicts[key] = v
        elif len(to_ask) < max_ai:
            to_ask.append(item)  # για AI

    from backend.config import get_settings

    model = get_settings().llm_model_chat

    if to_ask:
        descs_by_key: dict[str, list[str]] = {}
        for item in to_ask:
            key = item_key(item)
            descs_by_key[key] = await expand_cpvs(list(item.get(cpv_key) or []))

        cost_total = 0.0
        for start in range(0, len(to_ask), BATCH):
            batch = to_ask[start:start + BATCH]
            batch_lines = [
                _item_line(i, text_keys, descs_by_key.get(item_key(i), []))
                for i in batch
            ]
            out, cost = await _ai_batch(company, catalog_text, user_cpvs_text,
                                        batch_lines, model)
            cost_total += cost
            for item in batch:
                key = item_key(item)
                v = out.get(key)
                if v is None:
                    continue
                fp = _fingerprint(item, text_keys, cpv_key, ctx_hash)
                v["source"] = "ai"
                v["fingerprint"] = fp
                verdicts[key] = v
        if cost_total:
            logger.info("relevance gate[{}]: {} items, κόστος €{:.4f}",
                        namespace, len(to_ask), cost_total)

    # Durable store: οι κρίσεις (det + AI) μένουν για Scout/sections/επόμενα
    # requests — χωρίς ξανά LLM. Το fingerprint ακυρώνει όταν αλλάξει κάτι.
    ai_written = [
        {"item_key": k, "fingerprint": v.get("fingerprint"),
         "relevant": v.get("relevant"), "score": v.get("score"),
         "reason": v.get("reason"), "model": model}
        for k, v in verdicts.items() if v.get("source") == "ai"
    ]
    if det_rejected:
        await verdict_store.record_verdicts(
            user_id, namespace, det_rejected, source="cpv")
    if ai_written:
        await verdict_store.record_verdicts(
            user_id, namespace, ai_written, source="ai")

    relevant: list[dict[str, Any]] = []
    other: list[dict[str, Any]] = []
    for item in items:
        v = verdicts.get(item_key(item))
        if v:
            item["relevance"] = v
        if v and v.get("relevant") is True:
            relevant.append(item)
        else:
            other.append(item)

    relevant.sort(key=lambda i: -float((i.get("relevance") or {}).get("score") or 0.0))
    return relevant, other
