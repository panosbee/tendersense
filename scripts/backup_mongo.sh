#!/usr/bin/env bash
# Backup της MongoDB του TenderSense (DB `tendersense` @ 27019).
# Διαβάζει το URI από το .env (κανένα μυστικό σκληρό στο script).
# Cron: 0 2 * * * bash /var/www/tendersense/scripts/backup_mongo.sh
set -euo pipefail

DEST="${1:-/var/backups/tendersense}"
ENV_FILE="/var/www/tendersense/.env"
STAMP=$(date +%Y%m%d_%H%M%S)
LOG="/tmp/tendersense_mongo_backup.log"
KEEP=14

mkdir -p "$DEST"
cd "$DEST"

URI=$(grep -E '^MONGO_URI=' "$ENV_FILE" | head -n1 | cut -d= -f2- | tr -d '"'"'"' ' | tr -d '\r')
# authSource=admin — ο χρήστης της app ζει στο admin DB (χωρίς αυτό: SCRAM auth fail)
if [[ "$URI" != *authSource=* ]]; then
    URI="${URI}/?authSource=admin"
fi

echo "== $(date) tendersense mongo backup ==" >> "$LOG"
if ! mongodump --uri="$URI" --db=tendersense --out="$DEST/dump_$STAMP" >> "$LOG" 2>&1; then
    echo "MONGODUMP FAILED — backup δημιουργήθηκε με αποτυχία" >> "$LOG"
    exit 1
fi

tar -czf "tendersense_$STAMP.tar.gz" "dump_$STAMP" >> "$LOG" 2>&1
rm -rf "dump_$STAMP"

# Κράτα τα τελευταία KEEP, σβήσε παλιότερα
ls -1t tendersense_*.tar.gz 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f

echo "OK — $(du -sh tendersense_$STAMP.tar.gz | cut -f1)" >> "$LOG"
