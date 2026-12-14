#!/bin/bash
# ============================================================
# unban.sh — Άρση ban για μια IP σε ΟΛΑ τα jails (άμεσα).
# Χρήση:  bash /var/www/tendersense/scripts/unban.sh 80.245.166.10
# ============================================================
IP="$1"
if [ -z "$IP" ]; then
  echo "Χρήση: bash unban.sh <IP>"
  echo ""
  echo "=== Τρέχοντα bans ==="
  for j in $(fail2ban-client status 2>/dev/null | grep -oP 'Jail list:\s*\K.*' | tr -d ' ' | tr ',' ' '); do
    echo "── $j"
    fail2ban-client status "$j" 2>/dev/null | grep "Banned IP list"
  done
  exit 0
fi

echo "=== Άρση ban για $IP ==="
for j in $(fail2ban-client status 2>/dev/null | grep -oP 'Jail list:\s*\K.*' | tr -d ' ' | tr ',' ' '); do
  RESULT=$(fail2ban-client set "$j" unbanip "$IP" 2>&1)
  echo "  $j: $RESULT"
done

# Πρόσθεσε προσωρινά στο ignoreip για να μην ξαναμπεί (30' λύση — μόνιμη = edit jail)
echo ""
echo "=== iptables check ==="
iptables -L -n 2>/dev/null | grep -c "$IP" || echo "0 (καθαρό)"
echo ""
echo "ΤΩΡΑ έχει πρόσβαση. Για ΜΟΝΙΜΗ εξαίρεση: πρόσθεσε την IP στο ignoreip του"
echo "/etc/fail2ban/jail.d/tendersense-nginx.local και: fail2ban-client reload"
