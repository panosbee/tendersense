"""Cyber Watchtower — OTX (AlienVault) threat intel → invest_signals.

Μηχανή #5 από Αίολο! Τα pulses του OTX (malware/CVE/threat actors) γίνονται
signals της πλατφόρμας, με GR-relevance flag (targeted_countries/κείμενο).
GreyNoise key κρατείται για enrichment IPs (v2 — δεν έχουμε IP assets v1).
Καθαρά deterministic mapping — ΠΟΤΕ LLM εδώ.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

SOURCE = "cyber_otx"
_API = "https://otx.alienvault.com/api/v1"
LOOKBACK_DAYS = 7
MAX_PULSES = 60

_GR_RX = re.compile(
    r"greece|greek|hellenic|athens|\bgr\b|\bgrc\b|ελλ[αά]δ|ελλην", re.IGNORECASE)
_GR_COUNTRIES = {"GR", "GRC", "Greece", "Greece, Hellenic Republic"}


def is_gr_relevant(pulse: dict[str, Any]) -> bool:
    """Pure: αφορά Ελλάδα? (countries/tags/κείμενο!)"""
    for c in (pulse.get("targeted_countries") or []):
        if str(c).strip() in _GR_COUNTRIES:
            return True
    hay = " ".join([
        str(pulse.get("name") or ""),
        str(pulse.get("description") or "")[:2000],
        " ".join(str(t) for t in (pulse.get("tags") or [])),
        " ".join(str(i) for i in (pulse.get("industries") or [])),
    ])
    return bool(_GR_RX.search(hay))


def pulse_to_signal(pulse: dict[str, Any]) -> dict[str, Any] | None:
    """Pure: OTX pulse → signal item (schema του store!)."""
    name = str(pulse.get("name") or "").strip()
    pid = str(pulse.get("id") or "").strip()
    if not name or not pid:
        return None
    observed = None
    for k in ("modified", "created"):
        v = pulse.get(k)
        if v:
            try:
                observed = datetime.fromisoformat(
                    str(v).replace("Z", "+00:00"))
                break
            except ValueError:
                continue
    desc = str(pulse.get("description") or "").strip()
    extra: list[str] = []
    for key, label in (("industries", "κλάδοι"), ("targeted_countries", "χώρες"),
                       ("malware_families", "malware"),
                       ("attack_ids", "ATT&CK")):
        vals = [str(x) for x in (pulse.get(key) or [])][:6]
        if vals:
            extra.append(f"{label}: {', '.join(vals)}")
    tags = [str(t) for t in (pulse.get("tags") or [])][:8]
    summary = " · ".join(filter(None, [
        f"TLP:{pulse.get('tlp')}" if pulse.get("tlp") else "",
        ("tags: " + ", ".join(tags)) if tags else "",
        *extra,
    ]))
    return {
        "source_id": pid,
        "source_url": f"https://otx.alienvault.com/pulse/{pid}",
        "title": name[:300],
        "summary": ((desc[:800] + ("\n" if summary else "") + summary)[:1500]
                    or None),
        "signal_type": "other",
        "stage": "unknown",
        "authority": "OTX (AlienVault)",
        "budget_eur": None,
        "observed_at": observed or datetime.now(timezone.utc),
        "raw": {"via": "otx", "pulse_id": pid,
                "gr_relevant": is_gr_relevant(pulse)},
    }


async def fetch_otx_pulses() -> list[dict[str, Any]]:
    """Τελευταία subscribed pulses (7 ημέρες). [] σε κάθε αποτυχία."""
    from backend.config import get_settings

    key = getattr(get_settings(), "otx_api_key", "") or ""
    if not key:
        return []
    since = (datetime.now(timezone.utc)
             - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    try:
        async with httpx.AsyncClient(timeout=40) as client:
            r = await client.get(
                f"{_API}/pulses/subscribed",
                params={"limit": MAX_PULSES, "modified_since": since},
                headers={"X-OTX-API-KEY": key})
            if r.status_code != 200:
                return []
            data = r.json()
        return [p for p in (data.get("results") or [])
                if isinstance(p, dict)]
    except Exception:  # noqa: BLE001 — fail-safe
        return []


async def ingest_cyber(db: Any) -> dict[str, Any]:
    """Fetch → signals (upsert με checksum/events/linking δώρο!)."""
    from backend.core.investsense.sources.store import upsert_signals

    pulses = await fetch_otx_pulses()
    items = [s for s in (pulse_to_signal(p) for p in pulses) if s]
    if not items:
        return {"pulses": 0, "signals": {}}
    stats = await upsert_signals(db, SOURCE, items)
    gr = sum(1 for s in items if (s.get("raw") or {}).get("gr_relevant"))
    return {"pulses": len(items), "gr_relevant": gr, "signals": stats}


async def recent_cyber_signals(db: Any, *, limit: int = 12,
                               gr_only: bool = False) -> list[dict[str, Any]]:
    q: dict[str, Any] = {"source": SOURCE}
    if gr_only:
        q["raw.gr_relevant"] = True
    out = []
    async for d in db["invest_signals"].find(q).sort("observed_at", -1).limit(limit):
        out.append({"title": (d.get("title") or "")[:200],
                    "authority": d.get("authority"),
                    "observed_at": (d["observed_at"].isoformat()
                                    if d.get("observed_at") else None),
                    "gr_relevant": bool((d.get("raw") or {}).get("gr_relevant")),
                    "url": d.get("source_url")})
    return out
