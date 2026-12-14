"""Relevance — «ΓΙΑ ΣΕΝΑ»: σύνδεση αλυσίδων με το προφίλ (deterministic).

Κανένα LLM: το «ΓΙΑ ΣΕΝΑ» προκύπτει από exact/κανονικοποιημένα δεδομένα:
- **client hit**: το ΑΦΜ της αλυσίδας ∈ ΑΦΜ πελατών της φίρμας (exact) → 1.0
- **mandate hit**: αξία εντός ticket range ΚΑΙ λέξη-κλειδί τομέα στο κείμενο
  της αλυσίδας (τίτλοι/φορείς) → 0.7
- **client name hit** (fallback χωρίς ΑΦΜ): distinctive λέξεις → 0.6

Ο κανόνας: ΠΟΤΕ «μάλλον» — κάθε hit έχει ρητό λόγο/τεκμήριο.
"""
from __future__ import annotations

from typing import Any

_CLIENT_STRENGTH = 1.0
_MANDATE_STRENGTH = 0.7
_NAME_STRENGTH = 0.6


async def org_profile(db: Any, org_id: Any) -> dict[str, Any]:
    """Προφίλ φίρμας: πελάτες + ενεργά mandates (org-scoped)."""
    clients = [c async for c in db["invest_advisory_clients"].find(
        {"org_id": org_id, "status": {"$ne": "archived"}},
        {"name": 1, "vat": 1})]
    mandates = [m async for m in db["invest_mandates"].find(
        {"org_id": org_id, "status": {"$ne": "closed"}},
        {"title": 1, "sectors": 1, "ticket_min_eur": 1, "ticket_max_eur": 1,
         "geographies": 1})]
    return {"clients": clients, "mandates": mandates}


def _chain_afms(chain: dict[str, Any]) -> set[str]:
    afms: set[str] = set()
    for lk in chain.get("links") or []:
        afm = str((lk.get("refs") or {}).get("afm") or "").strip()
        if afm:
            afms.add(afm)
    for c in chain.get("candidates") or []:
        afm = str(c.get("afm") or "").strip()
        if afm:
            afms.add(afm)
    return afms


def _chain_text(chain: dict[str, Any]) -> str:
    parts = [str(chain.get("title") or "")]
    for lk in chain.get("links") or []:
        parts.append(str(lk.get("label") or ""))
    for c in chain.get("candidates") or []:
        parts.append(str(c.get("name") or ""))
    return " ".join(parts).lower()


def relevance_for_chain(chain: dict[str, Any],
                        profile: dict[str, Any]) -> dict[str, Any]:
    """Deterministic «ΓΙΑ ΣΕΝΑ» — hits + score + λόγοι. Ποτέ «μάλλον»."""
    hits: list[dict[str, Any]] = []
    afms = _chain_afms(chain)

    for c in profile.get("clients") or []:
        vat = str(c.get("vat") or "").strip()
        if vat and vat in afms:
            hits.append({"type": "client", "strength": _CLIENT_STRENGTH,
                         "label": f"Ο πελάτης σου: {c.get('name')}",
                         "evidence": f"ΑΦΜ {vat} στην αλυσίδα (exact)"})

    text = _chain_text(chain)
    value = float(chain.get("value_eur") or 0)
    for m in profile.get("mandates") or []:
        tmin = m.get("ticket_min_eur")
        tmax = m.get("ticket_max_eur")
        in_range = (
            (value > 0)
            and (tmin is None or value >= float(tmin))
            and (tmax is None or value <= float(tmax))
        )
        sector_hits = [s for s in (m.get("sectors") or [])
                       if str(s).strip() and str(s).strip().lower() in text]
        if in_range and sector_hits:
            hits.append({
                "type": "mandate", "strength": _MANDATE_STRENGTH,
                "label": f"Mandate: {m.get('title')}",
                "evidence": (f"αξία €{value:,.0f} εντός ticket · τομείς: "
                             + ", ".join(sector_hits))})
        elif in_range and not (m.get("sectors") or []):
            hits.append({
                "type": "mandate", "strength": _MANDATE_STRENGTH * 0.7,
                "label": f"Mandate: {m.get('title')}",
                "evidence": f"αξία €{value:,.0f} εντός ticket"})

    if not hits:
        for c in profile.get("clients") or []:
            name = str(c.get("name") or "").strip()
            words = [w for w in name.split() if len(w) >= 5][:2]
            if words and any(w.lower() in text for w in words):
                hits.append({"type": "client_name", "strength": _NAME_STRENGTH,
                             "label": f"Πιθανός πελάτης: {name}",
                             "evidence": f"όνομα «{' '.join(words)}» στην αλυσίδα"})

    score = max((h["strength"] for h in hits), default=0.0)
    return {"score": round(score, 2), "hits": hits,
            "reasons": [h["label"] for h in hits]}


def attach_relevance(chains: list[dict[str, Any]],
                     profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Γράφει το relevance σε κάθε αλυσίδα (in place) — για το scoring."""
    for ch in chains:
        rel = relevance_for_chain(ch, profile)
        if rel["score"] > 0:
            ch["relevance"] = rel
    return chains
