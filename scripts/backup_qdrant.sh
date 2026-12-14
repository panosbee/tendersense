#!/usr/bin/env bash
# Qdrant snapshot backup — ΟΛΕΣ οι collections (όχι μόνο tenders).
# Cron: 0 3 * * * bash /var/www/tendersense/scripts/backup_qdrant.sh
# Χρήση: bash scripts/backup_qdrant.sh [DEST_DIR]
# Restore (χειροκίνητο):
#   curl -X POST "http://127.0.0.1:6335/collections/<col>/snapshots/upload?priority=snapshot" \
#     -F "snapshot=@/var/www/tendersense/storage/backups/qdrant_<col>_<stamp>.snapshot"
set -euo pipefail

DEST="${1:-/var/www/tendersense/storage/backups}"
STAMP=$(date +%Y%m%d_%H%M%S)
QDRANT_URL="${QDRANT_URL:-http://127.0.0.1:6335}"
KEEP=7
mkdir -p "$DEST"

COLLECTIONS=$(curl -s "$QDRANT_URL/collections" | python3 -c \
  "import sys,json;d=json.load(sys.stdin);print(' '.join(c['name'] for c in d.get('result',{}).get('collections',[])))" 2>/dev/null || true)
if [ -z "$COLLECTIONS" ]; then
  echo "FAILED: δεν πήρα collections από $QDRANT_URL"
  exit 1
fi

FAILED=0
for COL in $COLLECTIONS; do
  RESP=$(curl -s -X POST "$QDRANT_URL/collections/$COL/snapshots" -H 'Content-Type: application/json' -d '{}')
  NAME=$(echo "$RESP" | python3 -c "import sys,json;print(json.load(sys.stdin).get('result',{}).get('name',''))" 2>/dev/null || true)
  if [ -z "$NAME" ]; then
    echo "FAILED snapshot $COL: $RESP"
    FAILED=1
    continue
  fi
  OUT="$DEST/qdrant_${COL}_${STAMP}.snapshot"
  curl -s "$QDRANT_URL/collections/$COL/snapshots/$NAME" -o "$OUT"
  echo "Saved: $OUT ($(du -h "$OUT" | cut -f1))"
  ls -1t "$DEST"/qdrant_"$COL"_*.snapshot 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f
done

if [ "$FAILED" -ne 0 ]; then
  echo "ΟΛΟΚΛΗΡΩΘΗΚΕ ΜΕ ΑΠΟΤΥΧΙΕΣ"
  exit 1
fi

# Legacy ονοματοδοσία (qdrant_snapshot_*.snapshot — μόνο η collection tenders):
# κρατάμε έως 3 για συμβατότητα, τα υπόλοιπα τα καλύπτουν τα per-collection.
ls -1t "$DEST"/qdrant_snapshot_*.snapshot 2>/dev/null | tail -n +4 | xargs -r rm -f

echo "OK — όλες οι collections"
