#!/usr/bin/env bash
# TenderSense — deploy κώδικα στον server (από το τοπικό μηχάνημα, Windows PowerShell → wsl/ssh ή από Linux)
# Χρήση: bash deploy/deploy_tendersense.sh
#   - Χρησιμοποιεί ssh alias "hetzner" (βλ. server.md)
#   - Ανεβάζει τον κώδικα ΣΕ ΠΡΟΣΩΡΙΝΟ φάκελο, κάνει pip install, και restart
#   - ΔΕΝ αγγίζει τίποτα άλλο στον server
set -euo pipefail

SERVER=hetzner
APP_DIR=/var/www/tendersense
STAGING=/tmp/tendersense_upload

echo "== Deploy TenderSense -> $SERVER =="

# 1. Πακέτο κώδικα (χωρίς secrets/storage)
TAR=/tmp/tendersense_code_$(date +%s).tar.gz
tar czf "$TAR" \
  --exclude='.git' --exclude='.venv' --exclude='__pycache__' \
  --exclude='*.pyc' --exclude='.env' --exclude='.env.production' \
  --exclude='storage' --exclude='.pytest_cache' --exclude='.ruff_cache' \
  backend/ frontend/ scripts/ data/ pyproject.toml README.md USER_GUIDE.md docker-compose.yml

# 2. Upload + εγκατάσταση
scp "$TAR" "$SERVER:/tmp/ts_code.tar.gz"
rm -f "$TAR"

ssh "$SERVER" bash -s <<REMOTE
set -euo pipefail
rm -rf $STAGING && mkdir -p $STAGING
tar xzf /tmp/ts_code.tar.gz -C $STAGING

# Backup του τρέχοντος κώδικα
if [ -d "$APP_DIR/backend" ]; then
  STAMP=\$(date +%Y%m%d_%H%M%S)
  mkdir -p "$APP_DIR/storage/backups"
  tar czf "$APP_DIR/storage/backups/code_predeploy_\$STAMP.tar.gz" -C "$APP_DIR" backend frontend scripts data pyproject.toml 2>/dev/null || true
fi

# Sync (χωρίς να σβήσουμε storage/.venv)
rsync -a --delete \
  --exclude='.venv' --exclude='storage' --exclude='.env' \
  $STAGING/ "$APP_DIR/"

cd "$APP_DIR"
.venv/bin/pip install -q -e . || echo "WARN: pip install issues"

# ΚΑΙ ΤΑ ΔΥΟ units: web (8300) + scheduler (8301). Το scheduler τρέχει τα
# jobs (crawls/scout/compliance refresh) — αν μείνει πίσω, εκτελεί ΠΑΛΙΟ κώδικα.
systemctl restart tendersense.service
systemctl restart tendersense-scheduler.service
sleep 6
systemctl is-active tendersense.service
systemctl is-active tendersense-scheduler.service
curl -s http://127.0.0.1:8300/api/health || true
echo
REMOTE

echo "== Deploy complete =="
