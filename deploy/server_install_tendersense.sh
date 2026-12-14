#!/usr/bin/env bash
# TenderSense — server install (Hetzner dedicated, δίπλα στο MedResearch)
# Σχεδιασμένο πάνω στο deepdive 2026-08-17:
#   - ΑΠΟΜΟΝΩΣΗ: δικό μας docker mongo στο 27019 (ΟΧΙ η κοινή mongod στο 27017)
#   - Πόρτα 8300 (το 8000 ανήκει στο MedResearch AI platform)
#   - Path: /var/www/tendersense (τίποτα μέσα στο /var/www/Caroline)
#   - systemd service restart=always (1 worker — απαίτηση του in-memory scheduler/rate limiter)
# ΔΕΝ αγγίζει: nginx, mongod, discovery, neuroionm, nightscout, τίποτα.
set -euo pipefail

APP_DIR=/var/www/tendersense
MONGO_PORT=27019
MONGO_USER=tendersense
MONGO_PASS_FILE=$APP_DIR/.mongo_password
APP_PORT=8300

echo "== [1/6] Mongo password + docker container (port $MONGO_PORT) =="
mkdir -p "$APP_DIR"
if [ ! -f "$MONGO_PASS_FILE" ]; then
  openssl rand -base64 24 > "$MONGO_PASS_FILE"
  chmod 600 "$MONGO_PASS_FILE"
fi
MONGO_PASS=$(cat "$MONGO_PASS_FILE")

if docker ps -a --format '{{.Names}}' | grep -q '^ts-mongo$'; then
  echo "  ts-mongo υπάρχει ήδη — skip"
else
  docker run -d --name ts-mongo --restart unless-stopped \
    -p 127.0.0.1:$MONGO_PORT:27017 \
    -v ts_mongo_data:/data/db \
    -e MONGO_INITDB_ROOT_USERNAME=$MONGO_USER \
    -e MONGO_INITDB_ROOT_PASSWORD="$MONGO_PASS" \
    mongo:7
  echo "  ts-mongo created (127.0.0.1:$MONGO_PORT)"
fi

echo "== [2/6] Directories =="
mkdir -p "$APP_DIR"/storage/{logs,uploads,pdfs,backups,chroma_data}
chown -R root:root "$APP_DIR"

echo "== [3/6] Python venv =="
if [ ! -d "$APP_DIR/.venv" ]; then
  python3.12 -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/pip" install --upgrade pip -q

echo "== [4/6] systemd service =="
MONGO_URI="mongodb://$MONGO_USER:$MONGO_PASS@127.0.0.1:$MONGO_PORT"
cat > /etc/systemd/system/tendersense.service <<EOF
[Unit]
Description=TenderSense backend (FastAPI)
After=network.target docker.service

[Service]
Type=simple
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port $APP_PORT --workers 1
Restart=always
RestartSec=5
KillSignal=SIGINT
TimeoutStopSec=60

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
echo "  tendersense.service installed"

echo "== [5/6] Backup cron (ημερήσιο mongodump, 14 ημέρες) =="
cat > /etc/cron.d/tendersense-backup <<EOF
30 3 * * * root docker exec ts-mongo mongodump --uri "mongodb://127.0.0.1:$MONGO_PORT" --db tendersense --archive=/tmp/ts_backup.archive && mv /tmp/ts_backup.archive $APP_DIR/storage/backups/ts_\$(date +\%Y\%m\%d).archive && find $APP_DIR/storage/backups -name 'ts_*.archive' -mtime +14 -delete
EOF
echo "  backup cron installed"

echo "== [6/6] Tesseract (OCR) =="
if ! command -v tesseract >/dev/null 2>&1; then
  apt-get update -y && apt-get install -y tesseract-ocr tesseract-ocr-ell
fi
tesseract --version | head -1

echo ""
echo "== ΕΓΚΑΤΑΣΤΑΣΗ ΟΛΟΚΛΗΡΩΘΗΚΕ =="
echo "  Mongo URI (για το .env): $MONGO_URI"
echo "  Επόμενα βήματα:"
echo "  1. Ανέβασε τον κώδικα:  rsync/ scp σε $APP_DIR (βλ. deploy_tendersense.sh)"
echo "  2. Ανέβασε το .env.production ως $APP_DIR/.env"
echo "  3. .venv/bin/pip install -e ."
echo "  4. systemctl enable --now tendersense.service"
echo "  5. Import dataset: .venv/bin/python -m scripts.import_dataset --in /tmp/dataset_export"
echo "     και bi compute: .venv/bin/python -c 'import asyncio; from backend.core.bi import sweep_bi_compute; asyncio.run(sweep_bi_compute())'"
