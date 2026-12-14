"""INTEL WATCH — keyword sets ανά πελάτη/διαγωνισμό πάνω στα dark signals.

Το dark intel τρέχει ήδη (dark_signals_raw) με generic keywords. Εδώ:
1. Κάθε org/πελάτης/διαγωνισμός ορίζει keyword set.
2. Το watch cycle σκανάρει τα signals και κρατά όσα ταιριάζουν.
3. Νέα hits → Telegram alert (credibility ≥ threshold) + in-app.

Μόνο δημόσια/νόμιμα κανάλια (ό,τι μαζεύει ήδη ο DarkWebCollector).
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

SETS = "intel_keyword_sets"
HITS = "intel_watch_hits"
SIGNALS = "dark_signals_raw"
MAX_KEYWORDS = 40
MAX_ENTITIES = 12
MAX_EXCLUSIONS = 10
SIGNAL_LOOKBACK_DAYS = 14

# ΜΟΝΟ πηγές που όντως υπάρχουν στο pipeline (source_type του dark_signals_raw).
# Ο LLM επιλέγει από εδώ — ΠΟΤΕ δεν επινοεί κανάλια.
SOURCE_CATALOG = [
    {"key": "telegram", "label": "Telegram — δημόσια κανάλια"},
    {"key": "rss", "label": "RSS feeds"},
    {"key": "gr_media", "label": "Ελληνικά ΜΜΕ"},
    {"key": "paste", "label": "Pastebin / pastes"},
    {"key": "vouliwatch", "label": "Vouliwatch"},
]
_SOURCE_KEYS = {s["key"] for s in SOURCE_CATALOG}


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", s).strip()


def _clean_keywords(keywords: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for k in keywords or []:
        k = str(k).strip()
        if len(k) < 3:
            continue
        f = _fold(k)
        if not f or f in seen:
            continue
        seen.add(f)
        out.append(k[:80])
        if len(out) >= MAX_KEYWORDS:
            break
    return out


def _clean_entities(entities: list[Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for e in entities or []:
        if isinstance(e, str):
            name, afm, role = e.strip(), "", ""
        elif isinstance(e, dict):
            name = str(e.get("name") or "").strip()
            afm = re.sub(r"\D", "", str(e.get("afm") or ""))[:9]
            role = str(e.get("role") or "").strip()[:24]
        else:
            continue
        if len(name) < 3:
            continue
        key = (_fold(name), afm)
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name[:80], "afm": afm or None,
                    "role": role or None})
        if len(out) >= MAX_ENTITIES:
            break
    return out


def _clean_sources(sources: list[Any] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for s in sources or []:
        k = str(s or "").strip().lower()
        if k in _SOURCE_KEYS and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _clean_exclusions(exclusions: list[Any] | None) -> list[str]:
    return _clean_keywords([str(e) for e in (exclusions or [])])[:MAX_EXCLUSIONS]


def _entity_hits(linked: Any, entities: list[dict[str, Any]]) -> list[str]:
    """Deterministic ταίριασμα linked_entities (όνομα ή ΑΦΜ) με το profile."""
    if not linked or not entities:
        return []
    out: list[str] = []
    for ent in entities:
        name = _fold(str(ent.get("name") or ""))
        afm = str(ent.get("afm") or "")
        if not name and not afm:
            continue
        for le in linked:
            if not isinstance(le, dict):
                continue
            if afm and str(le.get("afm") or "") == afm:
                out.append(str(ent.get("name")))
                break
            le_name = str(le.get("name") or "")
            if len(name) >= 4 and le_name and _matches(_fold(le_name), name):
                out.append(str(ent.get("name")))
                break
    return out


def _strip_json_obj(content: str) -> str:
    s = (content or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    i, j = s.find("{"), s.rfind("}")
    return s[i:j + 1] if i >= 0 and j > i else s


def _clamp_draft(data: dict[str, Any]) -> dict[str, Any]:
    """Καθαρίζει/οριοθετεί το JSON του LLM — ποτέ δεν το εμπιστευόμαστε τυφλά."""
    keywords = _clean_keywords([str(k) for k in (data.get("keywords") or [])])
    entities = _clean_entities(data.get("entities") or [])
    exclusions = _clean_exclusions(data.get("exclusions") or [])
    raw_sources = (data.get("sources") or data.get("source_types") or [])
    sources = _clean_sources(raw_sources)
    try:
        cred = float(data.get("min_credibility") or 0.25)
    except (TypeError, ValueError):
        cred = 0.25
    return {
        "name": (str(data.get("name") or "").strip()[:120]
                 or "Intel profile"),
        "intent": str(data.get("intent") or "").strip()[:1200],
        "keywords": keywords[:25],
        "entities": entities,
        "exclusions": exclusions,
        "sources": sources,
        "min_credibility": max(0.05, min(0.8, round(cred, 2))),
    }


async def draft_profile(
    db: Any, org_id: ObjectId, *, text: str,
) -> dict[str, Any]:
    """LLM: ελεύθερη περιγραφή → ΔΟΜΗΜΕΝΟ watch profile (δεν αποθηκεύει).

    Ο LLM μόνο μεταφράζει την ανάγκη σε entities/keywords/sources. Δεν
    αναζητά, δεν επινοεί γεγονότα, δεν δημιουργεί sets.
    """
    org = await db["organizations"].find_one({"_id": org_id}, {"name": 1})
    org_name = str((org or {}).get("name") or "")
    portfolio: list[str] = []
    try:
        async for it in db["invest_portfolio_items"].find(
                {"org_id": org_id}, {"name": 1, "vat": 1}).limit(15):
            nm = str(it.get("name") or "").strip()
            vat = str(it.get("vat") or "").strip()
            if nm:
                portfolio.append(f"{nm} ({vat})" if vat else nm)
    except Exception:  # noqa: BLE001
        pass

    catalog = ", ".join(f'{s["key"]}={s["label"]}'
                        for s in SOURCE_CATALOG)
    context = (
        f"Οργανισμός: {org_name or '—'}\n"
        f"Χαρτοφυλάκιο/εταιρείες: {', '.join(portfolio) or '—'}\n"
        f"Διαθέσιμες πηγές (source_type): {catalog}\n"
    )
    system = (
        "Είσαι intel analyst δημόσιων συμβάσεων και αγορών. Μετατρέπεις "
        "την περιγραφή ενδιαφέροντος χρήστη σε ΔΟΜΗΜΕΝΟ watch profile. "
        "ΚΑΝΟΝΕΣ: (1) Δεν επινοείς εταιρείες, ΑΦΜ, έργα ή πηγές. Αν δεν "
        "ξέρεις ΑΦΜ, βάλε null. (2) Τα keywords πρέπει να είναι "
        "συγκεκριμένα (ονόματα, έργα, τομείς, CPV themes) και να "
        "καλύπτουν ελληνικά ΚΑΙ λατινικά/αγγλικά aliases. (3) Απόφυγε "
        "γενικές λέξεις (έργο, διαγωνισμός, κατασκευή, Ελλάδα) εκτός αν "
        "είναι μέρος ειδικού όρου. (4) Βάλε exclusions για γνωστά false "
        "positives (π.χ. ομώνυμες εταιρείες/τοποθεσίες). (5) Πηγές ΜΟΝΟ "
        "από τη λίστα source_type που δίνεται. (6) Το intent να εξηγεί "
        "τι είναι σχετικό και τι όχι. Απαντάς ΜΟΝΟ JSON."
    )
    user = (
        f"{context}\n"
        f"Περιγραφή ενδιαφέροντος:\n{text[:3500]}\n\n"
        "JSON schema:\n"
        '{"name": "σύντομο όνομα profile", '
        '"intent": "τι παρακολουθούμε και γιατί (1-4 προτάσεις)", '
        '"keywords": ["8-25 συγκεκριμένοι όροι, ελληνικά+λατινικά"], '
        '"entities": [{"name": "εταιρεία/έργο/φορέας", '
        '"afm": "9ψήφιο ή null", "role": "competitor|customer|partner|target|project"}], '
        '"exclusions": ["όροι που προκαλούν false positives"], '
        '"sources": ["telegram", "rss", ... μόνο από τη λίστα], '
        '"min_credibility": 0.2}'
    )
    try:
        resp = await _llm_json(system=system, user=user,
                               max_tokens=1800, temperature=0.1)
        raw = str(resp.choices[0].message.content or "").strip()
        if not raw:
            raise ValueError("empty LLM content")
        data = json.loads(_strip_json_obj(raw))
        draft = _clamp_draft(data)
        draft["fallback"] = False
        if not draft["keywords"] and not draft["entities"]:
            draft["warning"] = ("Το AI δεν επέστρεψε keywords — "
                                "πρόσθεσέ τα χειροκίνητα.")
    except Exception as exc:  # noqa: BLE001
        logger.warning("intel profile draft failed: {}", exc)
        draft = {
            "name": text.strip().splitlines()[0][:80] or "Intel profile",
            "intent": text.strip()[:1200],
            "keywords": [], "entities": [], "exclusions": [],
            "sources": [], "min_credibility": 0.25,
            "fallback": True,
            "error": "Το AI δεν απάντησε — συμπλήρωσε τα keywords χειροκίνητα.",
        }
    draft["available_sources"] = SOURCE_CATALOG
    return draft


async def create_set(
    db: Any,
    org_id: ObjectId,
    *,
    name: str,
    keywords: list[str],
    tender_id: str | None = None,
    client_id: str | None = None,
    intent: str | None = None,
    min_credibility: float = 0.15,
    entities: list[Any] | None = None,
    exclusions: list[Any] | None = None,
    sources: list[Any] | None = None,
    created_by: ObjectId | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    doc = {
        "_id": ObjectId(),
        "org_id": org_id,
        "name": (name or "").strip()[:120] or "Keyword set",
        "keywords": _clean_keywords(keywords),
        "entities": _clean_entities(entities),
        "exclusions": _clean_exclusions(exclusions),
        "sources": _clean_sources(sources),
        "tender_id": tender_id,
        "client_id": client_id,
        "intent": (intent or "").strip()[:1200] or None,
        "min_credibility": max(0.0, min(1.0, float(min_credibility))),
        "created_by": created_by,
        "active": True,
        "created_at": now,
        "updated_at": now,
    }
    await db[SETS].insert_one(doc)
    logger.info("intel watch: set '{}' ({} keywords) org={}",
                doc["name"], len(doc["keywords"]), org_id)
    return doc


_URL_RE = re.compile(r'href=["\'](https?://[^"\']+)', re.IGNORECASE)
_BARE_URL_RE = re.compile(r'https?://[^\s<>"\']+', re.IGNORECASE)


def _url_from_text(text: Any) -> str | None:
    raw = str(text or "")
    match = _URL_RE.search(raw)
    if match:
        return match.group(1)
    match = _BARE_URL_RE.search(raw)
    return match.group(0) if match else None


def _serialize(doc: dict[str, Any]) -> dict[str, Any]:
    out = dict(doc)
    if out.get("_id") is not None:
        out["id"] = str(out.pop("_id"))
    if not out.get("url"):
        out["url"] = _url_from_text(out.get("text"))
    # Γενικό: ΚΑΘΕ ObjectId/datetime → JSON-safe (set_id, signal_id, seen_at...).
    for k, v in list(out.items()):
        if isinstance(v, ObjectId):
            out[k] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
    return out


async def list_sets(db: Any, org_id: ObjectId,
                    *, include_inactive: bool = False) -> list[dict[str, Any]]:
    q: dict[str, Any] = {"org_id": org_id}
    if not include_inactive:
        q["active"] = True
    cursor = db[SETS].find(q).sort("created_at", -1).limit(100)
    return [_serialize(d) async for d in cursor]


async def delete_set(db: Any, org_id: ObjectId, set_id: str) -> bool:
    if not ObjectId.is_valid(set_id):
        return False
    oid = ObjectId(set_id)
    owned = await db[SETS].find_one({"_id": oid, "org_id": org_id}, {"_id": 1})
    if owned is None:
        return False
    await db[HITS].delete_many({"set_id": oid, "org_id": org_id})
    res = await db[SETS].delete_one({"_id": oid, "org_id": org_id})
    return res.deleted_count > 0


def _matches(text_folded: str, keyword: str) -> bool:
    """Word-boundary για λατινικά/σύντομα, substring για ελληνικά (κλίσεις)."""
    f = _fold(keyword)
    if not f:
        return False
    if re.fullmatch(r"[a-z0-9 .&-]{2,}", f) and len(f) <= 14:
        return re.search(
            rf"(?<![a-z0-9]){re.escape(f)}(?![a-z0-9])", text_folded) is not None
    return f in text_folded


async def _llm_json(
    *, system: str, user: str, max_tokens: int = 1200,
    temperature: float = 0.0,
) -> Any:
    """JSON completion με non-thinking μοντέλο + fallback στον reasoner.

    Το `deepseek-flash` είναι thinking model: με μικρό max_tokens καίει όλα
    τα tokens στο reasoning και επιστρέφει κενό content. Γι' αυτό τα
    structured tasks πάνε σε `llm_model_intel` (deepseek-chat) και, αν
    αποτύχει, σε reasoner με αυξημένο budget.
    """
    from backend.config import get_settings
    from backend.core.ai.llm_client import get_llm_client

    settings = get_settings()
    client = get_llm_client()
    primary = getattr(settings, "llm_model_intel", "") or "deepseek-chat"
    kwargs: dict[str, Any] = {
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    try:
        return await client.chat.completions.create(model=primary, **kwargs)
    except Exception as exc:  # noqa: BLE001
        if primary == settings.llm_model_reasoner:
            raise
        logger.warning("intel structured model {} failed ({}), fallback reasoner",
                       primary, exc)
        kwargs["max_tokens"] = max(max_tokens, 3000)
        return await client.chat.completions.create(
            model=settings.llm_model_reasoner, **kwargs)


async def _llm_verify(
    text: str, intent: str, channel: str, credibility: float,
    exclusions: list[str] | None = None,
) -> dict[str, Any]:
    """LLM precision filter: σχετικό με το intent ή θόρυβος;"""
    try:
        system = (
            "Είσαι intel analyst για δημόσιες συμβάσεις. Αξιολογείς αν ένα "
            "OSINT signal είναι ΠΡΑΓΜΑΤΙΚΑ σχετικό με τον σκοπό παρακολούθησης "
            "του χρήστη ή απλός θόρυβος/τυχαία λέξη-κλειδί. Απαντάς ΜΟΝΟ JSON."
        )
        ex_line = ""
        if exclusions:
            ex_line = ("Γνωστά false positives προς αγνόηση: "
                       + ", ".join(exclusions[:10]) + "\n\n")
        user = (
            f"Σκοπός παρακολούθησης: {intent}\n\n"
            f"{ex_line}"
            f"Signal (πηγή: {channel}, credibility {credibility:.2f}):\n"
            f"{text[:2000]}\n\n"
            'Είναι σχετικό; JSON: {"relevant": true|false, '
            '"confidence": 0.0-1.0, "reason": "σύντομα"}'
        )
        resp = await _llm_json(system=system, user=user,
                               max_tokens=400, temperature=0.0)
        raw = str(resp.choices[0].message.content or "").strip()
        if not raw:
            raise ValueError("empty LLM content")
        data = json.loads(_strip_json_obj(raw))
        return {
            "llm_relevant": bool(data.get("relevant")),
            "llm_confidence": float(data.get("confidence") or 0),
            "llm_reason": str(data.get("reason") or "")[:300],
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("intel watch LLM verify failed: {}", exc)
        return {"llm_relevant": None, "llm_confidence": None,
                "llm_reason": ""}


async def scan_set(db: Any, set_doc: dict[str, Any]) -> dict[str, Any]:
    """Σκανάρει τα πρόσφατα dark signals και κρατά όσα ταιριάζουν."""
    since = datetime.now(timezone.utc) - timedelta(days=SIGNAL_LOOKBACK_DAYS)
    keywords = set_doc.get("keywords") or []
    terms = [(k, _fold(k)) for k in keywords if _fold(k)]
    entities = set_doc.get("entities") or []
    exclusions = [_fold(x) for x in (set_doc.get("exclusions") or [])
                  if _fold(x)]
    sources = {str(s) for s in (set_doc.get("sources") or []) if s}
    if not terms and not entities:
        return {"new_hits": 0}
    new_hits = 0
    now = datetime.now(timezone.utc)
    cursor = db[SIGNALS].find(
        {"collected_at": {"$gte": since.isoformat()}},
        {"_id": 1, "text": 1, "raw_credibility": 1, "channel_name": 1,
         "source_url": 1, "source_type": 1, "collected_at": 1,
         "linked_entities": 1},
    ).limit(3000)
    async for sig in cursor:
        if sources and str(sig.get("source_type") or "") not in sources:
            continue
        text = _fold(str(sig.get("text") or ""))
        if not text:
            continue
        matched = [k for k, _t in terms if _matches(text, k)]
        entity_matches = _entity_hits(sig.get("linked_entities") or [], entities)
        if entity_matches:
            matched += [f"entity:{n}" for n in entity_matches[:5]]
        matched = list(dict.fromkeys(matched))
        if not matched:
            continue
        # Exclusions: κόβουν false positives ΜΟΝΟ όταν δεν υπάρχει entity match.
        if exclusions and not entity_matches and any(
                x in text for x in exclusions):
            continue
        res = await db[HITS].update_one(
            {"set_id": set_doc["_id"], "signal_id": sig["_id"]},
            {"$setOnInsert": {
                "set_id": set_doc["_id"],
                "org_id": set_doc["org_id"],
                "signal_id": sig["_id"],
                "matched": matched[:10],
                "credibility": float(sig.get("raw_credibility") or 0),
                "channel": sig.get("channel_name"),
                "source_type": sig.get("source_type"),
                "text": str(sig.get("text") or "")[:1500],
                "url": (sig.get("source_url")
                        or _url_from_text(sig.get("text"))),
                "collected_at": sig.get("collected_at"),
                "tender_id": set_doc.get("tender_id"),
                "entities": (sig.get("linked_entities") or [])[:10],
                "created_at": now,
                "seen": False,
            }},
            upsert=True,
        )
        if res.upserted_id is not None:
            new_hits += 1
            intent = set_doc.get("intent") or ""
            if intent and new_hits <= 10:
                verdict = await _llm_verify(
                    str(sig.get("text") or "")[:2500], intent,
                    str(sig.get("channel_name") or ""),
                    float(sig.get("raw_credibility") or 0),
                    exclusions=exclusions)
                await db[HITS].update_one(
                    {"_id": res.upserted_id}, {"$set": verdict})
    return {"new_hits": new_hits}


async def run_watch_cycle(db: Any, *, max_alert: int = 10,
                          org_id: ObjectId | None = None) -> dict[str, Any]:
    """Τρέχει τα ενεργά sets (όλα ή ενός org) και στέλνει alerts."""
    stats = {"sets": 0, "new_hits": 0, "alerts": 0}
    q: dict[str, Any] = {"active": True}
    if org_id is not None:
        q["org_id"] = org_id
    sets = [d async for d in db[SETS].find(q).limit(200)]
    stats["sets"] = len(sets)
    for s in sets:
        try:
            res = await scan_set(db, s)
            stats["new_hits"] += int(res.get("new_hits") or 0)
        except Exception as exc:  # noqa: BLE001
            logger.warning("intel watch: set {} failed: {}", s.get("name"), exc)
            continue
        if stats["alerts"] >= max_alert:
            continue
        # Telegram για σοβαρά νέα hits (credibility ≥ threshold)
        try:
            threshold = float(s.get("min_credibility") or 0.15)
            hits = await db[HITS].find(
                {"set_id": s["_id"], "seen": False,
                 "credibility": {"$gte": threshold}}).sort(
                "created_at", -1).limit(3).to_list(3)
            if not hits:
                continue
            from backend.core.investsense.darkweb_alerts import _send_telegram

            lines = [f"🕵️ INTEL WATCH — {s.get('name')}"]
            for h in hits:
                lines.append(
                    f"• [{h.get('channel')}] {str(h.get('matched'))[:80]} "
                    f"(cred {float(h.get('credibility') or 0):.2f})")
                if h.get("url"):
                    lines.append(f"  {h['url']}")
            if await _send_telegram("\n".join(lines)[:3900]):
                stats["alerts"] += 1
                await db[HITS].update_many(
                    {"_id": {"$in": [h["_id"] for h in hits]}},
                    {"$set": {"seen": True, "seen_at": datetime.now(timezone.utc)}})
        except Exception as exc:  # noqa: BLE001
            logger.warning("intel watch: alert failed for {}: {}",
                           s.get("name"), exc)
    return stats


async def flags_for_tender(
    db: Any, org_id: ObjectId, tender_id: str | ObjectId,
    *, limit: int = 8, days: int = 30,
) -> dict[str, Any]:
    """Read-only Intel overlay για έναν διαγωνισμό.

    ΔΕΝ αλλάζει p_win/EV. Επιστρέφει hits από τα ενεργά Intel profiles του
    org που ταιριάζουν με τίτλο/φορέα/CPV του tender.
    """
    if not ObjectId.is_valid(str(tender_id)):
        raise ValueError("invalid tender id")
    tid = ObjectId(str(tender_id))
    tender = await db["tenders"].find_one(
        {"_id": tid}, {"title": 1, "authority_name": 1, "cpv_codes": 1})
    if not tender:
        raise LookupError("tender not found")

    text = _fold(" ".join([
        str(tender.get("title") or ""),
        str(tender.get("authority_name") or ""),
        " ".join(str(c) for c in (tender.get("cpv_codes") or [])),
    ]))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    items: list[dict[str, Any]] = []
    matched_profiles = 0
    seen: set[str] = set()

    sets = [s async for s in db[SETS].find(
        {"org_id": org_id, "active": True}).limit(50)]
    for s in sets:
        kws = [k for k in (s.get("keywords") or [])
               if _fold(k) and _matches(text, k)]
        ents = [str(e.get("name")) for e in (s.get("entities") or [])
                if isinstance(e, dict) and e.get("name")
                and _matches(text, str(e.get("name")))]
        if not kws and not ents:
            continue
        matched_profiles += 1
        cursor = db[HITS].find(
            {"org_id": org_id, "set_id": s["_id"],
             "created_at": {"$gte": since},
             "llm_relevant": {"$ne": False}},
            {"_id": 1, "text": 1, "channel": 1, "url": 1,
             "credibility": 1, "collected_at": 1, "matched": 1,
             "llm_reason": 1, "entities": 1},
        ).sort("created_at", -1).limit(limit)
        async for h in cursor:
            hid = str(h["_id"])
            if hid in seen:
                continue
            seen.add(hid)
            item = _serialize(h)
            item["set_name"] = s.get("name")
            item["tender_match"] = (
                kws[:4] + [f"entity:{e}" for e in ents[:2]])
            items.append(item)

    items.sort(
        key=lambda x: (float(x.get("credibility") or 0),
                       str(x.get("collected_at") or "")),
        reverse=True)
    items = items[:limit]
    return {
        "tender_id": str(tid),
        "n": len(items),
        "matched_profiles": matched_profiles,
        "items": items,
        "note": (
            "Read-only overlay: δεν αλλάζει p_win/EV. Πηγές: Intel Watch "
            "hits με LLM relevance != false."
            if items else
            "Κανένα σχετικό Intel flag για αυτόν τον διαγωνισμό."
        ),
    }


async def list_hits(db: Any, org_id: ObjectId, *, set_id: str | None = None,
                    limit: int = 30) -> list[dict[str, Any]]:
    q: dict[str, Any] = {"org_id": org_id}
    if set_id and ObjectId.is_valid(set_id):
        q["set_id"] = ObjectId(set_id)
    cursor = db[HITS].find(q).sort("created_at", -1).limit(max(1, min(100, limit)))
    return [_serialize(d) async for d in cursor]
