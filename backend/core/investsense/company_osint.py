"""🌑 Company OSINT — τι λένε τα dark/telegram κανάλια για μια εταιρεία.

Read-only scan (καμία εγγραφή!): dark_signals_raw (dark pool) + invest_signals
(source=telegram) με ΝΤΕΤΕΡΜΙΝΙΣΤΙΚΟ name/ΑΦΜ matching (mentions! — ΠΟΤΕ LLM).
Πάντα «προς διερεύνηση» — ΠΟΤΕ επιβεβαιωμένα. Honest counts πάντα.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from backend.core.investsense.darkweb_linking import mentions

logger = logging.getLogger(__name__)

_DARK_LIMIT = 400
_TG_LIMIT = 400
_MAX_ITEMS = 8


def _snippet(text: str, n: int = 260) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())[:n]


def _cred(v: Any) -> float | None:
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


async def scan_company(
    db: Any,
    name: str,
    *,
    afm: str = "",
    persons: list[str] | None = None,
    dark_limit: int = _DARK_LIMIT,
    tg_limit: int = _TG_LIMIT,
    max_items: int = _MAX_ITEMS,
) -> dict[str, Any]:
    """Σάρωσε τα τελευταία dark/telegram σήματα για αναφορές.

    Ελέγχει: εταιρεία + πρόσωπα διοίκησης/μετόχων (due diligence!) + ΑΦΜ.
    Επιστρέφει: {"checked": {...}, "items": [{..., "matched": [names]}],
    "n_hits": k, "n_persons": p, "name": name}. Fail-safe: ποτέ exception.
    """
    items: list[dict[str, Any]] = []
    checked = {"dark": 0, "telegram": 0}
    afm = (afm or "").strip()
    afm_pat = (re.compile(r"(?<!\d)" + re.escape(afm) + r"(?!\d)")
               if afm.isdigit() and len(afm) == 9 else None)
    patterns: list[tuple[str, str]] = [(" ".join(str(name or "").split()),
                                        "company")]
    for p in (persons or []):
        pn = " ".join(str(p or "").split())
        if len(pn) >= 4:
            patterns.append((pn, "person"))
    patterns = [(n, k) for (n, k) in patterns if n]
    n_persons = sum(1 for _n, k in patterns if k == "person")

    def _hits(text: str) -> list[dict[str, Any]]:
        out = [{"name": n, "kind": k} for (n, k) in patterns
               if mentions(text, n)]
        if afm_pat and afm_pat.search(text):
            out.append({"name": "ΑΦΜ " + afm, "kind": "afm"})
        return out

    try:
        cur = db["dark_signals_raw"].find(
            {}, {"text": 1, "source_url": 1, "source_type": 1,
                 "channel_name": 1, "published_at": 1, "collected_at": 1,
                 "raw_credibility": 1, "themes": 1, "_id": 0},
        ).sort("inserted_at", -1).limit(dark_limit)
        async for s in cur:
            checked["dark"] += 1
            text = s.get("text") or ""
            hits = _hits(text)
            if hits:
                items.append({
                    "kind": "dark",
                    "source": (s.get("channel_name")
                               or s.get("source_type") or "dark pool"),
                    "url": s.get("source_url"),
                    "date": (s.get("published_at") or s.get("collected_at")),
                    "snippet": _snippet(text),
                    "credibility": _cred(s.get("raw_credibility")),
                    "themes": s.get("themes") or [],
                    "matched": hits,
                })
    except Exception as exc:  # noqa: BLE001 — ποτέ δεν σπάει το drawer
        logger.warning("osint dark scan skipped: %s", exc)

    try:
        cur = db["invest_signals"].find(
            {"source": "telegram"},
            {"title": 1, "summary": 1, "authority": 1, "source_url": 1,
             "observed_at": 1, "last_seen": 1, "_id": 0},
        ).sort("last_seen", -1).limit(tg_limit)
        async for s in cur:
            checked["telegram"] += 1
            text = ((s.get("title") or "") + " "
                    + (s.get("summary") or ""))
            hits = _hits(text)
            if hits:
                items.append({
                    "kind": "telegram",
                    "source": (s.get("authority") or "Telegram"),
                    "url": s.get("source_url"),
                    "date": (s.get("observed_at") or s.get("last_seen")),
                    "snippet": _snippet(text),
                    "credibility": None,
                    "themes": [],
                    "matched": hits,
                })
    except Exception as exc:  # noqa: BLE001
        logger.warning("osint telegram scan skipped: %s", exc)

    items.sort(key=lambda it: str(it.get("date") or ""), reverse=True)
    return {
        "checked": checked,
        "items": items[:max_items],
        "n_hits": len(items),
        "n_persons": n_persons,
        "name": name,
    }
