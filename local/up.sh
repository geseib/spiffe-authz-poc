#!/usr/bin/env bash
# Bring up the whole local POC: SPIRE (two federated trust domains),
# Postgres with SVID auth, the tool gateway and the web app.
set -euo pipefail
HERE="$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "run as root (it creates per-workload Unix users)"; exit 1; }
bash "$HERE/down.sh" >/dev/null 2>&1 || true
bash "$HERE/up-spire.sh"
bash "$HERE/up-postgres.sh"
bash "$HERE/up-spicedb.sh"
bash "$HERE/up-apps.sh"
