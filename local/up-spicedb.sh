#!/usr/bin/env bash
# Stage 2b: SpiceDB, the relationship store (who owns which account, which
# agents each owner has authorized). Runs as its own Unix user on loopback.
# Each caller gets its own preshared key, readable only by that workload.
source "$(dirname "$0")/lib.sh"

id "$AUTHZ_USER" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$AUTHZ_USER"
D="$RUN/spicedb"; mkdir -p "$D" "$RUN/logs"; chmod 711 "$D"
keys=()
for who in gateway:$GATEWAY_USER webapp:$WEBAPP_USER sts:$STS_USER admin:root; do
  name=${who%%:*}; owner=${who#*:}
  head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' >"$D/key.$name"
  chown "$owner" "$D/key.$name"; chmod 400 "$D/key.$name"
  keys+=("$(cat "$D/key.$name")")
done
# Quantization: with minimize_latency, SpiceDB answers from a snapshot rounded
# to this interval so it can reuse cached results. The production default is
# 5 s; the POC uses 10 s so the stale window is easy to see in the demo.
log "starting SpiceDB $("$BIN/spicedb" version 2>/dev/null | tail -1) as $AUTHZ_USER (in-memory datastore, quantization ${SPICEDB_QUANTIZATION})"
nohup "${LOCAL_ENV[@]}" runuser -u "$AUTHZ_USER" -- "$BIN/spicedb" serve \
  --grpc-preshared-key "$(IFS=,; echo "${keys[*]}")" \
  --grpc-addr 127.0.0.1:$SPICEDB_GRPC_PORT --http-enabled --http-addr 127.0.0.1:$SPICEDB_PORT \
  --metrics-addr 127.0.0.1:$SPICEDB_METRICS_PORT --telemetry-endpoint "" --skip-release-check \
  --datastore-engine memory --datastore-revision-quantization-interval "$SPICEDB_QUANTIZATION" \
  --log-format json --log-level warn >"$RUN/logs/spicedb.log" 2>&1 &
echo $! >"$RUN/spicedb.pid"
wait_for "SpiceDB" curl -s --noproxy '*' -o /dev/null "http://127.0.0.1:$SPICEDB_PORT/healthz"

log "loading the schema and starting relationships"
SPICEDB_URL="http://127.0.0.1:$SPICEDB_PORT" SPICEDB_KEY_FILE="$D/key.admin" PYTHONPATH="$POC_ROOT/app" python3 - \
  "$POC_ROOT/policies/spicedb/schema.zed" "$POC_ROOT/policies/spicedb/seed.json" "$D/seed-tokens" <<'PY'
import json, sys
from common.relations import SpiceDB
s = SpiceDB()
s.write_schema(open(sys.argv[1]).read())
last = {}
for rt, rid, rel, st, sid in json.load(open(sys.argv[2]))["relationships"]:
    last[rid] = s.write("TOUCH", (rt, rid), rel, (st, sid))
    print(f"    {rt}:{rid}#{rel}@{st}:{sid}", file=sys.stderr)
with open(sys.argv[3], "w") as f:
    for rid, tok in last.items():
        f.write(f"{rid} {tok}\n")
PY
# Save each account's latest ZedToken on its row, as the web app does after every change.
while read -r acct tok; do
  runuser -u "$PG_USER" -- psql -h "$RUN/pgsock" -p "$PG_PORT" -d bank -qc \
    "UPDATE accounts SET authz_token = '$tok' WHERE id = '$acct'"
done <"$D/seed-tokens"
log "saved each account's ZedToken on its row in Postgres"
