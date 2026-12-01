#!/usr/bin/env bash
# An approver signs into the web app (OIDC through the IdP) and approves a payment.
#   local/approve.sh dana ACC-100 "ACME Ltd" 60000
source "$(dirname "$0")/lib.sh"
cookie=$(python3 "$POC_ROOT/app/tools/webapp_login.py" "$1" "http://127.0.0.1:$WEBAPP_PORT") || exit 1
code=$(curl -s -o /dev/null -w '%{http_code}' -H "Cookie: $cookie" -H "X-Trace-Id: ${TRACE:-}" --data-urlencode "account=$2" \
  --data-urlencode "payee=$3" --data-urlencode "amount=$4" "http://127.0.0.1:$WEBAPP_PORT/approve")
if [ "$code" = 303 ]; then
  echo "{\"approver\": \"$1\", \"decision\": \"Allow\", \"output\": \"$1 approved $4 from $2 to $3\"}"
else
  echo "{\"approver\": \"$1\", \"decision\": \"Deny\", \"status\": $code, \"by\": \"cedar\", \"why\": \"web app refused the approval\"}"
fi
