"""Pretty, merged view of every component's demo events.

  logtail.py                 # follow everything, one colour-coded line per step
  logtail.py --trace 1a2b3c4d --once   # just one task's steps, then exit
  logtail.py -v              # include each step's details (claims, policies, fact ages)
  logtail.py --infra         # include SVID issuance/rotation and service start events
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

RUN = Path(os.environ.get("RUN", "/tmp/spiffe-poc"))
LANE = {"identity": "34", "transport": "32", "policy": "33", "time": "31", "data": "35", "console": "90"}
MARK = {"ok": "\033[32m✔\033[0m", "deny": "\033[1;31m✖\033[0m", "warn": "\033[33m▲\033[0m", "info": "\033[90m•\033[0m"}
INFRA = ("svid.", "spire.", "facts.snapshot", "service.start")


def fmt(ev: dict, verbose: bool) -> str:
    t = time.strftime("%H:%M:%S", time.localtime(ev["ts"]))
    comp = f"\033[{LANE.get(ev.get('lane'), '37')}m{ev['comp'][:15]:<15}\033[0m"
    title = ev["title"]
    if ev.get("level") == "deny":
        title = f"\033[1;31m{title}\033[0m"
    line = f"\033[90m{t}\033[0m {MARK.get(ev.get('level'), ' ')} {comp} {title}"
    if verbose and ev.get("detail"):
        d = json.dumps(ev["detail"], indent=2, default=str)
        line += "\n" + "\n".join("\033[90m" + " " * 27 + "│ " + ln + "\033[0m" for ln in d.splitlines())
    return line


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace")
    ap.add_argument("--once", action="store_true", help="print what exists and exit")
    ap.add_argument("--from-now", action="store_true", help="skip events before now")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--infra", action="store_true")
    a = ap.parse_args()
    pos: dict[Path, int] = {}
    start = time.time() if a.from_now else 0
    try:
        while True:
            batch = []
            for p in sorted((RUN / "events").glob("*.jsonl")):
                with p.open() as f:
                    f.seek(pos.get(p, 0))
                    for line in f:
                        if line.endswith("\n"):
                            try:
                                batch.append(json.loads(line))
                            except json.JSONDecodeError:
                                pass
                    pos[p] = f.tell()
            for ev in sorted(batch, key=lambda e: e["ts"]):
                if ev["ts"] < start or (a.trace and ev.get("trace") != a.trace):
                    continue
                if not a.infra and not a.trace and ev.get("kind", "").startswith(INFRA):
                    continue
                print(fmt(ev, a.verbose), flush=True)
            if a.once:
                return 0
            time.sleep(0.2)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
