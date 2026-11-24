#!/usr/bin/env bash
# End-to-end test of the local POC. Run after local/up.sh.
#   local/e2e.sh            # functional checks (~20 s)
#   local/e2e.sh --rotation # also wait for an SVID rotation and re-check (~6 min)
source "$(dirname "$0")/lib.sh"
set +e
HERE="$(dirname "$0")"
pass=0; fail=0
ok()   { printf '  \033[32mPASS\033[0m %s\n' "$1"; pass=$((pass+1)); }
bad()  { printf '  \033[31mFAIL\033[0m %s\n' "$1"; fail=$((fail+1)); }
expect() { # expect <description> <wanted exit code> <cmd...>
  local desc="$1" want="$2"; shift 2
  out=$("$@" 2>&1); got=$?
  if [ "$got" = "$want" ]; then ok "$desc"; else bad "$desc (exit $got, wanted $want)"; echo "$out" | tail -3 | sed 's/^/       /'; fi
}
expect_out() { # expect_out <description> <grep pattern> <cmd...>
  local desc="$1" pat="$2"; shift 2
  out=$("$@" 2>&1)
  if echo "$out" | grep -qE "$pat"; then ok "$desc"; else bad "$desc"; echo "$out" | tail -3 | sed 's/^/       /'; fi
}
agent() { bash "$HERE/agent.sh" "$@"; }
approve() { # approve <user> <account> <payee> <amount> -> prints HTTP status
  curl -s -o /dev/null -w '%{http_code}' -H "Cookie: user=$1" \
    --data-urlencode "account=$2" --data-urlencode "payee=$3" --data-urlencode "amount=$4" \
    "http://127.0.0.1:$WEBAPP_PORT/approve"
}
webapp_page() { curl -s -H "Cookie: user=$1" "http://127.0.0.1:$WEBAPP_PORT/"; }

echo "1. Workload identity (SPIRE)"
expect_out "web app holds an SVID in aws.poc.internal" "spiffe://aws.poc.internal/ns/bank/sa/webapp" webapp_page alice
expect_out "a process with no registration entry gets no identity" "no identity issued|PermissionDenied|no SVID" \
  "${LOCAL_ENV[@]}" runuser -u nobody -- "$BIN/spire-agent" api fetch x509 -socketPath "$RUN/aws/agent.sock" -timeout 3s
expect_out "gateway refuses a TLS client with no SVID" "alert|handshake|certificate required|SSL" \
  bash -c "echo | openssl s_client -connect 127.0.0.1:$GATEWAY_PORT -tls1_3 -quiet 2>&1; curl -sk https://127.0.0.1:$GATEWAY_PORT/health 2>&1; echo"

echo "2. Cross-cloud database access (aws SVID -> gcp Postgres)"
expect_out "web app logs into Postgres with its SVID, no password" "Logged in as</th><td><code>bank_webapp" webapp_page alice
expect_out "Postgres saw the SPIRE-issued client cert" "CN=webapp.aws.poc.internal" webapp_page alice
d="$RUN/svid/agent-direct"; mkdir -p "$d"; chown "$AGENT_USER" "$d"
"${LOCAL_ENV[@]}" runuser -u "$AGENT_USER" -- "$BIN/spire-agent" api fetch x509 -socketPath "$RUN/aws/agent.sock" -write "$d" >/dev/null 2>&1
expect_out "agent cannot reach Postgres directly, even with a valid SVID" "certificate authentication failed" \
  runuser -u "$AGENT_USER" -- psql "host=$PG_HOST hostaddr=127.0.0.1 port=$PG_PORT dbname=bank user=bank_gateway sslmode=verify-full sslcert=$d/svid.0.pem sslkey=$d/svid.0.key sslrootcert=$d/federated_bundle.0.0.pem" -c "select 1"
expect_out "password logins are rejected" "rejects connection|no pg_hba.conf entry|SSL" \
  bash -c "PGPASSWORD=x psql 'host=127.0.0.1 port=$PG_PORT dbname=bank user=bank_webapp sslmode=disable' -c 'select 1' 2>&1"

echo "3. Human authorization (Cedar in the web app)"
expect_out "alice (fx) cannot see the rates desk account" "ACC-100.*ACC-200|1 account\(s\) hidden" webapp_page alice
[ "$(approve alice ACC-100 'ACME Ltd' 60000)" = 403 ] && ok "alice cannot approve a payment from her own account (no_self_approval)" || bad "alice self-approval should be 403"
[ "$(approve carol ACC-100 'ACME Ltd' 60000)" = 403 ] && ok "carol (rates approver) cannot approve an fx payment" || bad "carol cross-desk approval should be 403"

echo "4. Agent authorization (gateway: Cedar, then Dogwood)"
expect "agent for alice reads alice's balance" 0 agent GetBalance --for alice --account ACC-100
expect_out "agent for alice cannot touch carol's account (Cedar)" '"by": "cedar"' agent GetBalance --for alice --account ACC-300
expect_out "payment with no approval is denied (Dogwood)" '"by": "dogwood"' agent SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
[ "$(approve dana ACC-100 'ACME Ltd' 60000)" = 303 ] && ok "dana (fx approver) approves 60,000 to ACME Ltd" || bad "dana approval should succeed"
expect_out "agent sees the approval" '"approved": true' agent CheckApproval --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
expect_out "approved payment goes through (payment_requires_recent_approval)" 'paymentId' agent SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
expect_out "a different amount than approved is denied" '"by": "dogwood"' agent SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 61000
[ "$(approve dana ACC-100 'Globex' 50000)" = 303 ] && ok "dana approves 50,000 to Globex" || bad "second approval should succeed"
agent CheckApproval --for alice --account ACC-100 --payee Globex --amount 50000 >/dev/null 2>&1
expect_out "second payment breaks the 100,000/hour limit (hourly_payment_limit)" 'hourly_payment_limit' agent SendPayment --for alice --account ACC-100 --payee Globex --amount 50000
expect_out "decision log records every gateway decision" 'denied by Dogwood' cat "$RUN/logs/decisions.log"

if [ "${1:-}" = "--rotation" ]; then
  echo "5. SVID rotation (10-minute SVIDs rotate at about half-life)"
  pg_serial() { echo | openssl s_client -starttls postgres -connect "127.0.0.1:$PG_PORT" 2>/dev/null | openssl x509 -noout -serial 2>/dev/null; }
  pg_before=$(pg_serial)
  before=$(webapp_page alice | grep -oE 'SVID serial</th><td><code>[0-9a-f]+' | grep -oE '[0-9a-f]+$')
  echo "     serial before: $before; waiting up to 7 minutes"
  for _ in $(seq 1 42); do
    sleep 10
    after=$(webapp_page alice | grep -oE 'SVID serial</th><td><code>[0-9a-f]+' | grep -oE '[0-9a-f]+$')
    [ -n "$after" ] && [ "$after" != "$before" ] && break
  done
  [ -n "$after" ] && [ "$after" != "$before" ] && ok "web app SVID rotated ($before -> $after) with no restart" || bad "no rotation observed"
  # Postgres's SVID was issued at a slightly different moment, so give it time.
  for _ in $(seq 1 24); do
    pg_after=$(pg_serial)
    [ -n "$pg_after" ] && [ "$pg_after" != "$pg_before" ] && break
    sleep 10
  done
  [ -n "$pg_after" ] && [ "$pg_after" != "$pg_before" ] && ok "Postgres reloaded its rotated server SVID (spiffe-helper SIGHUP)" || bad "Postgres still serves its old certificate ($pg_before)"
  expect_out "Postgres login still works after rotation" "Logged in as</th><td><code>bank_webapp" webapp_page alice
  expect "agent still works after rotation" 0 agent GetBalance --for alice --account ACC-100
fi

echo
echo "passed: $pass  failed: $fail"
[ "$fail" = 0 ]
