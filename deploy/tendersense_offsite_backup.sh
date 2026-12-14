#!/usr/bin/env bash
# TenderSense — Offsite backup (Cloudflare R2, restic).
#
# Backup: Mongo dumps (/var/backups/tendersense/*.tar.gz) + Qdrant snapshots
# (/var/www/tendersense/storage/backups/*.snapshot).
# Προϋπόθεση: φρέσκο τοπικό backup (≤26h) — ποτέ offsite stale δεδομένα.
# systemd: tendersense-offsite-backup.timer (καθημερινά 04:15 UTC).
set -Eeuo pipefail
umask 077

CONFIG_FILE="${TENDERSENSE_OFFSITE_CONFIG_FILE:-/etc/tendersense/offsite-backup.env}"
LOCAL_BACKUP_ROOT="${TENDERSENSE_BACKUP_ROOT:-/var/backups/tendersense}"
SNAPSHOT_DIR="${TENDERSENSE_QDRANT_SNAPSHOTS:-/var/www/tendersense/storage/backups}"
LOCK_FILE="${TENDERSENSE_OFFSITE_LOCK_FILE:-/run/lock/tendersense-offsite-backup.lock}"
STATUS_FILE="${LOCAL_BACKUP_ROOT}/offsite-status.json"
MAX_BACKUP_AGE_HOURS="${TENDERSENSE_OFFSITE_MAX_BACKUP_AGE_HOURS:-26}"

log() { printf '[%s] %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*"; }
fail() { log "ERROR: $*"; exit 1; }

require_cmd() {
    command -v "$1" >/dev/null 2>&1 || fail "required command not found: $1"
}

require_cmd restic
require_cmd flock
require_cmd python3

[ -f "$CONFIG_FILE" ] || fail "missing config: $CONFIG_FILE"
if [ -n "$(find "$CONFIG_FILE" -perm /077 -print -quit)" ]; then
    fail "config must not be group/world readable: $CONFIG_FILE"
fi

exec 9>"$LOCK_FILE"
flock -n 9 || fail "another offsite backup is running"

set -a
# shellcheck source=/dev/null
. "$CONFIG_FILE"
set +a

[ -n "${RESTIC_REPOSITORY:-}" ] || fail "RESTIC_REPOSITORY is required"
export RESTIC_CACHE_DIR="${RESTIC_CACHE_DIR:-/var/cache/restic/tendersense}"

# 1) Ποτέ stale δεδομένα: φρέσκο τοπικό backup υποχρεωτικό
LATEST_MONGO="$(ls -1t "$LOCAL_BACKUP_ROOT"/tendersense_*.tar.gz 2>/dev/null | head -1 || true)"
[ -n "$LATEST_MONGO" ] || fail "no local mongo backup found in $LOCAL_BACKUP_ROOT"
AGE_H=$(( ($(date +%s) - $(stat -c %Y "$LATEST_MONGO")) / 3600 ))
[ "$AGE_H" -le "$MAX_BACKUP_AGE_HOURS" ] || fail "local backup too old: ${AGE_H}h"

# Μόνο τα ΤΕΛΕΥΤΑΙΑ artifacts ανά ομάδα (το ιστορικό ημερών το κρατά το
# restic με τα snapshots/retention — όχι το filesystem ως συσσώρευση).
declare -a FILES=("$LATEST_MONGO")
shopt -s nullglob
COLLECTIONS="$(ls "$SNAPSHOT_DIR"/qdrant_*.snapshot 2>/dev/null \
    | sed -E 's#.*/qdrant_(.+)_[0-9]{8}_[0-9]{6}\.snapshot#\1#' | sort -u)"
for col in $COLLECTIONS; do
    latest="$(ls -1t "$SNAPSHOT_DIR"/qdrant_"${col}"_*.snapshot 2>/dev/null | head -1 || true)"
    [ -n "$latest" ] && FILES+=("$latest")
done
log "artifacts προς offsite: ${#FILES[@]} αρχεία"

# 2) Init μόνο την πρώτη φορά
if ! restic snapshots --latest 1 >/dev/null 2>&1; then
    log "repository not initialized — restic init"
    restic init || fail "restic init failed"
fi

# 3) Backup (τελευταία dumps + τελευταία qdrant snapshots)
restic backup \
    --tag tendersense --tag production \
    "${FILES[@]}" \
    || fail "restic backup failed"

# 4) Retention
restic forget --keep-daily 14 --keep-weekly 8 --keep-monthly 6 --prune \
    || fail "restic forget failed"

# 5) Επαλήθευση 1% των δεδομένων
restic check --read-data-subset=1% || fail "restic check failed"

SNAP_COUNT="$(restic snapshots --json | python3 -c \
    'import sys,json;print(len(json.load(sys.stdin)))')"
LATEST_SIZE="$(restic stats latest --json | python3 -c \
    'import sys,json;print(json.load(sys.stdin).get("total_size",0))' \
    2>/dev/null || echo 0)"

cat > "$STATUS_FILE" <<JSON
{"ok": true, "finished_at": "$(date -u +'%Y-%m-%dT%H:%M:%SZ')", "snapshots": ${SNAP_COUNT}, "latest_size_bytes": ${LATEST_SIZE}}
JSON
log "OK — snapshots=${SNAP_COUNT} size=${LATEST_SIZE} bytes"
