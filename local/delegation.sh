#!/usr/bin/env bash
# The account owner withdraws or restores an agent's standing authorization.
# The web app writes the change to SpiceDB and keeps the returned ZedToken on
# the account row.
#   local/delegation.sh withdraw alice ACC-100 payments-agent
#   local/delegation.sh restore  alice ACC-100 payments-agent
source "$(dirname "$0")/lib.sh"
action="$1" user="$2" account="$3" agent="${4:-payments-agent}"
cookie=$(python3 "$POC_ROOT/app/tools/webapp_login.py" "$user" "http://127.0.0.1:$WEBAPP_PORT") || exit 1
hdr=$(curl -s -D - -o /dev/null -H "Cookie: $cookie" -H "X-Trace-Id: ${TRACE:-}" --data-urlencode "account=$account" \
  --data-urlencode "agent=$agent" --data-urlencode "action=$action" "http://127.0.0.1:$WEBAPP_PORT/delegation")
code=$(printf '%s' "$hdr" | awk 'NR==1{print $2}')
token=$(runuser -u "$PG_USER" -- psql -h "$RUN/pgsock" -p "$PG_PORT" -d bank -Atc "SELECT authz_token FROM accounts WHERE id = '$account'" 2>/dev/null)
if [ "$code" = 303 ]; then
  echo "{\"owner\": \"$user\", \"account\": \"$account\", \"agent\": \"$agent\", \"action\": \"$action\", \"zedtoken\": \"$token\"}"
else
  echo "{\"owner\": \"$user\", \"account\": \"$account\", \"agent\": \"$agent\", \"action\": \"$action\", \"status\": $code, \"why\": \"web app refused\"}"
fi
