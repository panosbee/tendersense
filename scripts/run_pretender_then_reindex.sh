#!/usr/bin/env bash
# Πλήρης σειρά: περίμενε το τρέχον (limited) backfill → ΠΛΗΡΕΣ backfill
# pre-tender εγγράφων → reindex tenders. Σειριακά, χωρίς CPU contention.
cd /var/www/tendersense || exit 1
echo "[1/3] αναμονή για το τρέχον backfill…"
while pgrep -f "[b]ackfill_project_docs" >/dev/null 2>&1; do
  sleep 60
done
echo "[2/3] πλήρες backfill pre-tender εγγράφων…"
.venv/bin/python -m scripts.backfill_project_docs
echo "[3/3] reindex tenders (only-enriched)…"
exec .venv/bin/python -m scripts.reindex_tenders --status active --only-enriched
