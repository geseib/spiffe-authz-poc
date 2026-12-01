#!/usr/bin/env bash
# Stage 3: identity provider, signals hub, token service, tool gateway, web app.
# Each runs as its own Unix user, so the SPIRE agent can tell them apart and
# issue each its own SVID.
source "$(dirname "$0")/lib.sh"

# Workload users need read access to the code and policies.
APP_HOME="$RUN/app"
rm -rf "$APP_HOME"; mkdir -p "$APP_HOME/bin"
cp -r "$POC_ROOT/app" "$POC_ROOT/policies" "$APP_HOME/"
cp "$BIN/dogwood-pdp" "$APP_HOME/bin/"
chmod -R a+rX "$APP_HOME"

mkdir -p "$RUN/logs" "$RUN/svid" "$EVENTS" "$STATE" "$RUN/agents"
chmod 755 "$RUN/logs" "$RUN/svid" "$RUN/agents"
chmod 1777 "$EVENTS" "$STATE"      # each component appends to its own file
touch "$RUN/logs/decisions.log"
chown "$GATEWAY_USER" "$RUN/logs/decisions.log"
chmod 644 "$RUN/logs/decisions.log"

AWS="spiffe://$AWS_TD/ns"
RECEIVERS="gateway=$AWS/bank/sa/tool-gateway@$GATEWAY_PORT,sts=$AWS/iam/sa/token-service@$STS_PORT"

start_app() { # user name script
  local user="$1" name="$2" script="$3"
  mkdir -p "$RUN/svid/$name"; chown "$user" "$RUN/svid/$name"; chmod 700 "$RUN/svid/$name"
  log "starting $name as $user"
  nohup "${LOCAL_ENV[@]}" runuser -u "$user" -- env \
    COMPONENT="$name" TRUST_DOMAIN="$AWS_TD" \
    SPIFFE_AGENT_SOCKET="$RUN/aws/agent.sock" SVID_DIR="$RUN/svid/$name" \
    EVENTS_DIR="$EVENTS" STATE_DIR="$STATE" DECISION_LOG="$RUN/logs/decisions.log" \
    PG_HOST="$PG_HOST" PG_PORT="$PG_PORT" \
    GATEWAY_PORT="$GATEWAY_PORT" WEBAPP_PORT="$WEBAPP_PORT" STS_PORT="$STS_PORT" \
    SIGNALS_PORT="$SIGNALS_PORT" IDP_PORT="$IDP_PORT" IDP_ISSUER="http://127.0.0.1:$IDP_PORT" \
    SIGNALS_RECEIVERS="$RECEIVERS" SPICEDB_URL="http://127.0.0.1:$SPICEDB_PORT" SPICEDB_KEY_FILE="$RUN/spicedb/key.$name" ${EXTRA_ENV:-} \
    python3 "$APP_HOME/app/$script" >"$RUN/logs/$name.log" 2>&1 &
  echo $! >"$RUN/$name.pid"
}
up() { grep -q "$2" "$RUN/logs/$1.log" 2>/dev/null; }

start_app "$SIGNALS_USER" signals signals.py
wait_for "signals hub" up signals "signals hub"
start_app "$IDP_USER" idp idp.py
wait_for "identity provider" curl -sf "http://127.0.0.1:$IDP_PORT/health"
start_app "$STS_USER" sts sts.py
wait_for "token service" up sts "token service"
start_app "$GATEWAY_USER" gateway gateway.py
wait_for "gateway" up gateway "tool gateway"
start_app "$WEBAPP_USER" webapp webapp.py
wait_for "web app" curl -sf "http://127.0.0.1:$WEBAPP_PORT/health"

log "web app:  http://127.0.0.1:$WEBAPP_PORT    identity provider: http://127.0.0.1:$IDP_PORT"
log "mTLS only: gateway :$GATEWAY_PORT  token service :$STS_PORT  signals hub :$SIGNALS_PORT"
