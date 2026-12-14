#!/usr/bin/env python3
"""tenant_activity.py — «τι κάνουν οι πελάτες» στο Telegram (κάθε 10').

ΓΙΑ ΤΟΝ OPERATOR: όταν NASA/Nova/Space μπαίνουν και δουλεύουν, να το ξέρεις
χθες! Διαβάζει:
- **Logins**: users.last_login_at/ip — νέο login → alert με IP + ώρα.
- **Δραστηριότητα**: engagement_events (views/decisions/fundsense/drafts —
  το instrumentation!) από την τελευταία εκτέλεση (window 15').
Στέλνει ΜΟΝΟ όταν υπάρχει κάτι (ΧΩΡΙΣ spam!). State: /tmp/tenant_activity_state.json

Cron: */10 * * * *  (cd /var/www/tendersense && .venv/bin/python scripts/tenant_activity.py)
Προσθήκη πελάτη: ΜΙΑ γραμμή στο TENANTS (icon/label/email).
"""
from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "/var/www/tendersense")

ENV = Path("/var/www/tendersense/.env")
STATE = Path("/tmp/tenant_activity_state.json")
WINDOW_MIN = 15  # 10' cron + buffer — να μη χάνονται events στα όρια

TENANTS = [
    {"icon": "🔵", "label": "NOVA ICT", "email": "demo@novaict.gr"},
    {"icon": "🟣", "label": "SPACE HELLAS", "email": "demo@spacehellas.gr"},
]


def env_value(key: str) -> str:
    try:
        for line in ENV.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        STATE.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


def send_telegram(text: str) -> bool:
    token = env_value("TELEGRAM_BOT_TOKEN")
    chat = env_value("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    try:
        r = subprocess.run(
            ["curl", "-s", "-X", "POST",
             f"https://api.telegram.org/bot{token}/sendMessage",
             "-d", f"chat_id={chat}", "--data-urlencode", f"text={text}"],
            capture_output=True, text=True, timeout=20)
        return '"ok":true' in (r.stdout or "")
    except Exception:
        return False


async def collect(since: datetime) -> list[dict]:
    from backend.db.mongo import get_db

    db = get_db()
    out: list[dict] = []
    for t in TENANTS:
        u = await db["users"].find_one(
            {"email": t["email"]},
            {"_id": 1, "last_login_at": 1, "last_login_ip": 1,
             "last_seen_at": 1, "last_seen_ip": 1})
        if not u:
            continue
        events = await db["engagement_events"].find(
            {"user_id": u["_id"], "created_at": {"$gte": since}},
            {"kind": 1, "source": 1, "meta": 1}).to_list(500)
        out.append({
            **t,
            "user_id": str(u["_id"]),
            "last_login_at": (str(u.get("last_login_at"))
                              if u.get("last_login_at") else ""),
            "last_login_ip": str(u.get("last_login_ip") or ""),
            "last_seen_at": (str(u.get("last_seen_at"))
                             if u.get("last_seen_at") else ""),
            "last_seen_ip": str(u.get("last_seen_ip") or ""),
            "events": events,
        })
    return out


def _summarize(events: list[dict]) -> list[str]:
    """Ανθρώπινη σύνοψη — αποφάσεις ΠΡΩΤΑ (σπάνιες + σημαντικές!)."""
    lines: list[str] = []
    for e in events:
        if e.get("kind") == "decision":
            meta = e.get("meta") or {}
            lines.append(f"🧠 ΑΠΟΦΑΣΗ: {meta.get('decision', '?')} "
                         f"(κωδ. {str(meta.get('code', ''))[:18]})")
    c: Counter = Counter()
    for e in events:
        k, s = e.get("kind"), str(e.get("source") or "")
        if k == "view":
            label = {"match": "προβολή match",
                     "drawer_tender": "προβολή διαγωνισμού",
                     "drawer_company": "προβολή εταιρείας",
                     "drawer_project": "προβολή έργου"}.get(
                         s, "προβολή")
            c[label] += 1
        elif k == "draft":
            c["draft προσφοράς"] += 1
        elif k == "status":
            c["αλλαγή status match"] += 1
        elif k and str(k).startswith("fundsense"):
            c["FundSense περιήγηση"] += 1
        elif k and str(k).startswith("margin"):
            c["Margin (κόστη/έργα)"] += 1
    for label, n in c.most_common(6):
        lines.append(f"• {label} ×{n}")
    return lines


def main() -> None:
    import asyncio

    now = datetime.now(timezone.utc)
    state = load_state()
    # DEDUP: window = από την ΤΕΛΕΥΤΑΙΑ εκτέλεση (+60" buffer ασφαλείας) —
    # ΟΧΙ πάντα 15' πίσω (αλλιώς ξαναστέλνει τα ίδια events 2 φορές!)
    since = now - timedelta(minutes=WINDOW_MIN)
    lc = state.get("last_check") or ""
    if lc:
        try:
            candidate = datetime.fromisoformat(lc) - timedelta(seconds=60)
            if candidate > since:
                since = candidate
        except (TypeError, ValueError):
            pass

    rows = asyncio.run(collect(since))
    first_run = not state.get("logins")
    state.setdefault("logins", {})
    alerted = state.setdefault("login_alerted", {})
    seen = state.setdefault("seen", {})
    seen_alerted = state.setdefault("seen_alerted", {})
    import time as _time
    now_ts = _time.time()
    blocks: list[str] = []
    for r in rows:
        uid = r["user_id"]
        lines: list[str] = []
        ll = state["logins"].get(uid, "")
        ip = str(r.get("last_login_ip") or "")
        is_local = ip in ("127.0.0.1", "::1", "localhost", "")
        # Cooldown 4h ανά tenant + ΠΟΤΕ alerts από localhost (E2E/scripts!)
        can_alert = (not is_local
                     and now_ts - float(alerted.get(uid, 0)) > 4 * 3600)
        login_fired = False
        if (r["last_login_at"] and r["last_login_at"] != ll
                and "None" not in r["last_login_at"]):
            state["logins"][uid] = r["last_login_at"]
            if not first_run and can_alert:
                alerted[uid] = now_ts
                login_fired = True
                lines.append(
                    f"🔑 ΝΕΟ LOGIN — {r['last_login_at'][:19]} "
                    f"(IP {r['last_login_ip']})")
        # 🟢 ΕΝΕΡΓΟΣ ΤΩΡΑ: last_seen_at (update σε κάθε page load, το /me!).
        # Τα sessions ΔΕΝ ξανα-λογκάρουν → χωρίς αυτό οι ενεργοί πελάτες
        # φαίνονται «αόρατοι» (last_login_at παγωμένο!). Alert μόνο όταν
        # «ξανάρθαν»: πρόσφατο (<10') + απουσία >30' από το προηγούμενο seen.
        rs = str(r.get("last_seen_at") or "")
        if rs and "None" not in rs:
            try:
                rt = datetime.fromisoformat(rs.replace(" ", "T"))
                if rt.tzinfo is None:
                    rt = rt.replace(tzinfo=timezone.utc)
                if rt > now:
                    rt = now
                seen_ip = str(r.get("last_seen_ip") or "")
                seen_is_local = seen_ip in ("127.0.0.1", "::1", "localhost", "")
                prev = seen.get(uid) or ""
                gap_ok = True
                if prev:
                    pt = datetime.fromisoformat(prev.replace(" ", "T"))
                    if pt.tzinfo is None:
                        pt = pt.replace(tzinfo=timezone.utc)
                    gap_ok = (rt - pt).total_seconds() > 1800
                if (not login_fired and not first_run and gap_ok
                        and not seen_is_local
                        and (now - rt).total_seconds() < 600
                        and now_ts - float(seen_alerted.get(uid, 0)) > 2 * 3600):
                    seen_alerted[uid] = now_ts
                    lines.append(
                        f"🟢 ΕΝΕΡΓΟΣ ΤΩΡΑ — δραστηριότητα {rs[11:19]} "
                        f"(IP {r['last_seen_ip'] or ip})")
                seen[uid] = rs
            except (ValueError, TypeError):
                pass
        lines += _summarize(r["events"])
        if lines:
            blocks.append(f"{r['icon']} {r['label']}\n" + "\n".join(lines))

    if blocks:
        text = (f"📊 ΔΡΑΣΤΗΡΙΟΤΗΤΑ ΠΕΛΑΤΩΝ (τελευταία {WINDOW_MIN}′)\n\n"
                + "\n\n".join(blocks))
        ok = send_telegram(text)
        print("ALERT SENT" if ok else "alert created — telegram FAILED")
    else:
        print("quiet (no activity)")

    state["last_check"] = now.isoformat()
    save_state(state)


if __name__ == "__main__":
    main()
