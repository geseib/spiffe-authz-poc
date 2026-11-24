#!/usr/bin/env bash
# Run the payments agent as its own Unix user (so it gets its own SVID).
#   local/agent.sh SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
source "$(dirname "$0")/lib.sh"
dir="$RUN/svid/agent"
mkdir -p "$dir"; chown "$AGENT_USER" "$dir"; chmod 700 "$dir"
exec "${LOCAL_ENV[@]}" runuser -u "$AGENT_USER" -- env \
  SPIFFE_AGENT_SOCKET="$RUN/aws/agent.sock" SVID_DIR="$dir" GATEWAY_PORT="$GATEWAY_PORT" \
  python3 "$RUN/app/app/agent.py" "$@"
