"""GLEIF — LEI / νομική ταυτότητα / ownership (V2 §100, §12-13).

Free API (χωρίς key), throttled + cached 24h + fail-safe. Δύο χρήσεις:
1. **Νομική ταυτότητα**: legal name/status/jurisdiction/νομική μορφή/έδρα
   (GEMI αρ. στο registeredAs — ΟΧΙ ΑΦΜ για Ελλάδα!)
2. **Όμιλος**: direct/ultimate parent (GLEIF relationships) — 404 = καμία
   καταγεγραμμένη σχέση (ΟΧΙ σφάλμα!).
Περιορισμός που ΤΟΝ ΔΗΛΩΝΟΥΜΕ: το GLEIF καλύπτει κυρίως εισηγμένες/
χρηματοοικονομικές εταιρείες — οι μικρές συχνά δεν έχουν LEI.
Name search → θόρυβος (π.χ. «NOVA» = 1521!) → **LLM pick** (llm_pick, task=lei).
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from loguru import logger

_LOCK: asyncio.Lock | None = None
_last_call = 0.0
_TTL = 24 * 3600.0


async def _get(path: str, params: dict[str, Any] | None = None) -> dict | None:
    """GET με throttle (1.5s) + cache 24h + 404→None + fail-safe."""
    global _last_call, _LOCK

    from backend.core.ttl_cache import ttl_get, ttl_set

    key = f"gleif:{path}:{sorted((params or {}).items())}"
    cached = ttl_get(key)
    if cached is not None:
        return cached.get("data")
    if _LOCK is None:
        _LOCK = asyncio.Lock()
    async with _LOCK:
        wait = 1.5 - (time.monotonic() - _last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        _last_call = time.monotonic()
        try:
            import httpx

            async with httpx.AsyncClient(timeout=25) as c:
                resp = await c.get(
                    "https://api.gleif.org/api/v1" + path,
                    params=params or {},
                    headers={"Accept": "application/vnd.api+json"})
            if resp.status_code == 404:
                ttl_set(key, {"data": None}, _TTL)
                return None
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning("gleif {} failed: {}", path, exc)
            return None
        ttl_set(key, {"data": data}, _TTL)
        return data if isinstance(data, dict) else None


def extract_record(rec: dict[str, Any]) -> dict[str, Any]:
    """Καθαρή: GLEIF record → {"lei","name","status","jurisdiction","city",
    "gemi","legal_form"} (testable)."""
    ent = ((rec.get("attributes") or {}).get("entity")) or {}
    addr = ent.get("legalAddress") or {}
    ra = ent.get("registeredAt") or {}
    return {
        "lei": rec.get("id"),
        "name": (ent.get("legalName") or {}).get("name"),
        "status": ent.get("status"),
        "jurisdiction": ent.get("jurisdiction")
        or ent.get("legalJurisdiction"),
        "city": addr.get("city"),
        "country": addr.get("country"),
        "gemi": ent.get("registeredAs"),
        "ra": ra.get("id"),
        "legal_form": (ent.get("legalForm") or {}).get("id"),
        "last_update": ((rec.get("attributes") or {}).get("registration")
                        or {}).get("lastUpdateDate"),
        "conformity": (rec.get("attributes") or {}).get("conformityFlag"),
    }


async def search_names(name: str, *, limit: int = 10) -> list[dict[str, Any]]:
    """Αναζήτηση LEI κατά νομική επωνυμία (GLEIF fulltext).

    ⚠️ LIVE BUG που έκρυβε το fail-safe: το `filter[entity.legalName]`
    είναι ΑΚΥΡΟ στο GLEIF API → HTTP 400 → ΠΑΝΤΑ «Δεν βρέθηκε LEI»!
    Το `filter[fulltext]` δουλεύει (και με ΕΛΛΗΝΙΚΑ ονόματα — δοκιμασμένο:
    «BYTE COMPUTER» → 1 hit, «ΠΛΑΙΣΙΟ» → 1 hit).
    """
    if not (name or "").strip():
        return []
    d = await _get("/lei-records",
                   {"filter[fulltext]": str(name).strip()[:120],
                    "page[size]": min(max(1, limit), 25)})
    if not d:
        return []
    return [extract_record(r) for r in (d.get("data") or [])]


async def parents(lei: str) -> dict[str, Any]:
    """Parents + ΔΗΛΩΜΕΝΕΣ ΕΞΑΙΡΕΣΕΙΣ (NATURAL_PERSONS — όχι «καμία σχέση»!).

    Το GLEIF: όταν ΔΕΝ υπάρχει «related» link αλλά «reporting-exception»,
    η εταιρεία δηλώνει ότι ο έλεγχος ασκείται από ΦΥΣΙΚΑ ΠΡΟΣΩΠΑ — αυτό
    είναι πληροφορία, ΟΧΙ κενό! (live: ΠΛΑΙΣΙΟ direct+ultimate exceptions).
    """
    out: dict[str, Any] = {
        "direct_parent": None, "ultimate_parent": None,
        "direct_parent_exception": None, "ultimate_parent_exception": None,
    }
    rec = await _get(f"/lei-records/{lei}")
    rels = ((rec or {}).get("data") or {}).get("relationships") or {}
    for rel in ("direct-parent", "ultimate-parent"):
        key = rel.replace("-", "_")
        links = ((rels.get(rel) or {}).get("links") or {})
        if links.get("reporting-exception"):
            ex = await _get(f"/lei-records/{lei}/{rel}-reporting-exception")
            att = ((ex or {}).get("data") or {}).get("attributes") or {}
            if att:
                out[f"{key}_exception"] = {
                    "reason": att.get("reason") or att.get("category"),
                    "category": att.get("category"),
                }
        elif links.get("related"):
            d = await _get(f"/lei-records/{lei}/{rel}")
            if d and isinstance(d.get("data"), dict):
                out[key] = extract_record(d["data"])
    return out


async def isins(lei: str) -> list[str]:
    """ISIN(s) που συνδέονται με το LEI (GLEIF relationships.isins)."""
    d = await _get(f"/lei-records/{lei}/isins")
    out: list[str] = []
    for r in ((d or {}).get("data") or []):
        v = ((r.get("attributes") or {}).get("isin"))
        if v:
            out.append(str(v))
    return out


async def company_identity(name: str, *, use_llm: bool = True) -> dict[str, Any]:
    """Νομική ταυτότητα + όμιλος από GLEIF. Deterministic + LLM pick αν θόρυβος."""
    disclaimer = ("GLEIF (δωρεάν δημόσιο μητρώο LEI) — καλύπτει κυρίως "
                  "εισηγμένες/χρηματοοικονομικές εταιρείες· αν δεν υπάρχει "
                  "καταχώριση, ΔΕΝ σημαίνει ότι η εταιρεία δεν υπάρχει.")
    cands = await search_names(name)
    if not cands:
        return {"found": False,
                "reason": "Δεν βρέθηκε καταχώριση LEI για αυτή την επωνυμία.",
                "disclaimer": disclaimer}
    pick = None
    method = "none"
    reason = None
    if len(cands) == 1:
        pick, method = cands[0], "single"
    elif use_llm:
        from backend.core.investsense.intel import llm_pick

        items = [{"name": c.get("name"),
                  "hint": f"{c.get('status') or ''} · {c.get('city') or ''} "
                          f"{c.get('country') or ''} · LEI {c.get('lei')}"}
                 for c in cands]
        res = await llm_pick(f"Ελληνική εταιρεία: {name}", items, task="lei")
        if res is not None:
            method = "llm"
            reason = res.get("reason")
            if res.get("pick_index") is not None:
                pick = cands[res["pick_index"]]
    if pick is None:
        pick, method = cands[0], "top"
    own = await parents(str(pick.get("lei") or ""))
    return {
        "found": True,
        "entity": pick,
        "direct_parent": own["direct_parent"],
        "ultimate_parent": own["ultimate_parent"],
        "direct_parent_exception": own["direct_parent_exception"],
        "ultimate_parent_exception": own["ultimate_parent_exception"],
        "isins": await isins(str(pick.get("lei") or "")),
        "matched_by": method,
        "reason": reason,
        "candidates_count": len(cands),
        "record_url": f"https://search.gleif.org/#/record/{pick.get('lei')}",
        "disclaimer": disclaimer,
    }
