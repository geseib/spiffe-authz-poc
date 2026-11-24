#!/usr/bin/env bash
# Configure one cloud VM for the POC. Called by the Terraform boot script.
# Reads /etc/spiffe-poc.env (NODE_ROLE=aws|gcp, PEER_IP, NODE_NAME, ...).
#
# NOTE: this cloud path was written alongside the tested local stack but has
# not been run in real AWS/GCP accounts yet. See README "Cloud deployment".
set -euxo pipefail
POC=/opt/spiffe-poc
set -a; source /etc/spiffe-poc.env; source "$POC/deploy/versions.env"; set +a

AWS_TD=aws.poc.internal
GCP_TD=gcp.poc.internal
export DEBIAN_FRONTEND=noninteractive

render() { python3 - "$1" "$2" <<'PY'
import os, string, sys
src, dst = sys.argv[1], sys.argv[2]
open(dst, "w").write(string.Template(open(src).read()).substitute(os.environ))
PY
}

# ---------------------------------------------------------------- binaries --
apt-get install -y python3-pip python3-venv
pip3 install --break-system-packages spiffe cedarpy "psycopg[binary]"

tmp=$(mktemp -d)
curl -fsSL -o "$tmp/spire.tgz" \
  "https://github.com/spiffe/spire/releases/download/v${SPIRE_VERSION}/spire-${SPIRE_VERSION}-linux-amd64-musl.tar.gz"
echo "${SPIRE_SHA256}  $tmp/spire.tgz" | sha256sum -c -
tar xzf "$tmp/spire.tgz" -C "$tmp"
install -m 755 "$tmp/spire-${SPIRE_VERSION}/bin/spire-server" "$tmp/spire-${SPIRE_VERSION}/bin/spire-agent" /usr/local/bin/

curl -fsSL -o "$tmp/helper.tgz" \
  "https://github.com/spiffe/spiffe-helper/releases/download/v${SPIFFE_HELPER_VERSION}/spiffe-helper_v${SPIFFE_HELPER_VERSION}_Linux-x86_64.tar.gz"
echo "${SPIFFE_HELPER_SHA256}  $tmp/helper.tgz" | sha256sum -c -
tar xzf "$tmp/helper.tgz" -C /usr/local/bin spiffe-helper

useradd --system --no-create-home --shell /usr/sbin/nologin spire || true
mkdir -p /var/lib/spire/server /var/lib/spire/agent /run/spire/server /run/spire/agent/public /etc/spire
chown -R spire:spire /var/lib/spire /run/spire
chmod 755 /run/spire/agent/public

# --------------------------------------------------------- role settings --
if [ "$NODE_ROLE" = aws ]; then
  export TD=$AWS_TD PEER_TD=$GCP_TD
  export SERVER_ATTESTOR='    NodeAttestor "aws_iid" {
        plugin_data {}
    }'
  export AGENT_ATTESTOR='    NodeAttestor "aws_iid" {
        plugin_data {}
    }'
  NODE_SELECTOR="aws_iid:tag:Name:${NODE_NAME}"
else
  export TD=$GCP_TD PEER_TD=$AWS_TD
  export SERVER_ATTESTOR="    NodeAttestor \"gcp_iit\" {
        plugin_data {
            projectid_allow_list = [\"${GCP_PROJECT}\"]
            use_instance_metadata = true
        }
    }"
  export AGENT_ATTESTOR='    NodeAttestor "gcp_iit" {
        plugin_data {}
    }'
  NODE_SELECTOR="gcp_iit:instance-name:${NODE_NAME}"
fi
export PEER_IP
render "$POC/deploy/spire/server.conf.tmpl" /etc/spire/server.conf
render "$POC/deploy/spire/agent.conf.tmpl" /etc/spire/agent.conf

cat > /etc/systemd/system/spire-server.service <<EOF
[Unit]
Description=SPIRE server ($TD)
After=network-online.target
[Service]
User=spire
RuntimeDirectory=spire/server
RuntimeDirectoryPreserve=yes
ExecStart=/usr/local/bin/spire-server run -config /etc/spire/server.conf
Restart=always
[Install]
WantedBy=multi-user.target
EOF

# The agent runs as root so the unix workload attestor can inspect callers.
cat > /etc/systemd/system/spire-agent.service <<EOF
[Unit]
Description=SPIRE agent ($TD)
After=spire-server.service
Requires=spire-server.service
[Service]
RuntimeDirectory=spire/agent/public
RuntimeDirectoryMode=0755
RuntimeDirectoryPreserve=yes
ExecStart=/usr/local/bin/spire-agent run -config /etc/spire/agent.conf
Restart=always
[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now spire-server
SRV=(/usr/local/bin/spire-server)
SOCK=(-socketPath /run/spire/server/api.sock)
for _ in $(seq 1 60); do "${SRV[@]}" healthcheck "${SOCK[@]}" && break; sleep 2; done
"${SRV[@]}" bundle show "${SOCK[@]}" > /var/lib/spire/agent/bootstrap-bundle.pem
systemctl enable --now spire-agent

# A node alias: any agent on this instance (proven by aws_iid / gcp_iit).
NODE_ID="spiffe://$TD/node/$NODE_NAME"
"${SRV[@]}" entry create "${SOCK[@]}" -node -spiffeID "$NODE_ID" -selector "$NODE_SELECTOR" || true

entry() { # spiffe_path unix_user dns
  "${SRV[@]}" entry create "${SOCK[@]}" -parentID "$NODE_ID" \
    -spiffeID "spiffe://$TD/$1" -selector "unix:uid:$(id -u "$2")" \
    -dns "$3" -federatesWith "spiffe://$PEER_TD" || true
}

# ---------------------------------------------------------------- aws node --
if [ "$NODE_ROLE" = aws ]; then
  for u in bank-webapp bank-gateway bank-agent; do
    useradd --system --no-create-home --shell /usr/sbin/nologin "$u" || true
  done
  entry ns/bank/sa/webapp         bank-webapp  "webapp.$TD"
  entry ns/bank/sa/tool-gateway   bank-gateway "tool-gateway.$TD"
  entry ns/bank/sa/payments-agent bank-agent   "payments-agent.$TD"

  # Build the Dogwood sidecar (Rust edition 2024).
  apt-get install -y build-essential pkg-config
  if ! command -v cargo; then
    curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal
  fi
  # shellcheck disable=SC1091
  source "$HOME/.cargo/env"
  (cd "$POC/dogwood-pdp" && cargo build --release)
  install -D -m 755 "$POC/dogwood-pdp/target/release/dogwood-pdp" "$POC/bin/dogwood-pdp"
  chmod -R a+rX "$POC"

  mkdir -p /var/log/spiffe-poc /var/lib/spiffe-poc
  touch /var/log/spiffe-poc/decisions.log
  chown bank-gateway /var/log/spiffe-poc/decisions.log
  chmod 644 /var/log/spiffe-poc/decisions.log

  app_unit() { # name user script extra_env
    install -d -o "$2" -m 700 "/var/lib/spiffe-poc/$1"
    cat > "/etc/systemd/system/poc-$1.service" <<EOF
[Unit]
Description=POC $1
After=spire-agent.service
[Service]
User=$2
Environment=SPIFFE_AGENT_SOCKET=/run/spire/agent/public/api.sock
Environment=SVID_DIR=/var/lib/spiffe-poc/$1
Environment=DECISION_LOG=/var/log/spiffe-poc/decisions.log
Environment=PG_HOSTADDR=$PG_HOSTADDR
Environment=PG_PORT=5432
$4
ExecStart=/usr/bin/python3 $POC/app/$3
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
EOF
  }
  app_unit gateway bank-gateway gateway.py ""
  app_unit webapp  bank-webapp  webapp.py  "Environment=WEBAPP_BIND=0.0.0.0"
  systemctl daemon-reload
  systemctl enable --now poc-gateway poc-webapp
fi

# ---------------------------------------------------------------- gcp node --
if [ "$NODE_ROLE" = gcp ]; then
  apt-get install -y postgresql
  PGV=$(ls /etc/postgresql | sort -V | tail -1)
  PGCONF=/etc/postgresql/$PGV/main
  PGDATA=/var/lib/postgresql/$PGV/main
  entry ns/data/sa/postgres postgres "postgres.$TD"

  install -d -o postgres -m 700 /var/lib/postgresql/spiffe-certs
  cat > /etc/spire/spiffe-helper.conf <<EOF
agent_address = "/run/spire/agent/public/api.sock"
cert_dir = "/var/lib/postgresql/spiffe-certs"
svid_file_name = "server.crt"
svid_key_file_name = "server.key"
svid_bundle_file_name = "ca.crt"
include_federated_domains = true
pid_file_name = "/run/postgresql/postmaster.pid.only"
renew_signal = "SIGHUP"
daemon_mode = true
EOF
  cat > /etc/systemd/system/spiffe-helper-postgres.service <<EOF
[Unit]
Description=spiffe-helper for Postgres TLS
After=spire-agent.service
Before=postgresql.service
[Service]
User=postgres
ExecStart=/usr/local/bin/spiffe-helper -config /etc/spire/spiffe-helper.conf
Restart=always
[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now spiffe-helper-postgres
  for _ in $(seq 1 60); do [ -s /var/lib/postgresql/spiffe-certs/server.key ] && break; sleep 2; done

  cat > "$PGCONF/conf.d/spiffe.conf" <<EOF
listen_addresses = '*'
port = 5432
ssl = on
ssl_cert_file = '/var/lib/postgresql/spiffe-certs/server.crt'
ssl_key_file = '/var/lib/postgresql/spiffe-certs/server.key'
ssl_ca_file = '/var/lib/postgresql/spiffe-certs/ca.crt'
ssl_min_protocol_version = 'TLSv1.3'
log_connections = on
EOF
  cat > "$PGCONF/pg_hba.conf" <<EOF
local   all   postgres                 peer
hostssl bank  all      ${PEER_IP}/32   cert map=spiffe
host    all   all      0.0.0.0/0       reject
host    all   all      ::/0            reject
EOF
  cp "$POC/local/postgres/pg_ident.conf" "$PGCONF/pg_ident.conf"
  chown postgres:postgres "$PGCONF/pg_hba.conf" "$PGCONF/pg_ident.conf"
  # spiffe-helper needs a single-line pid file to SIGHUP Postgres on rotation.
  mkdir -p "/etc/systemd/system/postgresql@$PGV-main.service.d"
  cat > "/etc/systemd/system/postgresql@$PGV-main.service.d/spiffe-pid.conf" <<EOF
[Service]
ExecStartPost=/bin/sh -c 'head -1 $PGDATA/postmaster.pid > /run/postgresql/postmaster.pid.only'
EOF
  systemctl daemon-reload
  systemctl restart postgresql
  sudo -u postgres psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE bank" || true
  sudo -u postgres psql -v ON_ERROR_STOP=1 -d postgres -f "$POC/local/postgres/schema.sql" || true
fi

echo "node $NODE_ROLE configured; run deploy/federate.sh from your laptop to link trust domains"
