"""LLM-backed resolver για ονόματα δημόσιων φορέων.

Το Project Graph αποθηκεύει authorities σε normalized μορφή
(«δημοςαθηναιων», «υπουργειουποδομωνκαιμεταφορων») που ΔΕΝ ταιριάζει με τα
raw ονόματα ΚΗΜΔΗΣ («ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ», «ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ»).

Pipeline:
1) Deterministic recall (trigram + token substring + acronym) — φθηνό.
2) LLM verification — αποφασίζει την ταυτότητα του φορέα.
3) Cache (authority_aliases) — μία κλήση ανά query, TTL 30 ημέρες.

Fail-open: αν το LLM δεν είναι διαθέσιμο, επιστρέφει [] και ο caller πέφτει
στο deterministic fallback.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata

from loguru import logger

from backend.db.mongo import get_db

CACHE_COLLECTION = "authority_aliases"
_CACHE_TTL_SEC = 30 * 24 * 3600
_UNIVERSE_TTL_SEC = 600.0
_MIN_SIM = 0.18
_TOP_K = 30
_AUTO_ACCEPT_SIM = 0.985

_universe: tuple[float, set[str]] = (0.0, set())
_locks: dict[str, asyncio.Lock] = {}

_SYSTEM = (
    "Είσαι resolver δημόσιων φορέων στην Ελλάδα. Δέχεσαι ένα ζητούμενο όνομα "
    "και υποψήφια ονόματα από βάση δεδομένων. Επιστρέφεις ΜΟΝΟ JSON: "
    '{"matches":[1,3]}. ΚΑΝΟΝΕΣ: '
    "1) Ταίριαξε όταν το ζητούμενο είναι η ΙΔΙΑ οντότητα με τον candidate, "
    "ακόμη κι αν ο candidate έχει επιπλέον λέξεις (π.χ. ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ → "
    "ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ ΚΑΙ ΜΕΤΑΦΟΡΩΝ), είναι συντομογραφία (ΠΕΡ.ΓΕΝ. = "
    "ΠΕΡΙΦΕΡΕΙΑΚΟ ΓΕΝΙΚΟ, ΟΣΕ = ΟΡΓΑΝΙΣΜΟΣ ΣΙΔΗΡΟΔΡΟΜΩΝ), ή διαφέρουν "
    "τόνοι/κεφαλαία/εισαγωγικά/κενά. "
    "2) Επίστρεψε ΟΛΟΥΣ τους candidates που ανήκουν στον ίδιο φορέα (και το "
    "σύντομο και το πλήρες όνομα/παλαιότερη ονομασία). "
    "3) ΜΗΝ ταιριάζεις διαφορετικούς φορείς (ΥΓΕΙΑΣ ≠ ΠΑΙΔΕΙΑΣ, ΥΠΟΔΟΜΩΝ ≠ "
    "ΠΕΡΙΒΑΛΛΟΝΤΟΣ, διαφορετικά νοσοκομεία). "
    '4) Αν κανένας δεν είναι σίγουρα ο ίδιος φορέας: {"matches":[]}.'
)


def fold(s: str) -> str:
    """NFD → χωρίς τόνους → lowercase → χωρίς κενά (cache key / exact)."""
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return "".join(s.lower().split())


def _norm(s: str) -> str:
    """Όπως το fold αλλά χωρίς στίξη (για trigram similarity)."""
    return re.sub(r"[^0-9a-zα-ω]", "", fold(s))


def _tokens(s: str) -> list[str]:
    # ΠΡΟΣΟΧΗ: το fold() αφαιρεί τα κενά — για tokens χρειαζόμαστε το
    # αρχικό κείμενο (NFD/lower) πριν την αφαίρεση κενών.
    t = unicodedata.normalize("NFD", s or "")
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).lower()
    raw = re.split(r"[^0-9a-zα-ω]+", t)
    return [x for x in raw if len(x) >= 3]


def _trigrams(s: str) -> set[str]:
    s = f"  {s} "
    return {s[i:i + 3] for i in range(len(s) - 2)}


def _sim(a: str, b: str) -> float:
    ta, tb = _trigrams(a), _trigrams(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _prefix_variants(query: str, universe: set[str]) -> list[str]:
    """Deterministic: ΥΠΟΥΡΓΕΙΟ ΠΕΡΙΒΑΛΛΟΝΤΟΣ ⊂ ...ΚΑΙ ΕΝΕΡΓΕΙΑΣ.

    Ασφαλές όταν το query έχει αρκετό μήκος (>=2 λέξεις) και ο candidate
    είναι ο ίδιος τίτλος με επιπλέον κατάληξη (π.χ. «και μεταφορών»).
    """
    qn = _norm(query)
    if len(qn) < 10:
        return []
    out: list[str] = []
    for a in universe:
        an = _norm(a)
        if not an:
            continue
        if (an.startswith(qn) or qn.startswith(an)) \
                and abs(len(an) - len(qn)) <= 45:
            out.append(a)
    return out


async def _load_universe() -> set[str]:
    global _universe
    now = time.monotonic()
    if _universe[1] and now - _universe[0] < _UNIVERSE_TTL_SEC:
        return _universe[1]
    db = get_db()
    out: set[str] = set()
    # ΜΟΝΟ τα authorities του graph — τα raw ονόματα ΚΗΜΔΗΣ δεν κάνουν
    # match στο projects.authorities και μπερδεύουν το LLM.
    async for d in db["projects"].find({}, {"_id": 0, "authorities": 1}):
        for a in (d.get("authorities") or []):
            if a and len(str(a)) >= 3:
                out.add(str(a))
    _universe = (now, out)
    return out


async def _recall(query: str, universe: set[str]) -> list[tuple[float, str]]:
    q = _norm(query)
    if not q:
        return []
    q_tokens = _tokens(query)
    scored: list[tuple[float, str]] = []
    for a in universe:
        an = _norm(a)
        tri = _sim(q, an)
        if q_tokens:
            hits = sum(1 for t in q_tokens if t in an)
            tok = hits / len(q_tokens)
        else:
            tok = 0.0
        score = 0.7 * tok + 0.3 * tri
        # Strong token: το «ΑΧΕΠΑ»/«ΟΣΕ»/«ΑΣΚΛΗΠΙΕΙΟ» ως ΟΛΟΚΛΗΡΟ candidate
        for t in q_tokens:
            if t == an:
                score = max(score, 1.0)
                break
            if len(t) >= 5 and t in an and len(an) <= len(t) + 10:
                score = max(score, 0.85)
        if score >= _MIN_SIM:
            scored.append((score, a))
    scored.sort(key=lambda x: -x[0])
    return scored[:_TOP_K]


async def _llm_verify(
    query: str, cands: list[tuple[float, str]],
) -> list[str]:
    from backend.config import get_settings
    from backend.core.ai.llm_client import get_llm_client

    settings = get_settings()
    lines = "\n".join(f"{i + 1}. {a}" for i, (_, a) in enumerate(cands))
    user = f'Ζητούμενος φορέας: "{query}"\n\nΥποψήφιοι:\n{lines}'
    try:
        client = get_llm_client()
        resp = await client.chat.completions.create(
            model=settings.llm_model_reasoner,
            messages=[
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": user},
            ],
            temperature=0.0,
            max_tokens=160,
            response_format={"type": "json_object"},
        )
        data = json.loads(resp.choices[0].message.content or "{}")
        out: list[str] = []
        for raw in (data.get("matches") or []):
            try:
                n = int(raw)
            except (TypeError, ValueError):
                continue
            if 1 <= n <= len(cands):
                out.append(cands[n - 1][1])
        logger.info("authority resolver LLM: {!r} -> {} matches",
                    query, len(out))
        return out
    except Exception as exc:  # noqa: BLE001 — fail-open
        logger.warning("authority resolver LLM failed for {!r}: {}", query, exc)
        return []


async def resolve_authority_variants(query: str) -> list[str]:
    """Επιστρέφει τα authoritative variants (όπως υπάρχουν στον γράφο)."""
    qfold = fold(query)
    if not qfold:
        return []
    db = get_db()
    cached = await db[CACHE_COLLECTION].find_one({"_id": qfold})
    if cached and time.time() - float(cached.get("at") or 0) < _CACHE_TTL_SEC:
        return list(cached.get("variants") or [])
    lock = _locks.setdefault(qfold, asyncio.Lock())
    async with lock:
        cached = await db[CACHE_COLLECTION].find_one({"_id": qfold})
        if cached and time.time() - float(cached.get("at") or 0) < _CACHE_TTL_SEC:
            return list(cached.get("variants") or [])
        universe = await _load_universe()
        exact = [a for a in universe if fold(a) == qfold]
        prefix = _prefix_variants(query, universe)
        # UNION: exact + όλες οι prefix παραλλαγές («και μεταφορών» κ.λπ.)
        variants = list(dict.fromkeys(exact + prefix))
        if not variants:
            # Recall + LLM verification (συντομογραφίες/παραλλαγές)
            cands = await _recall(query, universe)
            if not cands:
                variants = []
            elif cands[0][0] >= _AUTO_ACCEPT_SIM:
                variants = [cands[0][1]]
            else:
                variants = await _llm_verify(query, cands)
        try:
            await db[CACHE_COLLECTION].update_one(
                {"_id": qfold},
                {"$set": {"query": query, "variants": variants,
                          "at": time.time()}},
                upsert=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("authority resolver cache write failed: {}", exc)
        return variants
