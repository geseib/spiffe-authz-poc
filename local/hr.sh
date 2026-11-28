#!/usr/bin/env bash
# HR feed: report a leaver (or rehire) to the signals hub, as the HR workload.
#   local/hr.sh leaver alice | local/hr.sh rehire alice
source "$(dirname "$0")/lib.sh"
d="$RUN/svid/hr"; mkdir -p "$d"; chown "$HR_USER" "$d"; chmod 700 "$d"
exec "${LOCAL_ENV[@]}" runuser -u "$HR_USER" -- env COMPONENT=hr TRUST_DOMAIN="$AWS_TD" TRACE="${TRACE:-}" \
  SPIFFE_AGENT_SOCKET="$RUN/aws/agent.sock" SVID_DIR="$d" EVENTS_DIR="$EVENTS" SIGNALS_PORT="$SIGNALS_PORT" \
  python3 "$RUN/app/app/hr.py" "$@"
