#!/usr/bin/env bash
# Stage 3: the tool gateway and the web app, each as its own Unix user so the
# SPIRE agent can tell them apart and issue each its own SVID.
source "$(dirname "$0")/lib.sh"

# Workload users need read access to the code and policies.
APP_HOME="$RUN/app"
rm -rf "$APP_HOME"; mkdir -p "$APP_HOME/bin"
cp -r "$POC_ROOT/app" "$POC_ROOT/policies" "$APP_HOME/"
cp "$BIN/dogwood-pdp" "$APP_HOME/bin/"
chmod -R a+rX "$APP_HOME"

mkdir -p "$RUN/logs" "$RUN/svid"
chmod 755 "$RUN/logs" "$RUN/svid"
touch "$RUN/logs/decisions.log"
chown "$GATEWAY_USER" "$RUN/logs/decisions.log"
chmod 644 "$RUN/logs/decisions.log"

start_app() { # user name script port_var port
  local user="$1" name="$2" script="$3"
  mkdir -p "$RUN/svid/$name"; chown "$user" "$RUN/svid/$name"; chmod 700 "$RUN/svid/$name"
  log "starting $name as $user"
  nohup "${LOCAL_ENV[@]}" runuser -u "$user" -- env \
    SPIFFE_AGENT_SOCKET="$RUN/aws/agent.sock" \
    SVID_DIR="$RUN/svid/$name" \
    DECISION_LOG="$RUN/logs/decisions.log" \
    PG_HOST="$PG_HOST" PG_PORT="$PG_PORT" \
    GATEWAY_PORT="$GATEWAY_PORT" WEBAPP_PORT="$WEBAPP_PORT" \
    python3 "$APP_HOME/app/$script" >"$RUN/logs/$name.log" 2>&1 &
  echo $! >"$RUN/$name.pid"
}

start_app "$GATEWAY_USER" gateway gateway.py
start_app "$WEBAPP_USER"  webapp  webapp.py

wait_for "web app" curl -sf "http://127.0.0.1:$WEBAPP_PORT/health"
wait_for "gateway" bash -c "grep -q 'tool gateway' '$RUN/logs/gateway.log'"
log "web app: http://127.0.0.1:$WEBAPP_PORT   tool gateway: https://127.0.0.1:$GATEWAY_PORT (mTLS)"
