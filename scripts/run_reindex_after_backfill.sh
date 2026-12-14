#!/usr/bin/env bash
# Περιμένει να ολοκληρωθεί το backfill_project_docs και μετά τρέχει το
# reindex των tenders (--only-enriched). Έτσι δεν συγκρούονται δύο βαριά
# embedding jobs στα ίδια cores.
cd /var/www/tendersense || exit 1
while pgrep -f "[b]ackfill_project_docs" >/dev/null 2>&1; do
  sleep 60
done
exec .venv/bin/python -m scripts.reindex_tenders --status active --only-enriched
