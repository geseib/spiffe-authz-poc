#!/usr/bin/env bash
# Run an agent as its own Unix user (so it gets its own SVID).
#   local/agent.sh login --user alice
#   local/agent.sh task --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
#   AGENT=research local/agent.sh GetBalance --for alice --account ACC-100 --token-file stolen.token
source "$(dirname "$0")/lib.sh"
name="${AGENT:-payments}"
case "$name" in
  payments) user="$AGENT_USER" ;;
  research) user="$AGENT2_USER" ;;
  *) echo "AGENT must be payments or research" >&2; exit 1 ;;
esac
dir="$RUN/agents/$name"
mkdir -p "$dir"; chown "$user" "$dir"; chmod 700 "$dir"
exec "${LOCAL_ENV[@]}" runuser -u "$user" -- env \
  COMPONENT="${name}-agent" TRUST_DOMAIN="$AWS_TD" TRACE="${TRACE:-}" \
  SPIFFE_AGENT_SOCKET="$RUN/aws/agent.sock" SVID_DIR="$dir" EVENTS_DIR="$EVENTS" \
  GATEWAY_PORT="$GATEWAY_PORT" STS_PORT="$STS_PORT" IDP_ISSUER="http://127.0.0.1:$IDP_PORT" \
  python3 "$RUN/app/app/agent.py" "$@"
