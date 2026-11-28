#!/usr/bin/env bash
# Story mode: walk an audience through the POC one step at a time.
# Each step says what is about to happen, runs it, then prints exactly the
# events that step produced (one trace id per step).
#   local/demo.sh          # press Enter between steps
#   local/demo.sh --auto   # no pauses (for recordings)
source "$(dirname "$0")/lib.sh"
set +e
HERE="$(dirname "$0")"
AUTO=0; [ "${1:-}" = "--auto" ] && AUTO=1
B=$'\033[1m'; D=$'\033[90m'; C=$'\033[36m'; R=$'\033[0m'
n=0

pause() { if [ "$AUTO" = 1 ]; then sleep 1; else read -r -p "${D}  press Enter for the next step…${R}" _; fi; }
step() { # step "title" "what the audience should watch for" command...
  local title="$1" watch="$2"; shift 2
  n=$((n+1))
  export TRACE=$(head -c4 /dev/urandom | od -An -tx1 | tr -d ' \n')
  printf '\n%s━━ %d. %s %s\n' "$C$B" "$n" "$title" "$R"
  printf '%s   watch for: %s%s\n\n' "$D" "$watch" "$R"
  "$@" >/tmp/demo-step.out 2>&1
  sleep 0.8
  env RUN="$RUN" python3 "$POC_ROOT/app/tools/logtail.py" --trace "$TRACE" --once
  pause
}

printf '%sSPIFFE/SPIRE + OIDC + token exchange + Cedar + Dogwood + CAEP: one agent, one payment%s\n' "$B" "$R"
printf '%sOpen the live console too: http://127.0.0.1:%s%s\n' "$D" "$CONSOLE_PORT" "$R"
echo; echo "${B}Workload identities registered in SPIRE (no passwords or API keys anywhere):${R}"
server_cmd aws entry show 2>/dev/null | awk '/SPIFFE ID/{print "  " $4}'
server_cmd gcp entry show 2>/dev/null | awk '/SPIFFE ID/{print "  " $4}'
pause

step "Alice signs in and delegates to the payments agent" \
  "PKCE on the code flow, MFA push, a 60-minute token the agent will never send to a tool" \
  bash "$HERE/agent.sh" login --user alice
step "Dana, an fx approver, approves 60,000 from Alice's account to ACME Ltd" \
  "Dana signs into the web app through the IdP; Cedar checks desk and separation of duties" \
  bash "$HERE/approve.sh" dana ACC-100 "ACME Ltd" 60000
step "The agent pays ACME Ltd for Alice" \
  "token exchange (Alice's token + the agent's JWT-SVID → a 5-minute token bound to its certificate), then six gates and Postgres" \
  bash "$HERE/agent.sh" task --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
step "The agent tries 61,000 with the same token" \
  "Cedar: amount over the delegated maximum" \
  bash "$HERE/agent.sh" SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 61000 --reuse
step "The agent tries Bob's account with Alice's token" \
  "the task gate: the token was issued for ACC-100 only" \
  bash "$HERE/agent.sh" GetBalance --for alice --account ACC-200 --reuse
step "Someone copies the token to another workload, which replays it" \
  "the token is bound to the payments agent's certificate (cnf), so the copy is useless" \
  bash "$HERE/steal.sh"
step "Dana approves a second, small payment (5,000 to Initech)" "" \
  bash "$HERE/approve.sh" dana ACC-100 Initech 5000
step "The link to the signals hub goes down for 17 seconds" \
  "facts age past the 15 s payment budget: reads still work, the payment is denied (fail closed)" \
  bash -c "bash '$HERE/signals.sh' pause; sleep 17; bash '$HERE/agent.sh' task --for alice --account ACC-100 --payee Initech --amount 5000"
step "The link comes back" \
  "queued events drain in order; the same payment now goes through" \
  bash -c "bash '$HERE/signals.sh' resume; sleep 3; bash '$HERE/agent.sh' task --for alice --account ACC-100 --payee Initech --amount 5000"
step "Security revokes Alice's session at the IdP" \
  "CAEP session-revoked, pushed as a signed event to the token service and the gateway in about a second" \
  bash "$HERE/revoke.sh" alice
step "The agent reuses its token, which is still valid for minutes" \
  "denied anyway: the gateway's facts say the session is revoked" \
  bash "$HERE/agent.sh" CheckApproval --for alice --account ACC-100 --payee Initech --amount 5000 --reuse
step "The agent asks for a fresh token" \
  "refused at the issuer: revoke at the token service first" \
  bash "$HERE/agent.sh" GetBalance --for alice --account ACC-100

echo; echo "${B}Decision log (gateway):${R}"
env RUN="$RUN" python3 "$POC_ROOT/app/tools/decisions.py" 12
echo; echo "${D}Explore further: local/logs.sh -v (details), the console's buttons, local/hr.sh leaver bob${R}"
