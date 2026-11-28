#!/usr/bin/env bash
# Follow every component's events, merged and colour-coded (Ctrl-C to stop).
#   local/logs.sh            local/logs.sh -v (with details)
#   local/logs.sh --trace <id> --once
source "$(dirname "$0")/lib.sh"
exec env RUN="$RUN" python3 "$POC_ROOT/app/tools/logtail.py" "$@"
