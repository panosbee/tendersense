#!/usr/bin/env python3
"""Watchdog για το TenderSense — ΕΞΩΤΕΡΙΚΟΣ φύλακας.

Τρέχει από cron κάθε 2 λεπτά (ανεξάρτητος από το service):
- curl στο /api/health με timeout
- 2 συνεχόμενες αποτυχίες → systemctl restart + Telegram alert

Γιατί εξωτερικός: αν το event loop παγώσει, το ΙΔΙΟ το service δεν μπορεί
να το αντιληφθεί — μόνο ένας εξωτερικός παρατηρητής μπορεί.
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HEALTH_URL = "http://127.0.0.1:8300/api/health"
STATE_FILE = "/tmp/tendersense_watchdog_fails"
DEGRADED_TS_FILE = "/tmp/tendersense_watchdog_degraded_ts"
DEGRADED_ACTIVE_FILE = "/tmp/tendersense_watchdog_degraded_active"
SERVICE = "tendersense.service"
SCHEDULER_SERVICE = "tendersense-scheduler.service"
SCHEDULER_HB = "/var/www/tendersense/storage/tendersense_scheduler_heartbeat"
SCHEDULER_RESTART_TS = "/tmp/tendersense_watchdog_scheduler_restart_ts"
BATCH_PAUSE_FILE = "/var/www/tendersense/storage/tendersense_batch_paused"
ENV_FILE = "/var/www/tendersense/.env"


def _env_value(key: str) -> str:
    try:
        with open(ENV_FILE) as f:
            for line in f:
                line = line.strip()
                if line.startswith(key + "="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def send_telegram(text: str) -> None:
    token = _env_value("TELEGRAM_BOT_TOKEN")
    chat_id = _env_value("TELEGRAM_ADMIN_CHAT_ID") or _env_value("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("watchdog: telegram not configured — alert skipped")
        return
    try:
        urllib.request.urlopen(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=(f"chat_id={chat_id}&text={urllib.parse.quote(text)}").encode(),
            timeout=10,
        )
    except Exception:
        pass


def health_ok() -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=12) as r:
            return r.status == 200
    except Exception:
        return False


def _scheduler_state() -> tuple[bool, float | None]:
    """Return (service_active, heartbeat_age_seconds)."""
    r = subprocess.run(
        ["systemctl", "is-active", "--quiet", SCHEDULER_SERVICE],
        capture_output=True, text=True)
    active = r.returncode == 0
    try:
        age = max(0.0, time.time() - os.path.getmtime(SCHEDULER_HB))
    except OSError:
        age = None
    return active, age


def _scheduler_uptime_sec() -> float:
    """Seconds since the scheduler unit entered active state (best effort)."""
    try:
        r = subprocess.run(
            ["systemctl", "show", SCHEDULER_SERVICE,
             "--property=ActiveEnterTimestamp", "--value"],
            capture_output=True, text=True)
        raw = (r.stdout or "").strip()
        if not raw:
            return 9999.0
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw.replace(" UTC", " +0000"))
        return max(0.0, time.time() - dt.timestamp())
    except Exception:  # noqa: BLE001
        return 9999.0


def _maybe_restart_scheduler() -> None:
    """Detect dead/hung scheduler independently from web health.

    A long CPU-bound job can block the scheduler event loop and therefore its
    heartbeat; do not kill legitimate work before the 15-minute heavy-job
    timeout plus buffer. A genuinely hung scheduler is still restarted.

    - inactive -> restart after a 30-minute cooldown
    - heartbeat stale >1200s -> restart after the same cooldown
    - missing heartbeat -> wait until the unit has been up 180s before acting
    """
    active, age = _scheduler_state()
    if active and age is not None and age < 120:
        return
    uptime = _scheduler_uptime_sec() if (active and age is None) else 9999.0
    if active and age is None and uptime < 180:
        return
    stale = (not active) or (age is None and uptime >= 180) or (
        age is not None and age > 1200)
    if not stale:
        return
    try:
        with open(SCHEDULER_RESTART_TS) as f:
            last = float(f.read().strip() or 0)
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last < 1800:
        return
    reason = "inactive" if not active else f"heartbeat stale {int(age or 0)}s"
    send_telegram(
        f"⚠️ TenderSense scheduler: {reason} — αυτόματο restart.")
    subprocess.run(["systemctl", "restart", SCHEDULER_SERVICE], check=False)
    try:
        with open(SCHEDULER_RESTART_TS, "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass


def _maybe_send_recovery(data: dict) -> None:
    """✅ Recovery — μία φορά, όταν επανέλθει από degraded (δεν το έστελνε
    ΠΟΤΕ πριν: ο χρήστης έβλεπε degraded και δεν ήξερε πότε έκλεισε!)."""
    try:
        with open(DEGRADED_ACTIVE_FILE) as f:
            active = f.read().strip() == "1"
    except OSError:
        active = False
    if not active:
        return
    pending = int(data.get("crawler_pending_tenders") or 0)
    send_telegram(
        f"✅ TenderSense — επανήλθε σε φυσιολογική λειτουργία "
        f"(backlog: {pending}).")
    try:
        os.remove(DEGRADED_ACTIVE_FILE)
    except OSError:
        pass


def _maybe_alert_degraded() -> None:
    """Degraded (stale jobs / backlog / critical failures) → Telegram,
    με throttle 1 ώρας ώστε να μη σπαμάρει."""
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=12) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception:
        return
    if data.get("status") == "ok":
        _maybe_send_recovery(data)
        return
    try:
        with open(DEGRADED_TS_FILE) as f:
            last = float(f.read().strip() or 0)
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last < 3600:
        return
    parts: list[str] = []
    if data.get("critical_job_failures"):
        parts.append("critical: " + ", ".join(data["critical_job_failures"]))
    if data.get("stale_jobs"):
        parts.append("stale: " + ", ".join(data["stale_jobs"]))
    pending = int(data.get("crawler_pending_tenders") or 0)
    if pending > 5000:
        parts.append(f"crawl backlog: {pending}")
    qerr = (data.get("qdrant") or {}).get("last_error")
    if qerr:
        parts.append("qdrant: " + str(qerr.get("error") or qerr)[:180])
    send_telegram("⚠️ TenderSense degraded — " + "; ".join(parts or ["health check"]))
    try:
        with open(DEGRADED_TS_FILE, "w") as f:
            f.write(str(time.time()))
        with open(DEGRADED_ACTIVE_FILE, "w") as f:
            f.write("1")
    except OSError:
        pass


def main() -> int:
    if not os.path.exists(BATCH_PAUSE_FILE):
        _maybe_restart_scheduler()
    ok = health_ok()
    try:
        with open(STATE_FILE) as f:
            fails = int(f.read().strip() or 0)
    except (FileNotFoundError, ValueError):
        fails = 0

    if ok:
        if fails:
            with open(STATE_FILE, "w") as f:
                f.write("0")
        _maybe_alert_degraded()
        return 0

    fails += 1
    with open(STATE_FILE, "w") as f:
        f.write(str(fails))

    if fails < 2:
        print(f"watchdog: health failed ({fails}/2)")
        return 0

    print("watchdog: 2 συνεχόμενες αποτυχίες — restarting service")
    send_telegram("⚠️ TenderSense watchdog: το service δεν απαντούσε — αυτόματο restart.")
    subprocess.run(["systemctl", "restart", SERVICE], check=False)
    with open(STATE_FILE, "w") as f:
        f.write("0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
