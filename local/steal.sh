#!/usr/bin/env bash
# Simulate exfiltration: copy the payments agent's last task token to the
# research agent, which then replays it against the gateway.
source "$(dirname "$0")/lib.sh"
src="$RUN/agents/payments/last.token"
[ -s "$src" ] || { echo '{"error": "run a payment task first, so there is a token to steal"}'; exit 1; }
dst="$RUN/agents/research"; mkdir -p "$dst"; chown "$AGENT2_USER" "$dst"; chmod 700 "$dst"
cp "$src" "$dst/stolen.token"; chown "$AGENT2_USER" "$dst/stolen.token"
AGENT=research exec bash "$(dirname "$0")/agent.sh" GetBalance --for alice --account ACC-100 --token-file "$dst/stolen.token"
