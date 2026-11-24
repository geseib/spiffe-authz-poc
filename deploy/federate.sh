#!/usr/bin/env bash
# One-time bootstrap of SPIFFE federation between the two clouds.
# After this, each SPIRE server refreshes the other's bundle on its own from
# the https_spiffe bundle endpoint.
#   deploy/federate.sh ubuntu@<aws_app_ip> ubuntu@<gcp_db_ip>
set -euo pipefail
AWS_HOST="$1"; GCP_HOST="$2"
SRV="sudo /usr/local/bin/spire-server"
SOCK="-socketPath /run/spire/server/api.sock"

aws_bundle=$(ssh "$AWS_HOST" "$SRV bundle show -format spiffe $SOCK")
gcp_bundle=$(ssh "$GCP_HOST" "$SRV bundle show -format spiffe $SOCK")

echo "$aws_bundle" | ssh "$GCP_HOST" "$SRV bundle set -format spiffe -id spiffe://aws.poc.internal -path /dev/stdin $SOCK"
echo "$gcp_bundle" | ssh "$AWS_HOST" "$SRV bundle set -format spiffe -id spiffe://gcp.poc.internal -path /dev/stdin $SOCK"
echo "federated aws.poc.internal <-> gcp.poc.internal"
echo "workloads pick up the foreign bundle within ~30s; spiffe-helper then reloads Postgres"
