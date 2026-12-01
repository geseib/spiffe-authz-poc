#!/usr/bin/env bash
# Shared settings for the local POC scripts.
set -euo pipefail

POC_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN="${RUN:-/tmp/spiffe-poc}"
BIN="$POC_ROOT/bin"
PG_BIN="${PG_BIN:-$(ls -d /usr/lib/postgresql/*/bin | sort -V | tail -1)}"

AWS_TD="aws.poc.internal"
GCP_TD="gcp.poc.internal"

# Unix users stand in for distinct workloads (the unix workload attestor keys on uid).
WEBAPP_USER="bank-webapp"
AGENT_USER="bank-agent"
GATEWAY_USER="bank-gateway"
AGENT2_USER="bank-agent2"      # a second, less trusted agent (research)
IDP_USER="bank-idp"
STS_USER="bank-sts"
SIGNALS_USER="bank-signals"
HR_USER="bank-hr"
AUTHZ_USER="bank-authz"   # runs SpiceDB
PG_USER="postgres"

PG_PORT=5433
PG_HOST="postgres.${GCP_TD}"
WEBAPP_PORT=8080
GATEWAY_PORT=8444
STS_PORT=8445
SIGNALS_PORT=8446
IDP_PORT=8090
CONSOLE_PORT=8088
SPICEDB_PORT=8447          # SpiceDB HTTP API (loopback)
SPICEDB_GRPC_PORT=50051
SPICEDB_METRICS_PORT=9091
SPICEDB_QUANTIZATION="${SPICEDB_QUANTIZATION:-10s}"
EVENTS="$RUN/events"   # one JSON-lines file per component (see app/common/events.py)
STATE="$RUN/state"     # live state snapshots for the console; signals.paused flag

# Local daemons only talk to loopback and Unix sockets. Some gRPC clients
# wrongly route even Unix-socket dials through HTTPS_PROXY, so run them
# without the outbound proxy variables (they never need the internet).
LOCAL_ENV=(env -u HTTPS_PROXY -u https_proxy -u HTTP_PROXY -u http_proxy)

log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }

render() { # render <template> <out> with the current environment
  python3 - "$1" "$2" <<'PY'
import os, string, sys
src, dst = sys.argv[1], sys.argv[2]
with open(src) as f:
    out = string.Template(f.read()).substitute(os.environ)
with open(dst, "w") as f:
    f.write(out)
PY
}

wait_for() { # wait_for <description> <command...>
  local what="$1"; shift
  for _ in $(seq 1 60); do
    if "$@" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  echo "timed out waiting for $what" >&2
  return 1
}

server_cmd() { # server_cmd <aws|gcp> <args...>
  local name="$1"; shift
  "$BIN/spire-server" "$@" -socketPath "$RUN/$name/server.sock"
}
