#!/usr/bin/env bash
# Story mode, in six parts. Each part:
#   1. says what is about to happen and why it matters,
#   2. runs its steps one at a time, printing exactly the events each step produced,
#   3. reviews the key steps, quoting the real log line behind each one.
#   local/demo.sh            # press Enter between steps
#   local/demo.sh --auto     # no pauses (for recordings)
#   local/demo.sh --part 5   # just one part (run the earlier parts once first)
source "$(dirname "$0")/lib.sh"
set +e
HERE="$(dirname "$0")"
AUTO=0; ONLY=""
while [ $# -gt 0 ]; do case "$1" in --auto) AUTO=1 ;; --part) ONLY="$2"; shift ;; esac; shift; done
B=$'\033[1m'; D=$'\033[90m'; C=$'\033[36m'; Y=$'\033[33m'; R=$'\033[0m'
NUM=(⓪ ① ② ③ ④ ⑤ ⑥ ⑦ ⑧ ⑨)
n=0; part=0; declare -A TR

pause() { if [ "$AUTO" = 1 ]; then sleep 1; else read -r -p "${D}  press Enter to continue…${R}" _; fi; }
skip() { [ -n "$ONLY" ] && [ "$ONLY" != "$part" ]; }

begin() { # begin "title" "what is about to happen" ["what is about to happen", ...]
  part=$((part+1)); n=0; skip && return
  printf '\n%s╔══ Part %d: %s %s\n' "$B$C" "$part" "$1" "$R"; shift
  printf '%s║ What is about to happen%s\n' "$C" "$R"
  for line in "$@"; do printf '%s║%s   %s\n' "$C" "$R" "$line"; done
  pause
}

step() { # step key "title" "what to watch for" command...
  local key="$1" title="$2" watch="$3"; shift 3
  skip && return
  n=$((n+1))
  export TRACE=$(head -c4 /dev/urandom | od -An -tx1 | tr -d ' \n')
  TR[$key]=$TRACE
  printf '\n%s── %d.%d %s %s\n' "$B" "$part" "$n" "$title" "$R"
  [ -n "$watch" ] && printf '%s   watch for: %s%s\n\n' "$D" "$watch" "$R"
  "$@" >/tmp/demo-step.out 2>&1
  sleep 0.8
  env RUN="$RUN" python3 "$POC_ROOT/app/tools/logtail.py" --trace "$TRACE" --once
  pause
}

review() { # review "callout:key:kind[:contains]|what it shows" ... -- "takeaway"
  skip && return
  printf '\n%s╠══ Review of part %d%s\n' "$B$Y" "$part" "$R"
  local i=0
  while [ $# -gt 0 ] && [ "$1" != "--" ]; do
    i=$((i+1))
    local spec="${1%%|*}" text="${1#*|}"
    IFS=: read -r key kind has <<<"$spec"
    printf '%s║%s %s %s\n' "$Y" "$R" "${NUM[$i]}" "$text"
    if [ -n "${TR[$key]:-}" ]; then
      printf '%s║     ↳ %s%s\n' "$Y$D" "$(env RUN="$RUN" python3 "$POC_ROOT/app/tools/callout.py" --trace "${TR[$key]}" --kind "$kind" --has "${has:-}")" "$R"
    fi
    shift
  done
  [ "$1" = "--" ] && shift
  for line in "$@"; do printf '%s║ %s%s\n' "$Y$B" "$line" "$R"; done
  pause
}

printf '%sOne AI agent, one payment, every control on the way. Six parts, about 15 minutes.%s\n' "$B" "$R"
printf '%sOpen the live console alongside: http://127.0.0.1:%s (local/console.sh). For full detail on any line: local/logs.sh -v%s\n' "$D" "$CONSOLE_PORT" "$R"
echo; echo "${B}Workload identities registered in SPIRE (no passwords or API keys anywhere):${R}"
server_cmd aws entry show 2>/dev/null | awk '/SPIFFE ID/{print "  " $4}'
server_cmd gcp entry show 2>/dev/null | awk '/SPIFFE ID/{print "  " $4}'
pause

# ───────────────────────────────────────────────────────────────── Part 1
begin "People sign in" \
  "Alice signs in with the normal OIDC code flow (PKCE, MFA) and hands the payments agent a 60-minute token." \
  "That token only proves Alice delegated to the agent. The agent will trade it for something narrower; it never sends it to a tool." \
  "Dana, an approver on the fx desk, approves a 60,000 payment from Alice's account. Nothing moves money yet."
step login "Alice signs in and delegates to the payments agent" \
  "PKCE on the code flow, MFA push, a 60-minute token the agent keeps to itself" \
  bash "$HERE/agent.sh" login --user alice
step approve "Dana approves 60,000 from Alice's account to ACME Ltd" \
  "Dana signs in the same way; Cedar checks her desk and that she isn't approving her own account" \
  bash "$HERE/approve.sh" dana ACC-100 "ACME Ltd" 60000
review \
  "login:oidc.start|The code flow starts with a PKCE challenge, so an intercepted code is useless. Alice then approves an MFA push." \
  "login:oidc.done|The agent holds Alice's token, but only to exchange it, never to call tools." \
  "approve:cedar.decision|Cedar allowed Dana: approver, same desk, not her own account." \
  -- "Takeaway: people authenticate the usual way. What's new is what happens to their token next."

# ───────────────────────────────────────────────────────────────── Part 2
begin "One payment, end to end" \
  "The agent swaps Alice's token plus its own SPIFFE identity for a 5-minute token for this one task (RFC 8693 token exchange)." \
  "Then it calls the tool gateway three times: GetBalance, CheckApproval, SendPayment. Each call passes seven gates:" \
  "  identity (mTLS) → token → task → facts → relationships (SpiceDB) → Cedar → Dogwood, then Postgres." \
  "Watch the token service and the gateway each check a different thing, so no single check is the whole story."
step task "The agent pays ACME Ltd for Alice" \
  "token exchange, then seven gates per call; the payment row records the person, the agent and the token" \
  bash "$HERE/agent.sh" task --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
review \
  "task:exchange.actor|The agent proved who it is with a JWT-SVID from SPIRE that matches its mTLS certificate." \
  "task:exchange.relationship|The token service asked SpiceDB, with the newest data, whether Alice authorized this agent on ACC-100." \
  "task:exchange.issued|A 5-minute token for one task, bound to the agent's certificate (cnf), so a copy is useless." \
  "task:gate.relationships|The gateway asked SpiceDB again, per call: authorizations can be withdrawn after a token is issued." \
  "task:gate.cedar:pays|Cedar combined everything: owner, live facts, task limits, the SpiceDB answer." \
  "task:gate.dogwood:approval|Dogwood checked history: an approval exists for exactly this payment." \
  "task:db.write|Postgres recorded who asked (the agent), for whom (Alice) and under which token." \
  -- "Takeaway: identity, delegation, relationships, policy and history are separate checks, each with its own evidence."

# ───────────────────────────────────────────────────────────────── Part 3
begin "A valid token is not a blank cheque" \
  "The agent reuses its valid token three ways it shouldn't: too much money, another account, and a stolen copy." \
  "Each is refused by a different gate, for a different reason, and the reason is named in the log."
step overlimit "The agent tries 61,000 with the same token" \
  "Cedar: amount over the delegated maximum" \
  bash "$HERE/agent.sh" SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 61000 --reuse
step otheracct "The agent tries Bob's account with Alice's token" \
  "the task gate: the token was issued for ACC-100 only" \
  bash "$HERE/agent.sh" GetBalance --for alice --account ACC-200 --reuse
step stolen "Someone copies the token to another workload, which replays it" \
  "the token is bound to the payments agent's certificate (cnf), so the copy fails" \
  bash "$HERE/steal.sh"
review \
  "overlimit:gate.cedar|Over the limit Alice delegated: Cedar names the reason." \
  "otheracct:gate.task|Outside the task: the token names ACC-100, nothing else." \
  "stolen:gate.token|A copied token fails because the thief can't present the agent's certificate." \
  -- "Takeaway: a token says what was delegated; the gateway still checks every request against it."

# ───────────────────────────────────────────────────────────────── Part 4
begin "When facts arrive late" \
  "The gateway keeps a local copy of each person's status and session, pushed by the signals hub (CAEP/SSF)." \
  "Each action has a staleness budget: reads may use facts up to 120 s old, payments only 15 s." \
  "We cut the link to the hub for 17 seconds, then try a payment. Then we restore the link."
step approve2 "Dana approves a second, small payment (5,000 to Initech)" "" \
  bash "$HERE/approve.sh" dana ACC-100 Initech 5000
step lag "The link to the signals hub goes down for 17 seconds" \
  "facts age past the 15 s payment budget: reads still work, the payment is refused (fail closed)" \
  bash -c "bash '$HERE/signals.sh' pause; sleep 17; bash '$HERE/agent.sh' task --for alice --account ACC-100 --payee Initech --amount 5000"
step back "The link comes back" \
  "queued events drain in order; the same payment now goes through" \
  bash -c "bash '$HERE/signals.sh' resume; sleep 3; bash '$HERE/agent.sh' task --for alice --account ACC-100 --payee Initech --amount 5000"
review \
  "lag:gate.facts:TOO OLD|The facts were too old for a payment, so the gateway withheld them…" \
  "lag:gate.cedar:denied|…and Cedar, missing \"active\", matched no permit: denied, not guessed." \
  "back:db.write|With fresh facts the same payment went through." \
  -- "Takeaway: decide how old a fact may be per action, and fail closed when it's older."

# ───────────────────────────────────────────────────────────────── Part 5
begin "Alice withdraws the agent (SpiceDB and ZedTokens)" \
  "SpiceDB, a Zanzibar-style relationship store, holds the standing grant: \"Alice authorized the payments agent on ACC-100\"." \
  "Alice withdraws it. SpiceDB deletes the relationship and returns a ZedToken: a marker for \"the data as of this change\"." \
  "The web app saves that ZedToken on the account row. We run the agent's next call two ways:" \
  "  naive: the gateway asks SpiceDB for its fastest answer, from a cached snapshot up to ~10 s old;" \
  "  safe:  the gateway passes the ZedToken, so SpiceDB must answer from data at least as fresh as the change." \
  "The gap between the two is the \"new enemy\" problem from Google's Zanzibar paper."
step naive "Switch the gateway to naive checks (demo only)" \
  "every SpiceDB check now uses minimize_latency" \
  bash "$HERE/consistency.sh" naive
step warm "The agent reads Alice's balance with a fresh token" \
  "SpiceDB says yes; that answer is now cached at the current snapshot" \
  bash "$HERE/agent.sh" GetBalance --for alice --account ACC-100
step withdraw "Alice withdraws the agent; one second later it calls again with the same token" \
  "the write returns a ZedToken; the naive check usually still says yes, from the older snapshot" \
  bash -c "bash '$HERE/delegation.sh' withdraw alice ACC-100 payments-agent; sleep 1; bash '$HERE/agent.sh' GetBalance --for alice --account ACC-100 --reuse"
step safe "Same call, gateway back to safe checks" \
  "at_least_as_fresh with the account's ZedToken: SpiceDB must include the withdrawal" \
  bash -c "bash '$HERE/consistency.sh' safe; bash '$HERE/agent.sh' GetBalance --for alice --account ACC-100 --reuse"
step newtok "The agent asks for a new token" \
  "the token service asks SpiceDB with fully consistent reads: refused" \
  bash "$HERE/agent.sh" GetBalance --for alice --account ACC-100
step restore "Alice restores the agent, which tries again" \
  "a new relationship, a new ZedToken, and the agent is back" \
  bash -c "bash '$HERE/delegation.sh' restore alice ACC-100 payments-agent; bash '$HERE/agent.sh' GetBalance --for alice --account ACC-100"
review \
  "withdraw:rel.write|The withdrawal: SpiceDB's reply carried a ZedToken, now stored on ACC-100." \
  "withdraw:gate.relationships|Naive check one second later: answered from an older snapshot. Fast, and wrong." \
  "safe:gate.relationships|Safe check: \"at least as fresh as the ZedToken\" forced a snapshot that includes the withdrawal." \
  "safe:gate.cedar|Cedar turned SpiceDB's answer into a named denial for the audit log." \
  "newtok:exchange.refused|The token service, asking for the newest data, issues nothing new." \
  -- "Takeaway: keep the ZedToken from every change and pass it on every later check." \
     "Fully consistent reads bypass the cache and cost the most, so save them for money movement and new tokens." \
     "Nuance: the SpiceDB write and saving its ZedToken are two steps, so for a few milliseconds a check can" \
     "still carry the old token. Payments ask for fully consistent data, which closes that gap where it matters."

# ───────────────────────────────────────────────────────────────── Part 6
begin "Security revokes Alice's session" \
  "Part 5 was Alice changing what an agent may do. This is security ending Alice's session altogether." \
  "The IdP pushes a signed CAEP session-revoked event; the gateway and token service apply it in about a second." \
  "The agent's token is still valid for minutes. Watch it stop working anyway."
step revoke "Security revokes Alice's session at the IdP" \
  "CAEP session-revoked, pushed as a signed event to the token service and the gateway" \
  bash "$HERE/revoke.sh" alice
step reuse "The agent reuses its token, which is still valid for minutes" \
  "refused anyway: the gateway's facts say the session is revoked" \
  bash "$HERE/agent.sh" CheckApproval --for alice --account ACC-100 --payee Initech --amount 5000 --reuse
step fresh "The agent asks for a fresh token" \
  "refused at the issuer: revoke at the token service first" \
  bash "$HERE/agent.sh" GetBalance --for alice --account ACC-100
review \
  "reuse:gate.facts|The gateway's facts already showed the session revoked…" \
  "reuse:gate.cedar|…so Cedar refused a token that is still cryptographically valid." \
  "fresh:exchange.refused|And no replacement: the token service refuses too." \
  -- "Takeaway: short tokens limit the damage; pushed signals end it within seconds."

skip || {
  echo; echo "${B}Decision log (gateway):${R}"
  env RUN="$RUN" python3 "$POC_ROOT/app/tools/decisions.py" 14
  echo; echo "${D}Explore further: local/logs.sh -v (details), the console's buttons, local/hr.sh leaver bob${R}"
}
