#!/usr/bin/env bash
# End-to-end test of the local POC. Run after local/up.sh.
#   local/e2e.sh            # functional checks (~1 min, includes a 17 s signals outage)
#   local/e2e.sh --rotation # also wait for an SVID rotation and re-check (~6 min more)
source "$(dirname "$0")/lib.sh"
set +e
HERE="$(dirname "$0")"
pass=0; fail=0
ok()   { printf '  \033[32mPASS\033[0m %s\n' "$1"; pass=$((pass+1)); }
bad()  { printf '  \033[31mFAIL\033[0m %s\n' "$1"; fail=$((fail+1)); }
expect_out() { # expect_out <description> <grep -E pattern> <cmd...>
  local desc="$1" pat="$2"; shift 2
  out=$("$@" 2>&1)
  if grep -qE "$pat" <<<"$out"; then ok "$desc"; else bad "$desc"; echo "$out" | tail -3 | sed 's/^/       /'; fi
}
agent()    { bash "$HERE/agent.sh" "$@"; }
research() { AGENT=research bash "$HERE/agent.sh" "$@"; }
approve()  { bash "$HERE/approve.sh" "$@"; }
COOKIE=$(python3 "$POC_ROOT/app/tools/webapp_login.py" alice "http://127.0.0.1:$WEBAPP_PORT")
webapp_page() { curl -s -H "Cookie: $COOKIE" "http://127.0.0.1:$WEBAPP_PORT/"; }
IDP="http://127.0.0.1:$IDP_PORT"
PAY=(--for alice --account ACC-100 --payee "ACME Ltd" --amount 60000)

echo "1. Workload identity (SPIRE)"
expect_out "web app holds an SVID in aws.poc.internal" "spiffe://aws.poc.internal/ns/bank/sa/webapp" webapp_page
expect_out "a process with no registration entry gets no identity" "no identity issued|PermissionDenied|no SVID" \
  "${LOCAL_ENV[@]}" runuser -u nobody -- "$BIN/spire-agent" api fetch x509 -socketPath "$RUN/aws/agent.sock" -timeout 3s
expect_out "gateway refuses a TLS client with no SVID" "alert|handshake|certificate required|SSL" \
  bash -c "echo | openssl s_client -connect 127.0.0.1:$GATEWAY_PORT -tls1_3 -quiet 2>&1; curl -sk https://127.0.0.1:$GATEWAY_PORT/health 2>&1; echo"
expect_out "token service refuses a TLS client with no SVID" "alert|handshake|certificate required|SSL" \
  bash -c "echo | openssl s_client -connect 127.0.0.1:$STS_PORT -tls1_3 -quiet 2>&1; echo"

echo "2. Cross-cloud database access (aws SVID -> gcp Postgres)"
expect_out "web app logs into Postgres with its SVID, no password" "Logged in as</th><td><code>bank_webapp" webapp_page
expect_out "Postgres saw the SPIRE-issued client cert" "CN=webapp.aws.poc.internal" webapp_page
d="$RUN/svid/agent-direct"; mkdir -p "$d"; chown "$AGENT_USER" "$d"
"${LOCAL_ENV[@]}" runuser -u "$AGENT_USER" -- "$BIN/spire-agent" api fetch x509 -socketPath "$RUN/aws/agent.sock" -write "$d" >/dev/null 2>&1
expect_out "agent cannot reach Postgres directly, even with a valid SVID" "certificate authentication failed" \
  runuser -u "$AGENT_USER" -- psql "host=$PG_HOST hostaddr=127.0.0.1 port=$PG_PORT dbname=bank user=bank_gateway sslmode=verify-full sslcert=$d/svid.0.pem sslkey=$d/svid.0.key sslrootcert=$d/federated_bundle.0.0.pem" -c "select 1"
expect_out "password logins are rejected" "rejects connection|no pg_hba.conf entry|SSL" \
  bash -c "PGPASSWORD=x psql 'host=127.0.0.1 port=$PG_PORT dbname=bank user=bank_webapp sslmode=disable' -c 'select 1' 2>&1"

echo "3. Human sign-in (OIDC) and authorization (Cedar in the web app)"
expect_out "web app session came from the IdP (OIDC, password + MFA)" "signed in via OIDC \(pwd\+mfa\)" webapp_page
expect_out "IdP refuses an authorization request without PKCE" "PKCE with S256 is required" \
  curl -s "$IDP/authorize?response_type=code&client_id=bank-webapp&redirect_uri=http://127.0.0.1:$WEBAPP_PORT/callback&state=x"
expect_out "IdP refuses a code exchange with the wrong PKCE verifier" "PKCE verification failed" python3 - <<PY
import sys, json, urllib.request, urllib.parse
sys.path.insert(0, "$POC_ROOT/app")
from common.browser import Browser, idp_sign_in, pkce_pair
v, c = pkce_pair()
q = urllib.parse.urlencode({"response_type": "code", "client_id": "payments-agent-app", "redirect_uri": "http://127.0.0.1:8099/callback",
     "state": "s", "code_challenge": c, "code_challenge_method": "S256"})
back = idp_sign_in(Browser(), "$IDP/authorize?" + q, "alice")
code = urllib.parse.parse_qs(urllib.parse.urlparse(back).query)["code"][0]
req = urllib.request.Request("$IDP/token", data=urllib.parse.urlencode({"grant_type": "authorization_code", "code": code,
      "redirect_uri": "http://127.0.0.1:8099/callback", "client_id": "payments-agent-app", "code_verifier": "wrong-" + v}).encode())
try:
    urllib.request.urlopen(req)
except urllib.error.HTTPError as e:
    print(e.read().decode())
PY
expect_out "alice cannot approve a payment from her own account (no_self_approval)" '"status": 403' approve alice ACC-100 "ACME Ltd" 60000
expect_out "carol (rates approver) cannot approve an fx payment" '"status": 403' approve carol ACC-100 "ACME Ltd" 60000

echo "4. Delegation: token exchange and the gateway's gates"
expect_out "alice signs in and delegates to the agent (code flow + PKCE + MFA)" '"signedIn": "alice"' agent login --user alice
expect_out "a call with no usable token is refused (token gate)" '"by": "token"' agent GetBalance --for alice --account ACC-100 --token-file /dev/null
expect_out "agent for alice reads alice's balance" '"balance"' agent GetBalance --for alice --account ACC-100
expect_out "agent for alice cannot read carol's account (Cedar: owner)" "belongs to carol" agent GetBalance --for alice --account ACC-300
expect_out "payment with no approval is denied (Dogwood)" '"by": "dogwood"' agent SendPayment "${PAY[@]}"
expect_out "dana (fx approver) approves 60,000 to ACME Ltd" '"decision": "Allow"' approve dana ACC-100 "ACME Ltd" 60000
expect_out "approved payment goes through (balance, approval check, payment on one task token)" 'paymentId' agent task "${PAY[@]}"
expect_out "same token, 61,000: over the delegated maximum (Cedar)" "over the delegated maximum" \
  agent SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 61000 --reuse
expect_out "same token, another account: outside the task (task gate)" '"by": "task"' agent GetBalance --for alice --account ACC-200 --reuse
expect_out "copied token replayed by another workload: bound to a different certificate" "different certificate" bash "$HERE/steal.sh"
cp "$RUN/agents/payments/alice.access_token" "$RUN/agents/research/"; chown "$AGENT2_USER" "$RUN/agents/research/alice.access_token"
expect_out "research agent may not get a payment task token (token service)" "may not request 'payment'" \
  research SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 10
expect_out "dana approves 50,000 to Globex" '"decision": "Allow"' approve dana ACC-100 Globex 50000
expect_out "second payment breaks the 100,000/hour limit (Dogwood hourly_payment_limit)" 'hourly_payment_limit' \
  agent task --for alice --account ACC-100 --payee Globex --amount 50000

echo "5. Real-time facts: staleness, revocation, leavers"
approve dana ACC-100 Initech 5000 >/dev/null
bash "$HERE/signals.sh" pause >/dev/null; sleep 17
expect_out "signals link down 17 s: payment denied, facts over the 15 s budget (fail closed)" "over the 15 s budget" \
  agent task --for alice --account ACC-100 --payee Initech --amount 5000
expect_out "signals link down 17 s: reads still allowed (120 s budget)" '"balance"' agent GetBalance --for alice --account ACC-100 --reuse
bash "$HERE/signals.sh" resume >/dev/null; sleep 3
expect_out "link back: queued events drain and the payment goes through" 'paymentId' agent task --for alice --account ACC-100 --payee Initech --amount 5000
expect_out "IdP revokes alice's session (pushed as CAEP session-revoked)" '"revoked"' bash "$HERE/revoke.sh" alice
sleep 1
expect_out "revoked: the still-valid token is refused at the gateway (revoked_session)" "revoked_session" \
  agent CheckApproval --for alice --account ACC-100 --payee Initech --amount 5000 --reuse
expect_out "revoked: the token service refuses a new token" "not allowed new tokens" agent GetBalance --for alice --account ACC-100
agent login --user bob >/dev/null
expect_out "bob's agent works before HR changes" '"balance"' agent GetBalance --for bob --account ACC-200
bash "$HERE/hr.sh" leaver bob >/dev/null; sleep 1
expect_out "HR leaver: bob's still-valid token is refused (leaver)" '"leaver"' agent GetBalance --for bob --account ACC-200 --reuse
expect_out "HR leaver: no new tokens for bob" "status leaver" agent GetBalance --for bob --account ACC-200
bash "$HERE/hr.sh" rehire bob >/dev/null; sleep 1
expect_out "HR rehire: bob's agent works again" '"balance"' agent GetBalance --for bob --account ACC-200

echo "5b. Relationships in SpiceDB, with ZedTokens"
expect_out "bob's agent reads ACC-200 (SpiceDB: bob authorized it)" '"balance"' agent GetBalance --for bob --account ACC-200
bash "$HERE/delegation.sh" withdraw bob ACC-200 payments-agent >/dev/null
expect_out "withdrawn: the still-valid token is refused at once (ZedToken on the account)" 'agent_authorization_withdrawn' \
  agent GetBalance --for bob --account ACC-200 --reuse
expect_out "withdrawn: the token service refuses a new token" 'has not authorized' agent GetBalance --for bob --account ACC-200
expect_out "only the owner can change an account's agents" '"status": 403' bash "$HERE/delegation.sh" restore alice ACC-200 payments-agent
bash "$HERE/delegation.sh" restore bob ACC-200 payments-agent >/dev/null
expect_out "restored: bob's agent works again" '"balance"' agent GetBalance --for bob --account ACC-200
bash "$HERE/consistency.sh" naive >/dev/null
agent GetBalance --for bob --account ACC-200 --reuse >/dev/null
bash "$HERE/delegation.sh" withdraw bob ACC-200 payments-agent >/dev/null
naive_out=$(agent GetBalance --for bob --account ACC-200 --reuse)
expect_out "naive mode: the gateway asks SpiceDB for the fastest snapshot" '"consistency": "minimize_latency"' \
  bash -c "grep gate.relationships '$EVENTS/gateway.jsonl' | tail -1"
if grep -q '"balance"' <<<"$naive_out"; then echo "  note: naive mode served a stale allow right after the withdrawal (the new-enemy problem)"; fi
bash "$HERE/consistency.sh" safe >/dev/null
expect_out "safe mode: the same request is refused at once" 'agent_authorization_withdrawn' agent GetBalance --for bob --account ACC-200 --reuse
bash "$HERE/delegation.sh" restore bob ACC-200 payments-agent >/dev/null

echo "6. Evidence"
expect_out "decision log records gateway decisions" 'denied at cedar' cat "$RUN/logs/decisions.log"
expect_out "every step is in the event stream (one trace per task)" 'gate.cedar' cat "$EVENTS/gateway.jsonl"
expect_out "payments record the person, the agent and the task token" "alice.*payments-agent" \
  runuser -u "$PG_USER" -- psql -h "$RUN/pgsock" -p "$PG_PORT" -d bank -Atc "select on_behalf_of, requested_by, token_id from payments"

if [ "${1:-}" = "--rotation" ]; then
  echo "7. SVID rotation (10-minute SVIDs rotate at about half-life)"
  agent login --user alice >/dev/null
  agent GetBalance --for alice --account ACC-100 >/dev/null   # bind a task token to the current cert
  pg_serial() { echo | openssl s_client -starttls postgres -connect "127.0.0.1:$PG_PORT" 2>/dev/null | openssl x509 -noout -serial 2>/dev/null; }
  pg_before=$(pg_serial)
  before=$(webapp_page | grep -oE 'SVID serial</th><td><code>[0-9a-f]+' | grep -oE '[0-9a-f]+$')
  echo "     serial before: $before; waiting up to 7 minutes"
  for _ in $(seq 1 42); do
    sleep 10
    after=$(webapp_page | grep -oE 'SVID serial</th><td><code>[0-9a-f]+' | grep -oE '[0-9a-f]+$')
    [ -n "$after" ] && [ "$after" != "$before" ] && break
  done
  [ -n "$after" ] && [ "$after" != "$before" ] && ok "web app SVID rotated ($before -> $after) with no restart" || bad "no rotation observed"
  for _ in $(seq 1 24); do
    pg_after=$(pg_serial)
    [ -n "$pg_after" ] && [ "$pg_after" != "$pg_before" ] && break
    sleep 10
  done
  [ -n "$pg_after" ] && [ "$pg_after" != "$pg_before" ] && ok "Postgres reloaded its rotated server SVID (spiffe-helper SIGHUP)" || bad "Postgres still serves its old certificate ($pg_before)"
  expect_out "Postgres login still works after rotation" "Logged in as</th><td><code>bank_webapp" webapp_page
  expect_out "agent still works after rotation (re-exchanges if its token was bound to the old cert)" '"balance"' \
    agent GetBalance --for alice --account ACC-100 --reuse
fi

echo
echo "passed: $pass  failed: $fail"
[ "$fail" = 0 ]
