"""Print the log line a review callout points at.

  callout.py --trace 1a2b3c4d --kind gate.relationships [--has "NOT"]
Prints the first matching event's time and title (from any component), or
"(not in the log)" so a review never invents a line that didn't happen.
"""
import argparse
import json
import os
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--trace", required=True)
ap.add_argument("--kind", required=True)
ap.add_argument("--has", default="")
a = ap.parse_args()
found = []
for p in (Path(os.environ.get("RUN", "/tmp/spiffe-poc")) / "events").glob("*.jsonl"):
    for line in p.read_text().splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("trace") == a.trace and ev.get("kind") == a.kind and a.has in ev.get("title", ""):
            found.append(ev)
if found:
    ev = min(found, key=lambda e: e["ts"])
    print(f"{time.strftime('%H:%M:%S', time.localtime(ev['ts']))}  {ev['comp']}: {ev['title']}")
else:
    print("(not in the log)")
