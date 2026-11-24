"""A stand-in for an AI payments agent.

It has no secrets and no database access. It proves who it is with its SPIFFE
SVID, says which human it acts for, and asks the tool gateway to do things.
Exit code: 0 = allowed, 3 = denied, 1 = error.

  agent.py GetBalance   --for alice --account ACC-100
  agent.py CheckApproval --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
  agent.py SendPayment  --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.spiffe_tls import SpiffeIdentity, peer_spiffe_id  # noqa: E402

EXPECTED_GATEWAY = os.environ.get(
    "GATEWAY_SPIFFE_ID", "spiffe://aws.poc.internal/ns/bank/sa/tool-gateway")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tool", choices=["GetBalance", "CheckApproval", "SendPayment"])
    ap.add_argument("--for", dest="on_behalf_of", required=True)
    ap.add_argument("--account", required=True)
    ap.add_argument("--payee")
    ap.add_argument("--amount", type=int)
    args = ap.parse_args()

    workdir = os.environ.get("SVID_DIR") or tempfile.mkdtemp(prefix="agent-svid-")
    ident = SpiffeIdentity(os.environ["SPIFFE_AGENT_SOCKET"], workdir)
    ctx = ident.client_context([ident.trust_domain])

    conn = http.client.HTTPSConnection(
        "127.0.0.1", int(os.environ.get("GATEWAY_PORT", "8444")), context=ctx, timeout=15)
    conn.connect()
    # Authorize the server by SPIFFE ID, not by hostname.
    server_id = peer_spiffe_id(conn.sock)
    if server_id != EXPECTED_GATEWAY:
        print(json.dumps({"error": f"unexpected gateway identity {server_id}"}))
        return 1

    inp = {"account": args.account}
    if args.tool != "GetBalance":
        inp.update(payee=args.payee, amount=args.amount)
    body = json.dumps({"onBehalfOf": args.on_behalf_of, "input": inp})
    conn.request("POST", f"/tools/{args.tool}", body, {"Content-Type": "application/json"})
    resp = conn.getresponse()
    payload = json.loads(resp.read() or b"{}")
    print(json.dumps({"agent": ident.spiffe_id, "tool": args.tool, "status": resp.status, **payload}))
    ident.source.close()
    return 0 if resp.status == 200 else 3 if resp.status == 403 else 1


if __name__ == "__main__":
    sys.exit(main())
