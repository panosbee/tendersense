"""Live dashboard — ζωντανή εικόνα για ό,τι συμβαίνει στο TenderSense OS.

Χρήση από το PC σου (CMD ή PowerShell):
    ssh hetzner "cd /var/www/tendersense && .venv/bin/python -m scripts.live_dashboard"

Προαιρετικά:
    --interval 5   (δευτερόλεπτα refresh, default 5)
    --once         (ένα snapshot και έξοδος)
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymongo

GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
DIM = "\033[2m"
BOLD = "\033[1m"
RESET = "\033[0m"


def sh(cmd: str, timeout: float = 10.0) -> str:
    try:
        res = subprocess.run(
            cmd, shell=True, capture_output=True, text=True, timeout=timeout
        )
        return (res.stdout or "").strip()
    except Exception:
        return ""


def mongo_uri() -> str:
    env = {}
    with open("/var/www/tendersense/.env", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return next(v for k, v in env.items() if "MONGO" in k.upper() and v)


def section(title: str) -> str:
    return f"\n{BOLD}{CYAN}── {title} {'─' * max(0, 58 - len(title))}{RESET}"


def dot(ok: bool, label: str) -> str:
    return f"{GREEN}●{RESET} {label}" if ok else f"{RED}●{RESET} {label}"


class Dashboard:
    def __init__(self) -> None:
        self.db = pymongo.MongoClient(mongo_uri())["tendersense"]
        self.prev: dict[str, int] = {}
        self.nova_last_login = None
        self.errors_cache = ("", 0.0)

    def _delta(self, key: str, value: int) -> str:
        prev = self.prev.get(key)
        self.prev[key] = value
        if prev is None or value == prev:
            return ""
        diff = value - prev
        return f" {YELLOW}(+{diff}){RESET}" if diff > 0 else f" {YELLOW}({diff}){RESET}"

    # ── sections ────────────────────────────────────────────────────────
    def services(self) -> str:
        units = ["tendersense", "tendersense-scheduler", "nginx", "docker", "mongod", "qdrant"]
        states = sh("systemctl is-active " + " ".join(units)).splitlines()
        while len(states) < len(units):
            states.append("unknown")
        parts = [dot(s == "active", u.replace("tendersense", "TS")) for u, s in zip(units, states)]
        return section("ΥΠΗΡΕΣΙΕΣ") + "\n  " + "   ".join(parts)

    def system(self) -> str:
        load = open("/proc/loadavg").read().split()[:3]
        cores = os.cpu_count() or 1
        mem = {}
        for line in open("/proc/meminfo"):
            k, v = line.split(":", 1)
            mem[k] = int(v.strip().split()[0])
        total_gb = mem.get("MemTotal", 0) / 1024 / 1024
        avail_gb = mem.get("MemAvailable", 0) / 1024 / 1024
        d_root = shutil.disk_usage("/")
        d_var = shutil.disk_usage("/var")
        return (
            section("ΣΥΣΤΗΜΑ")
            + f"\n  load: {', '.join(load)} / {cores} cores"
            + f"   ·   RAM: {avail_gb:.0f}G free / {total_gb:.0f}G"
            + f"   ·   disk: / {d_root.free / 2**30:.0f}G free, /var {d_var.free / 2**30:.0f}G free"
        )

    def jobs(self) -> str:
        backfill = sh('pgrep -f "[b]ackfill_project_docs"')
        reindex = subprocess.run(
            ["systemctl", "is-active", "reindex-after-backfill"],
            capture_output=True, text=True,
        ).stdout.strip()
        pdoc = self.db.project_documents.count_documents({})
        lines = [section("ΔΟΥΛΕΙΕΣ (background)")]
        lines.append(
            f"  backfill εγγράφων έργων: "
            + (f"{GREEN}ΤΡΕΧΕΙ{RESET}" if backfill else f"{DIM}idle{RESET}")
            + f"   ·   project_documents: {pdoc}{self._delta('pdoc', pdoc)}"
        )
        reindex_state = sh("journalctl -u reindex-after-backfill -n 1 --no-pager | tail -1 | cut -c1-110")
        lines.append(f"  reindex tenders: {reindex or '—'}   {DIM}{reindex_state}{RESET}")
        return "\n".join(lines)

    def data(self) -> str:
        db = self.db
        now = datetime.now(timezone.utc)
        matches = db.matches.count_documents({})
        matches_svc = db.matches.count_documents({"product_kind": "service"})
        new_matches = db.matches.count_documents({"matched_at": {"$gte": now - timedelta(hours=1)}})
        reports_15m = 0
        try:
            reports_15m = db.agent_reports.count_documents(
                {"updated_at": {"$gte": now - timedelta(minutes=15)}, "status": "completed"}
            )
        except Exception:
            pass
        projects = db.projects.count_documents({})
        identifiers = db.document_identifiers.count_documents({})

        def last_age(collection: str, kind_field: str | None = None) -> str:
            try:
                doc = db[collection].find_one({}, sort=[("_id", -1)])
                if not doc:
                    return "—"
                ts = doc.get("created_at")
                if not isinstance(ts, datetime):
                    return "—"
                aware = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts
                mins = int((now - aware).total_seconds() // 60)
                kind = f" · {doc.get(kind_field)}" if kind_field and doc.get(kind_field) else ""
                return f"{mins}' πριν{kind}"
            except Exception:
                return "—"

        return (
            section("ΔΕΔΟΜΕΝΑ (ζωντανά)")
            + f"\n  matches: {matches}{self._delta('matches', matches)} (υπηρεσίες: {matches_svc})"
            + f"   ·   νέα matches/1h: {new_matches}"
            + f"\n  projects: {projects}   ·   identifiers: {identifiers}"
            + f"   ·   AI reports/15': {reports_15m}"
            + f"\n  τελευταίο AI event: {last_age('agent_events', 'kind')}"
            + f"   ·   τελευταίο ledger event: {last_age('events', 'event_type')}"
        )

    def nova(self) -> str:
        users = {}
        for email in ("demo@novaict.gr", "demo@foreas.gr"):
            doc = self.db.users.find_one(
                {"email": email}, {"last_login_at": 1, "last_login_ip": 1, "login_count": 1}
            ) or {}
            users[email] = doc
        lines = [section("NOVA")]

        def age(ts: datetime | None) -> str:
            if not isinstance(ts, datetime):
                return "—"
            aware = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts
            mins = int((datetime.now(timezone.utc) - aware).total_seconds() // 60)
            if mins < 60:
                return f"{mins}' πριν"
            if mins < 60 * 24:
                return f"{mins // 60}h {mins % 60}' πριν"
            days = mins // (60 * 24)
            return "1 ημέρα πριν" if days == 1 else f"{days} μέρες πριν"

        nov = users.get("demo@novaict.gr", {})
        lines.append(
            f"  supplier demo login: {nov.get('last_login_at')} από {nov.get('last_login_ip')}"
            f"  ({age(nov.get('last_login_at'))})"
        )
        foras = users.get("demo@foreas.gr", {})
        lines.append(
            f"  φορέας demo login:   {foras.get('last_login_at')} από {foras.get('last_login_ip')}"
            f"  ({age(foras.get('last_login_at'))})"
        )

        # Πραγματική τελευταία κίνηση από το ΔΙΚΤΥΟ της Nova — με ΣΩΣΤΗ
        # χρονολογική σειρά: access.log (σήμερα) → .1 → .2.gz κ.λπ.
        last_hit = ""
        for path in ("/var/log/nginx/access.log", "/var/log/nginx/access.log.1"):
            last_hit = sh(f"grep -h 80.245.166 {path} 2>/dev/null | tail -1")
            if last_hit:
                break
        if not last_hit:
            for i in range(2, 30):
                path = f"/var/log/nginx/access.log.{i}.gz"
                last_hit = sh(f"zgrep -h 80.245.166 {path} 2>/dev/null | tail -1")
                if last_hit:
                    break
        hit_age = "—"
        try:
            import re

            m = re.search(r"\[(\d{2})/(\w{3})/(\d{4}):(\d{2}):(\d{2}):(\d{2})", last_hit)
            if m:
                months = {mn: i for i, mn in enumerate(
                    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
                dt = datetime(
                    int(m.group(3)), months[m.group(2)], int(m.group(1)),
                    int(m.group(4)), int(m.group(5)), int(m.group(6)),
                    tzinfo=timezone.utc,
                )
                hit_age = age(dt)
        except Exception:
            pass
        lines.append(
            "  τελευταία κίνηση δικτύου Nova: "
            + (f"{hit_age}  {DIM}{last_hit.split('] ')[-1][:70]}{RESET}" if last_hit else f"{DIM}κανένα{RESET}")
        )

        last_alert = sh("grep ALERT /tmp/nova_alert.log 2>/dev/null | tail -1")
        alert_count = sh("grep -c ALERT /tmp/nova_alert.log 2>/dev/null") or "0"
        lines.append(
            f"  alerts: {alert_count} συνολικά · τελευταίο: {last_alert or '—'}"
        )
        return "\n".join(lines)

    def activity(self) -> str:
        feed = sh(
            "grep -v -e ' /static/' -e favicon.ico /var/log/nginx/access.log "
            "| tail -6 | cut -c19-150"
        )
        lines = [section("ΤΕΛΕΥΤΑΙΑ ΚΙΝΗΣΗ (web)")]
        for row in feed.splitlines():
            lines.append("  " + row)
        if not feed:
            lines.append(f"  {DIM}—{RESET}")
        return "\n".join(lines)

    def crawlers(self) -> str:
        lines = [section("CRAWLERS (τελευταίο run ανά πηγή)")]
        for source in ("isupplies", "eshdis", "kimdis", "diavgeia"):
            doc = self.db.crawler_runs.find_one(
                {"source": source},
                {"status": 1, "started_at": 1, "found": 1, "errors": 1},
                sort=[("started_at", -1)],
            )
            if not doc:
                lines.append(f"  {source}: {DIM}—{RESET}")
                continue
            started = doc.get("started_at")
            age = ""
            if isinstance(started, datetime):
                age = f"{int((datetime.now(timezone.utc) - started.replace(tzinfo=started.tzinfo or timezone.utc)).total_seconds() // 60)}' πριν"
            status = doc.get("status") or "?"
            ok = status in ("ok", "succeeded", "success")
            mark = f"{GREEN}ok{RESET}" if ok else f"{YELLOW}{status}{RESET}"
            found = doc.get("items_found", doc.get("found", doc.get("new_items")))
            errors = doc.get("errors", doc.get("error_count"))
            extra = f" · found={found} errors={errors}" if (found is not None or errors is not None) else ""
            lines.append(f"  {source}: {mark}{extra} · {age}")
        return "\n".join(lines)

    def errors(self) -> str:
        now = time.monotonic()
        if now - self.errors_cache[1] > 30:
            self.errors_cache = (
                sh(
                    "journalctl -u tendersense --since -1h -p err --no-pager "
                    "| tail -3 | cut -c1-150",
                    timeout=15,
                ),
                now,
            )
        lines = [section("ΣΦΑΛΜΑΤΑ (1h, tendersense)")]
        err_text = self.errors_cache[0]
        if err_text and "No entries" not in err_text:
            for row in err_text.splitlines():
                lines.append(f"  {RED}{row[:150]}{RESET}")
        else:
            lines.append(f"  {GREEN}κανένα ✓{RESET}")
        return "\n".join(lines)

    def semantic(self) -> str:
        """Semantic layer — NER/relations workers + entities/edges."""
        ner_state = (sh("systemctl is-active ts-ner-extract") or "").strip()
        rel_state = (sh("systemctl is-active ts-relations-extract") or "").strip()
        dot_ner = f"{GREEN}●{RESET}" if ner_state == "active" else f"{RED}●{RESET}"
        dot_rel = f"{GREEN}●{RESET}" if rel_state == "active" else f"{RED}●{RESET}"
        lines = [section("SEMANTIC LAYER (NER + relations)")]
        try:
            ner_done = self.db.tenders.count_documents(
                {"ner_extracted_at": {"$exists": True, "$ne": None}})
            entities = self.db.market_entities.count_documents({})
            edges = self.db.market_edges.count_documents({})
            top = list(self.db.market_edges.aggregate([
                {"$group": {"_id": "$relation", "n": {"$sum": 1}}},
                {"$sort": {"n": -1}}, {"$limit": 5},
            ]))
            top_txt = ", ".join(f"{r['_id']} {r['n']}" for r in top) or "—"
        except Exception:  # noqa: BLE001
            ner_done = entities = edges = 0
            top_txt = "—"
        lines.append(f"  {dot_ner} ts-ner-extract · {dot_rel} ts-relations-extract"
                     f"   ·   entities: {entities}   ·   edges: {edges}")
        lines.append(f"  tenders NER: {ner_done} (νέα πρώτα)   ·   top: {top_txt}")
        return "\n".join(lines)

    def render(self) -> str:
        now_gr = datetime.now(timezone.utc) + timedelta(hours=3)
        header = (
            f"{BOLD}TenderSense OS — LIVE{RESET}   "
            f"{now_gr.strftime('%d/%m %H:%M:%S')} GR   "
            f"{DIM}Ctrl+C για έξοδο{RESET}"
        )
        blocks = [
            header,
            self.services(),
            self.system(),
            self.jobs(),
            self.data(),
            self.semantic(),
            self.nova(),
            self.crawlers(),
            self.activity(),
            self.errors(),
        ]
        return "\n".join(blocks)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    dash = Dashboard()
    try:
        while True:
            print("\033[2J\033[H", end="")
            try:
                print(dash.render())
            except Exception as exc:  # noqa: BLE001
                print(f"{RED}dashboard error: {exc}{RESET}")
            if args.once:
                break
            time.sleep(max(2.0, args.interval))
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
