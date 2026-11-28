#!/usr/bin/env bash
# Simulate losing (and regaining) the link to the signals hub's receivers.
#   local/signals.sh pause | resume | status
source "$(dirname "$0")/lib.sh"
case "${1:-status}" in
  pause)  touch "$STATE/signals.paused"; echo "signals stream paused: deliveries now queue up" ;;
  resume) rm -f "$STATE/signals.paused"; echo "signals stream resumed: queued events drain in order" ;;
  status) python3 -m json.tool "$STATE/signals.json" ;;
esac
