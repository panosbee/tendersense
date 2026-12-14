"""🚨 Dark Room → Alerts: νέα verified links → ΕΝΕΡΓΑ tenders → Telegram!

Μετά το link_pool (νέα linked_at!) → βρες ΕΝΕΡΓΑ tenders που ταιριάζουν
(authority_name!) → alert στον operator. State/cooldown — no spam!
Πάντα «προς διερεύνηση» — ΠΟΤΕ επιβεβαιωμένα!
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_STATE = Path("/tmp/darkweb_alerts_state.json")
_ENV = Path("/var/www/tendersense/.env")


def _load_state() -> dict[str, Any]:
    try:
        if _STATE.exists():
            return json.loads(_STATE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    return {}


def _save_state(s: dict[str, Any]) -> None:
    try:
        _STATE.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


async def _send_telegram(text: str) -> bool:
    """Telegram από .env (ίδιο pattern με tenant_activity!) — fail-safe."""
    try:
        tok = chat = ""
        for line in _ENV.read_text(encoding="utf-8").splitlines():
            if line.startswith("TELEGRAM_BOT_TOKEN="):
                tok = line.split("=", 1)[1].strip().strip('"').strip("'")
            elif line.startswith("TELEGRAM_CHAT_ID="):
                chat = line.split("=", 1)[1].strip().strip('"').strip("'")
        if not tok or not chat:
            return False
        import httpx

        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(
                f"https://api.telegram.org/bot{tok}/sendMessage",
                data={"chat_id": chat, "text": text[:3900]})
        return r.status_code == 200
    except Exception:  # noqa: BLE001
        return False



_GENERIC = {
    "έργο", "υπηρεσία", "υπηρεσίες", "σύστημα", "συστήματα", "δημόσιο",
    "δημόσια", "προμήθεια", "προμήθειες", "υποστήριξη", "συντήρηση",
    "ανάπτυξη", "κατασκευή", "εγκατάσταση", "λειτουργία", "τεχνική",
    "τεχνικός", "εξοπλισμός", "προϊόν", "προϊόντα", "δίκτυο", "δίκτυα",
    "ασφάλεια", "υγεία", "παιδεία", "μεταφορά", "μεταφορές",
    "περιβάλλον", "ενέργεια",
    "project", "services", "service", "system", "systems", "public",
    "support", "supply", "maintenance", "development",
}


def _norm_text(value: Any) -> str:
    import unicodedata
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^0-9a-zα-ωά-ώ]+", " ", text)


def _title_tokens(title: Any) -> set[str]:
    return {
        token for token in re.findall(r"[α-ωά-ώa-z]{6,}", _norm_text(title))
        if token not in _GENERIC
    }


def _signal_matches_tender(tender: dict[str, Any], summary: str,
                           entities: list[str]) -> bool:
    tokens = _title_tokens(tender.get("title"))
    if not tokens:
        return False
    haystack = _norm_text(summary + " " + " ".join(entities))
    hits = sum(1 for token in tokens if token in haystack)
    return hits >= min(2, len(tokens))


async def _notify_tenants_for(
    db: Any, tender: dict[str, Any], signal_doc: dict[str, Any],
    summary: str,
) -> int:
    """V3-TENANTS: priority alerts (in-app!) σε όσους έχουν MATCH στο έργο!

    Γράφει στο `priority_alerts` (kind=«dark_signal») — το «Σήμερα» (/api/today!)
    το δείχνει αυτόματα. Πάντα «προς διερεύνηση» + πηγή!
    """
    n = 0
    try:
        tid = tender.get("_id")
        if not tid:
            return 0
        seen: set = set()
        cursor = db["matches"].find(
            {"tender_id": tid}, {"user_id": 1}).limit(25)
        async for m in cursor:
            uid = m.get("user_id")
            if not uid or uid in seen:
                continue
            seen.add(uid)
            exists = await db["priority_alerts"].find_one(
                {"user_id": uid, "tender_id": tid, "kind": "dark_signal"})
            if exists:
                continue
            await db["priority_alerts"].update_one(
                {"user_id": uid, "tender_id": tid, "kind": "dark_signal"},
                {"$set": {
                    "user_id": uid, "tender_id": tid,
                    "kind": "dark_signal",
                    "payload": {
                        "summary": summary[:400],
                        "url": signal_doc.get("source_url") or "",
                        "source": signal_doc.get("channel_name") or "",
                    },
                    "created_at": datetime.now(timezone.utc)}},
                upsert=True)
            n += 1
    except Exception as exc:  # noqa: BLE001
        logger.warning("[DarkAlerts] tenant notify failed: %s", exc)
    return n


async def alert_new_linked_tenders(
    db: Any, hours: int = 6,
) -> dict[str, Any]:
    """Νέα verified signals (πρόσφατα linked!) → ΕΝΕΡΓΑ tenders → Telegram!"""
    state = _load_state()
    sent = set(state.get("sent") or [])
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    now_dt = datetime.now(timezone.utc)  # datetime OBJECT (bug: string vs
    # datetime ΔΕΝ συγκρίνονται στη Mongo — πάντα 0 matches!!!)
    now_iso = now_dt.isoformat()

    alerts: list[str] = []
    checked = 0
    tenant_n = 0
    try:
        cursor = db["dark_signals_raw"].find(
            {"linked_entities.0": {"$exists": True},
             "linked_at": {"$gte": cutoff}},
            {"linked_entities": 1, "sanitized_summary": 1, "text": 1,
             "source_url": 1, "channel_name": 1},
        ).sort("linked_at", -1).limit(20)
        async for d in cursor:
            checked += 1
            key = str(d.get("_id"))
            if key in sent:
                continue
            ents = [str(e.get("name") or "").strip()
                    for e in (d.get("linked_entities") or [])]
            ents = [e for e in ents if len(e) >= 5]
            if not ents:
                continue
            tender_hit = None
            for name in ents[:3]:
                rx = re.escape(name[:40])
                tender_hit = await db["tenders"].find_one(
                    {"status": "active", "deadline": {"$gt": now_dt},
                     "authority_name": {"$regex": rx, "$options": "i"}},
                    {"_id": 1, "title": 1, "authority_name": 1,
                     "deadline": 1})
                if tender_hit:
                    break
            if tender_hit:
                summary = (d.get("sanitized_summary")
                           or d.get("text") or "")[:150].replace("\n", " ")
                if not _signal_matches_tender(tender_hit, summary, ents):
                    continue
                alerts.append(
                    f"🎯 {(tender_hit.get('authority_name') or '?')[:60]}\n"
                    f"   Έργο: {(tender_hit.get('title') or '')[:80]}\n"
                    f"   Λήξη: {str(tender_hit.get('deadline') or '')[:10]}\n"
                    f"   Σήμα: {summary}\n"
                    f"   Πηγή: {d.get('source_url') or d.get('channel_name') or '?'}")
                sent.add(key)
                # V3-TENANTS: priority alerts σε όσους έχουν MATCH!
                tenant_n += await _notify_tenants_for(db, tender_hit, d, summary)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[DarkAlerts] scan failed: %s", exc)

    telegram_ok = False
    if alerts:
        text = ("🚨 DARK ROOM → ΕΝΕΡΓΑ ΕΡΓΑ (" + str(len(alerts)) + ")\n"
                + "═══\n" + "\n\n".join(alerts[:4])
                + "\n\n⚠️ Προς διερεύνηση — όχι επιβεβαιωμένα!")
        telegram_ok = await _send_telegram(text)
        logger.info("[DarkAlerts] %d alerts (telegram=%s)",
                    len(alerts), telegram_ok)

    state["sent"] = (list(sent))[-500:]  # cap — no growth!
    state["last_check"] = now_iso
    _save_state(state)
    return {"checked": checked, "alerts": len(alerts),
            "tenants_notified": tenant_n, "telegram": telegram_ok}
