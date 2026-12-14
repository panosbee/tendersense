#!/bin/bash
for h in tendersense.gr www.tendersense.gr medresearch-ai.org neuroionm.eu myloop.top rxtrail.top; do
  printf '%-24s ' "$h"
  curl -sk --resolve "$h:443:127.0.0.1" -o /dev/null -w '%{http_code}\n' "https://$h/" || true
done
