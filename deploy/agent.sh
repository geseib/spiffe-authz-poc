#!/usr/bin/env bash
# Run the payments agent on the AWS VM as its own Unix user.
#   sudo /opt/spiffe-poc/deploy/agent.sh SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
set -euo pipefail
dir=/var/lib/spiffe-poc/agent
install -d -o bank-agent -m 700 "$dir"
exec runuser -u bank-agent -- env \
  SPIFFE_AGENT_SOCKET=/run/spire/agent/public/api.sock SVID_DIR="$dir" \
  python3 /opt/spiffe-poc/app/agent.py "$@"
