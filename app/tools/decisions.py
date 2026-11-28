"""Print the gateway's decision log as a compact table.  decisions.py [N] [path]"""
import json
import os
import sys
from datetime import datetime

n = int(sys.argv[1]) if len(sys.argv) > 1 else 12
path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.environ.get("RUN", "/tmp/spiffe-poc"), "logs", "decisions.log")
for line in open(path).readlines()[-n:]:
    d = json.loads(line)
    i = d.get("input", {})
    req = f"{i.get('account', '')} {i.get('payee', '')} {i.get('amount', '')}".strip()
    t = datetime.fromisoformat(d['time']).astimezone().strftime('%H:%M:%S')
    print(f"  {t}  {d.get('tool', ''):<13} {str(d.get('onBehalfOf', '')):<6} {req:<28} → {d['result']}")
