#!/usr/bin/env bash
# Stop every POC process and delete runtime state.
source "$(dirname "$0")/lib.sh"
set +e
for pidfile in $(find "$RUN" -name '*.pid' 2>/dev/null); do
  kill "$(cat "$pidfile")" 2>/dev/null
done
if [ -f "$RUN/pgdata/postmaster.pid" ]; then
  runuser -u "$PG_USER" -- "$PG_BIN/pg_ctl" -D "$RUN/pgdata" stop -m fast >/dev/null 2>&1
fi
sleep 1
rm -rf "$RUN"
echo "stopped and cleaned $RUN"
