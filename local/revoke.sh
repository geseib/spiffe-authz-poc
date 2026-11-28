#!/usr/bin/env bash
# Revoke every IdP session for a user (the IdP pushes CAEP session-revoked).
#   local/revoke.sh alice
source "$(dirname "$0")/lib.sh"
curl -s -H "Accept: application/json" --data-urlencode "user=$1" --data-urlencode "trace=${TRACE:-}" \
  --data-urlencode "reason=${2:-suspicious activity}" "http://127.0.0.1:$IDP_PORT/admin/revoke"; echo
