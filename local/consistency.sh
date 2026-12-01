#!/usr/bin/env bash
# Demo switch for how fresh the gateway asks SpiceDB to be.
#   local/consistency.sh naive   every check uses minimize_latency (fast, can be stale)
#   local/consistency.sh safe    reads use the account's ZedToken; payments use fully consistent (default)
source "$(dirname "$0")/lib.sh"
case "${1:-}" in
  naive) touch "$STATE/authz.naive"; chmod 644 "$STATE/authz.naive"; echo '{"gateway": "naive: minimize_latency for every check"}' ;;
  safe)  rm -f "$STATE/authz.naive"; echo '{"gateway": "safe: at_least_as_fresh(ZedToken) for reads, fully_consistent for payments"}' ;;
  *) echo "usage: $0 naive|safe" >&2; exit 2 ;;
esac
