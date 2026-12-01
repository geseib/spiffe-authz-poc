#!/usr/bin/env bash
# Fetch and build everything the local POC needs into ./bin.
# Needs: Linux x86_64, root, curl, Python 3.11+, Rust (stable, edition 2024),
# and PostgreSQL 16+ server binaries (e.g. apt install postgresql).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/deploy/versions.env"
mkdir -p "$ROOT/bin"
tmp=$(mktemp -d)

echo "==> SPIRE $SPIRE_VERSION"
curl -fsSL -o "$tmp/spire.tgz" \
  "https://github.com/spiffe/spire/releases/download/v${SPIRE_VERSION}/spire-${SPIRE_VERSION}-linux-amd64-musl.tar.gz"
echo "${SPIRE_SHA256}  $tmp/spire.tgz" | sha256sum -c -
tar xzf "$tmp/spire.tgz" -C "$tmp"
cp "$tmp/spire-${SPIRE_VERSION}/bin/spire-server" "$tmp/spire-${SPIRE_VERSION}/bin/spire-agent" "$ROOT/bin/"

echo "==> spiffe-helper $SPIFFE_HELPER_VERSION"
curl -fsSL -o "$tmp/helper.tgz" \
  "https://github.com/spiffe/spiffe-helper/releases/download/v${SPIFFE_HELPER_VERSION}/spiffe-helper_v${SPIFFE_HELPER_VERSION}_Linux-x86_64.tar.gz"
echo "${SPIFFE_HELPER_SHA256}  $tmp/helper.tgz" | sha256sum -c -
tar xzf "$tmp/helper.tgz" -C "$ROOT/bin" spiffe-helper

echo "==> SpiceDB $SPICEDB_VERSION"
curl -fsSL -o "$tmp/spicedb.tgz" \
  "https://github.com/authzed/spicedb/releases/download/v${SPICEDB_VERSION}/spicedb_${SPICEDB_VERSION}_linux_amd64.tar.gz"
echo "${SPICEDB_SHA256}  $tmp/spicedb.tgz" | sha256sum -c -
tar xzf "$tmp/spicedb.tgz" -C "$ROOT/bin" spicedb

echo "==> dogwood-pdp (Rust; first build takes a few minutes)"
(cd "$ROOT/dogwood-pdp" && cargo build --release)
cp "$ROOT/dogwood-pdp/target/release/dogwood-pdp" "$ROOT/bin/"

echo "==> Python libraries"
pip3 install -r "$ROOT/app/requirements.txt" 2>/dev/null \
  || pip3 install --break-system-packages -r "$ROOT/app/requirements.txt"

echo "done. Next: sudo local/up.sh && sudo local/e2e.sh"
