"""Telegram Sense — δημόσια κανάλια (t.me/s web preview) → invest_signals.

Adapted από Αίολο Tier-1 telegram_intel (μηχανή #4!). ΜΗΔΕΝ credentials —
δημόσιο web preview (όπως RSS). Ο χρήστης ορίζει κανάλια (TELEGRAM_SENSE_CHANNELS).
ΩΜΗ ΠΡΟΣΟΧΗ: πολλά ελληνικά handles είναι πιασμένα από άσχετα → ΠΑΝΤΑ validation
με og:title πριν την προσθήκη (validate_channel!).
"""
from __future__ import annotations

import hashlib
import html as html_module
import re
from datetime import datetime, timezone
from typing import Any

import httpx

SOURCE = "telegram"
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
MAX_MESSAGES = 30
_MIN_TEXT = 40

# Default: το ΕΠΙΒΕΒΑΙΩΜΕΝΟ κανάλι (data centers/AI/υποδομές — αγγλόφωνο!).
# Ο χρήστης προσθέτει ενεργειακά/υποδομών κανάλια μέσω env (τα ελληνικά handles
# θέλουν προσοχή — πολλά είναι πιασμένα από άσχετα content!).
DEFAULT_CHANNELS = ["data_center_hub"]


def parse_tme_html(html: str, handle: str) -> list[dict[str, Any]]:
    """Pure parser (testable!): data-post blocks → {post_id, date, text}."""
    out: list[dict[str, Any]] = []
    parts = html.split('data-post="')
    for p in parts[1:]:
        q = p.find('"')
        if q < 0:
            continue
        ref = p[:q]
        if "/" not in ref or not ref.lower().startswith(handle.lower()):
            continue
        post_id = ref.split("/", 1)[1]
        dt = re.search(r'<time[^>]*datetime="([^"]+)"', p)
        tm = re.search(r'tgme_widget_message_text[^>]*>([\s\S]*?)</div>', p)
        if not tm:
            continue
        text = re.sub(r"<br\s*/?>", "\n", tm.group(1))
        text = re.sub(r"<[^>]+>", " ", text)
        text = html_module.unescape(re.sub(r"[ \t]+", " ", text)).strip()
        if len(text) < _MIN_TEXT:
            continue
        out.append({"post_id": str(post_id),
                    "date": dt.group(1) if dt else None,
                    "text": text[:600]})
    return out[:MAX_MESSAGES]


def message_to_signal(handle: str, msg: dict[str, Any]) -> dict[str, Any]:
    """Pure: μήνυμα → signal item (schema του sources store!)."""
    text = str(msg.get("text") or "").strip()
    post_id = str(msg.get("post_id") or "")
    url = f"https://t.me/{handle}/{post_id}"
    observed = None
    if msg.get("date"):
        try:
            observed = datetime.fromisoformat(
                str(msg["date"]).replace("Z", "+00:00"))
        except ValueError:
            observed = None
    return {
        "source_id": hashlib.sha1(url.encode()).hexdigest()[:20],
        "source_url": url,
        "title": text[:300],
        "summary": text[300:1500] or None,
        "signal_type": "other",
        "stage": "unknown",
        "authority": f"Telegram @{handle}",
        "budget_eur": None,
        "observed_at": observed or datetime.now(timezone.utc),
        "raw": {"via": "t.me/s", "handle": handle, "post_id": post_id},
    }


async def fetch_channel(handle: str, *, limit: int = MAX_MESSAGES) -> list[dict[str, Any]]:
    """Κατέβασε + parse ένα κανάλι. [] σε κάθε αποτυχία (ΠΟΤΕ exception!)."""
    handle = handle.lstrip("@").strip()
    if not handle:
        return []
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False,
                                     headers={"User-Agent": _UA}) as client:
            r = await client.get(f"https://t.me/s/{handle}")
            if r.status_code != 200:
                return []
            msgs = parse_tme_html(r.text, handle)
        return [message_to_signal(handle, m) for m in msgs[:limit]]
    except Exception:  # noqa: BLE001 — fail-safe
        return []


async def validate_channel(handle: str) -> dict[str, Any]:
    """Έλεγξε ΠΡΙΝ την προσθήκη: 200 + preview + og:title (μην πιάσεις άσχετο!)."""
    handle = handle.lstrip("@").strip()
    if not handle:
        return {"ok": False, "reason": "κενό handle"}
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False,
                                     headers={"User-Agent": _UA}) as client:
            r = await client.get(f"https://t.me/s/{handle}")
            if r.status_code != 200:
                return {"ok": False, "reason": f"HTTP {r.status_code}",
                        "handle": handle}
            n = len(re.findall(r"tgme_widget_message_text", r.text))
            title = re.search(
                r'<meta property="og:title" content="([^"]*)"', r.text)
            og = html_module.unescape(title.group(1)) if title else ""
            return {"ok": n > 1, "handle": handle, "messages": n,
                    "channel_title": og,
                    "reason": "" if n > 1 else "χωρίς web preview"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc), "handle": handle}


async def ingest_telegram_sense(db: Any, handles: list[str] | None = None) -> dict[str, Any]:
    """Fetch όλα τα κανάλια → upsert_signals (checksum/events/linking δώρο!)."""
    from backend.core.investsense.sources.store import upsert_signals

    if handles is None:
        try:
            from backend.config import get_settings
            raw = getattr(get_settings(), "telegram_sense_channels", "") or ""
            handles = [h.strip() for h in str(raw).split(",") if h.strip()]
        except Exception:  # noqa: BLE001
            handles = []
        if not handles:
            handles = list(DEFAULT_CHANNELS)

    total = {"inserted": 0, "updated": 0, "unchanged": 0}
    per: list[dict[str, Any]] = []
    for handle in handles:
        items = await fetch_channel(handle)
        if not items:
            per.append({"handle": handle, "messages": 0})
            continue
        stats = await upsert_signals(db, SOURCE, items)
        for k in total:
            total[k] += int(stats.get(k) or 0)
        per.append({"handle": handle, "messages": len(items),
                    "new": stats.get("inserted", 0)})
    return {"channels": per, "signals": total, "handles": handles}


async def recent_telegram_signals(db: Any, *, limit: int = 10) -> list[dict[str, Any]]:
    """Τελευταία signals από telegram (για το tool/endpoint!)."""
    out = []
    async for d in db["invest_signals"].find(
            {"source": SOURCE}).sort("observed_at", -1).limit(limit):
        out.append({"title": (d.get("title") or "")[:200],
                    "channel": (d.get("raw") or {}).get("handle"),
                    "observed_at": (d["observed_at"].isoformat()
                                    if d.get("observed_at") else None),
                    "url": d.get("source_url")})
    return out
