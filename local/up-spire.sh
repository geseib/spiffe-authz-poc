#!/usr/bin/env bash
# Stage 1: two SPIRE trust domains ("aws" and "gcp"), federated with each other,
# each with one agent and the workload registration entries for the POC.
source "$(dirname "$0")/lib.sh"

mkdir -p "$RUN"
chmod 755 "$RUN"

ensure_user() {
  id "$1" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$1"
}
for u in "$WEBAPP_USER" "$AGENT_USER" "$AGENT2_USER" "$GATEWAY_USER" "$IDP_USER" "$STS_USER" "$SIGNALS_USER" "$HR_USER"; do ensure_user "$u"; done
id "$PG_USER" >/dev/null 2>&1 || useradd --system --create-home --shell /bin/bash "$PG_USER"

start_domain() { # name td server_port bundle_port health_port peer_td peer_bundle_port
  export NAME="$1" TD="$2" SERVER_PORT="$3" BUNDLE_PORT="$4" HEALTH_PORT="$5" PEER_TD="$6" PEER_BUNDLE_PORT="$7" RUN
  mkdir -p "$RUN/$NAME/server-data" "$RUN/$NAME/agent-data"
  chmod 755 "$RUN/$NAME"
  render "$POC_ROOT/local/spire/server.conf.tmpl" "$RUN/$NAME/server.conf"
  render "$POC_ROOT/local/spire/agent.conf.tmpl" "$RUN/$NAME/agent.conf"
  log "starting SPIRE server for $TD"
  nohup "$BIN/spire-server" run -config "$RUN/$NAME/server.conf" >"$RUN/$NAME/server.stdout" 2>&1 &
  echo $! >"$RUN/$NAME/server.pid"
}

start_domain aws "$AWS_TD" 8081 8443 8180 "$GCP_TD" 9443
start_domain gcp "$GCP_TD" 9081 9443 9180 "$AWS_TD" 8443

wait_for "aws server" server_cmd aws healthcheck
wait_for "gcp server" server_cmd gcp healthcheck

log "exchanging trust bundles (bootstrap for federation; refreshed automatically after this)"
server_cmd aws bundle show -format spiffe >"$RUN/aws/bundle.spiffe.json"
server_cmd gcp bundle show -format spiffe >"$RUN/gcp/bundle.spiffe.json"
server_cmd gcp bundle set -format spiffe -id "spiffe://$AWS_TD" -path "$RUN/aws/bundle.spiffe.json"
server_cmd aws bundle set -format spiffe -id "spiffe://$GCP_TD" -path "$RUN/gcp/bundle.spiffe.json"

start_agent() { # name td node_id
  local name="$1" td="$2" node="$3"
  server_cmd "$name" bundle show >"$RUN/$name/bootstrap-bundle.pem"
  local token
  token=$(server_cmd "$name" token generate -spiffeID "spiffe://$td/node/$node" -ttl 600 | awk '/Token:/{print $2}')
  log "starting SPIRE agent $node in $td"
  nohup "$BIN/spire-agent" run -config "$RUN/$name/agent.conf" -joinToken "$token" >"$RUN/$name/agent.stdout" 2>&1 &
  echo $! >"$RUN/$name/agent.pid"
  wait_for "$name agent" "$BIN/spire-agent" healthcheck -socketPath "$RUN/$name/agent.sock"
}
start_agent aws "$AWS_TD" aws-node-1
start_agent gcp "$GCP_TD" gcp-node-1

entry() { # domain parent_node spiffe_path uid dns federates_with
  local name="$1" td="$2" node="$3" path="$4" uid="$5" dns="$6" fed="$7"
  server_cmd "$name" entry create \
    -parentID "spiffe://$td/node/$node" \
    -spiffeID "spiffe://$td/$path" \
    -selector "unix:uid:$uid" \
    -dns "$dns" \
    -federatesWith "spiffe://$fed" >/dev/null
  log "registered spiffe://$td/$path (uid $uid)"
}

entry aws "$AWS_TD" aws-node-1 ns/bank/sa/webapp        "$(id -u "$WEBAPP_USER")"  "webapp.$AWS_TD"       "$GCP_TD"
entry aws "$AWS_TD" aws-node-1 ns/bank/sa/tool-gateway  "$(id -u "$GATEWAY_USER")" "tool-gateway.$AWS_TD" "$GCP_TD"
entry aws "$AWS_TD" aws-node-1 ns/bank/sa/payments-agent "$(id -u "$AGENT_USER")"  "payments-agent.$AWS_TD" "$GCP_TD"
entry aws "$AWS_TD" aws-node-1 ns/bank/sa/research-agent "$(id -u "$AGENT2_USER")" "research-agent.$AWS_TD" "$GCP_TD"
entry aws "$AWS_TD" aws-node-1 ns/iam/sa/idp           "$(id -u "$IDP_USER")"     "idp.$AWS_TD"          "$GCP_TD"
entry aws "$AWS_TD" aws-node-1 ns/iam/sa/token-service "$(id -u "$STS_USER")"     "token-service.$AWS_TD" "$GCP_TD"
entry aws "$AWS_TD" aws-node-1 ns/iam/sa/signals       "$(id -u "$SIGNALS_USER")" "signals.$AWS_TD"      "$GCP_TD"
entry aws "$AWS_TD" aws-node-1 ns/hr/sa/hr-feed        "$(id -u "$HR_USER")"      "hr-feed.$AWS_TD"      "$GCP_TD"
entry gcp "$GCP_TD" gcp-node-1 ns/data/sa/postgres      "$(id -u "$PG_USER")"      "$PG_HOST"             "$AWS_TD"

log "SPIRE is up: $AWS_TD <-> $GCP_TD federated"
