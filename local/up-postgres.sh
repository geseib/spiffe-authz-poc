#!/usr/bin/env bash
# Stage 2: Postgres in the "gcp" trust domain. TLS server cert, key and CA
# bundle all come from SPIRE via spiffe-helper; there are no passwords.
source "$(dirname "$0")/lib.sh"
export RUN

mkdir -p "$RUN/pg-certs" "$RUN/pgsock" "$RUN/pgdata"
chown "$PG_USER" "$RUN/pg-certs" "$RUN/pgsock" "$RUN/pgdata"
chmod 700 "$RUN/pgdata"
chmod 700 "$RUN/pg-certs"

render "$POC_ROOT/local/postgres/spiffe-helper.conf.tmpl" "$RUN/spiffe-helper.conf"

log "starting spiffe-helper as $PG_USER (fetches the Postgres SVID)"
nohup "${LOCAL_ENV[@]}" runuser -u "$PG_USER" -- "$BIN/spiffe-helper" -config "$RUN/spiffe-helper.conf" \
  >"$RUN/spiffe-helper.log" 2>&1 &
echo $! >"$RUN/spiffe-helper.pid"
wait_for "postgres SVID" test -s "$RUN/pg-certs/server.key"

log "initializing Postgres cluster"
runuser -u "$PG_USER" -- "$PG_BIN/initdb" -D "$RUN/pgdata" -E UTF8 --no-locale --auth-local=peer --auth-host=reject >/dev/null
cp "$POC_ROOT/local/postgres/pg_hba.conf" "$POC_ROOT/local/postgres/pg_ident.conf" "$RUN/pgdata/"
cat >>"$RUN/pgdata/postgresql.conf" <<EOF
listen_addresses = '127.0.0.1'
port = $PG_PORT
unix_socket_directories = '$RUN/pgsock'
ssl = on
ssl_cert_file = '$RUN/pg-certs/server.crt'
ssl_key_file = '$RUN/pg-certs/server.key'
ssl_ca_file = '$RUN/pg-certs/ca.crt'
ssl_min_protocol_version = 'TLSv1.3'
log_connections = on
EOF
chown "$PG_USER" "$RUN/pgdata/pg_hba.conf" "$RUN/pgdata/pg_ident.conf"

log "starting Postgres on 127.0.0.1:$PG_PORT"
runuser -u "$PG_USER" -- "$PG_BIN/pg_ctl" -D "$RUN/pgdata" -l "$RUN/pgdata/postgres.log" -w start >/dev/null
# Single-line pid file so spiffe-helper can SIGHUP Postgres on each rotation.
runuser -u "$PG_USER" -- sh -c "head -1 '$RUN/pgdata/postmaster.pid' > '$RUN/pgdata/postmaster.pid.only'"

PSQL=(runuser -u "$PG_USER" -- psql -h "$RUN/pgsock" -p "$PG_PORT" -v ON_ERROR_STOP=1 -q)
"${PSQL[@]}" -d postgres -c "CREATE DATABASE bank"
"${PSQL[@]}" -d postgres -f "$POC_ROOT/local/postgres/schema.sql"
log "Postgres is up; logins accepted only with SPIRE-issued client certs"
