#!/usr/bin/env bash
# Start the live console (http://127.0.0.1:8088). Runs as root because its
# scenario buttons call the local/*.sh scripts; it binds to loopback only.
source "$(dirname "$0")/lib.sh"
[ -f "$RUN/console.pid" ] && kill "$(cat "$RUN/console.pid")" 2>/dev/null
nohup env RUN="$RUN" POC_ROOT="$POC_ROOT" CONSOLE_PORT="$CONSOLE_PORT" python3 "$POC_ROOT/app/console.py" \
  >"$RUN/logs/console.log" 2>&1 &
echo $! >"$RUN/console.pid"
wait_for "console" curl -sf "http://127.0.0.1:$CONSOLE_PORT/state"
log "live console: http://127.0.0.1:$CONSOLE_PORT"
