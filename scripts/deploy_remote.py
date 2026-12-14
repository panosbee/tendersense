#!/usr/bin/env python3
"""Deploy αρχείων στον Hetzner με safety + auto-rollback.

Κάνει ΠΑΝΤΑ: ast-check (.py) → mkdir -p remote dirs → backup remote →
scp → md5 verify → restart services → health check (8300) → rollback αν αποτύχει.

Χρήση:
    python scripts/deploy_remote.py backend/api/catalogs.py frontend/x.html
    python scripts/deploy_remote.py --no-restart file.py
    python scripts/deploy_remote.py --restart tendersense file.py
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import subprocess
import sys
import time
from pathlib import Path

SSH_TARGET = "hetzner"
ROOT = "/var/www/tendersense"
DEFAULT_SERVICES = ["tendersense", "tendersense-2",
                    "tendersense-scheduler", "tendersense-heavy",
                    "tendersense-collector", "tendersense-matcher"]


def local(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def ssh(cmd: str) -> subprocess.CompletedProcess:
    return local(["ssh", "-o", "ConnectTimeout=15", SSH_TARGET, cmd])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--restart", nargs="*", default=None)
    ap.add_argument("--no-restart", action="store_true")
    ap.add_argument("--skip-health", action="store_true")
    args = ap.parse_args()

    files = [Path(f) for f in args.files]
    for f in files:
        if not f.exists():
            print("MISSING:", f)
            return 1
        if f.suffix == ".py":
            try:
                ast.parse(f.read_text(encoding="utf-8-sig"))
            except SyntaxError as exc:
                print(f"AST FAIL {f}: {exc}")
                return 1
    print(f"ast/checks OK ({len(files)} files)")

    dirs = sorted({f.parent.as_posix() for f in files if str(f.parent) != "."})
    if dirs:
        r = ssh("mkdir -p " + " ".join(f"{ROOT}/{d}" for d in dirs))
        if r.returncode != 0:
            print("mkdir FAILED:", r.stderr)
            return 1

    ts = time.strftime("%Y%m%d-%H%M%S")
    backup = f"/tmp/deploy_backup_{ts}"
    stage = f"/tmp/deploy_stage_{ts}"
    cmds = [f"mkdir -p {backup}", f"mkdir -p {stage}"]
    for f in files:
        parent = f.parent.as_posix()
        backup_parent = f"{backup}/{parent}" if parent != "." else backup
        stage_parent = f"{stage}/{parent}" if parent != "." else stage
        cmds.append(f"mkdir -p '{backup_parent}'")
        cmds.append(f"mkdir -p '{stage_parent}'")
        cmds.append(
            f"cp '{ROOT}/{f.as_posix()}' '{backup_parent}/' 2>/dev/null || true")
    r = ssh(" && ".join(cmds))
    if r.returncode != 0:
        print("stage/backup mkdir FAILED:", r.stderr)
        return 1
    print("backup:", backup, "stage:", stage)

    # Upload and verify EVERYTHING in staging first. A failed scp/md5 cannot
    # leave a partially updated live tree.
    for f in files:
        r = local(["scp", str(f), f"{SSH_TARGET}:{stage}/{f.as_posix()}"])
        if r.returncode != 0:
            print(f"scp FAILED {f}: {r.stderr}")
            ssh(f"rm -rf '{stage}'")
            return 1
        local_md5 = hashlib.md5(f.read_bytes()).hexdigest()
        remote = ssh(f"md5sum '{stage}/{f.as_posix()}'")
        remote_md5 = remote.stdout.split()[0] if remote.stdout else ""
        if local_md5 != remote_md5:
            print(f"MD5 MISMATCH {f}: local={local_md5} remote={remote_md5}")
            ssh(f"rm -rf '{stage}'")
            return 1
    print(f"staged + md5 OK ({len(files)} files)")

    for f in files:
        r = ssh(f"cp -a '{stage}/{f.as_posix()}' '{ROOT}/{f.as_posix()}'")
        if r.returncode != 0:
            print(f"COPY FAILED {f}: {r.stderr}")
            return rollback(f"copy failed: {f}")
    ssh(f"rm -rf '{stage}'")
    print(f"applied ({len(files)} files)")

    def rollback(reason: str) -> int:
        print(f"ROLLBACK: {reason}")
        cmds = []
        for f in files:
            parent = f.parent.as_posix()
            backup_parent = f"{backup}/{parent}" if parent != "." else backup
            cmds.append(
                f"cp '{backup_parent}/{f.name}' '{ROOT}/{f.as_posix()}' "
                f"2>/dev/null || true")
        ssh(" && ".join(cmds))
        services = args.restart if args.restart else DEFAULT_SERVICES
        ssh("systemctl restart " + " ".join(services))
        time.sleep(10)
        r = ssh("curl -s -m 5 -o /dev/null -w '%{http_code}' "
                "http://127.0.0.1:8300/api/health")
        print("health after rollback:", r.stdout.strip())
        return 1

    needs_restart = any(
        f.parts and f.parts[0] in ("backend", "scripts", "deploy")
        for f in files
    ) or any(f.suffix == ".py" for f in files)
    services = args.restart if args.restart else DEFAULT_SERVICES
    if args.no_restart or (args.restart is None and not needs_restart):
        print("deploy OK — no service restart needed")
        return 0
    if not args.no_restart:
        r = ssh("systemctl restart " + " ".join(services))
        if r.returncode != 0:
            return rollback(f"restart failed: {r.stderr[:200]}")
        time.sleep(16)
        r = ssh("systemctl is-active " + " ".join(services))
        if "inactive" in r.stdout or "failed" in r.stdout:
            return rollback(f"services not active: {r.stdout.strip()}")
        if not args.skip_health:
            code = ""
            for _ in range(8):
                r = ssh("curl -s -m 5 -o /dev/null -w '%{http_code}' "
                        "http://127.0.0.1:8300/api/health")
                code = r.stdout.strip()
                if code == "200":
                    break
                time.sleep(5)
            if code != "200":
                return rollback(f"health check failed (code={code})")
    print("deploy OK" + ("" if args.no_restart else f" — services: {' '.join(services)}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
