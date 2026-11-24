"""Tool gateway: the policy enforcement point for agent tool calls.

Every call goes through four gates, in order:
  1. mTLS with SPIFFE SVIDs: the caller must hold a valid SVID from a trusted
     trust domain, and must be a known agent.
  2. Cedar: may this agent act on this account for this human? (stateless)
  3. Dogwood: is this allowed given what this agent already did? (temporal)
  4. Postgres: the gateway itself logs in with its own SVID and least-privilege role.
Each decision is appended to a JSON-lines decision log.
"""

from __future__ import annotations

import json
import os
import re
import socketserver
import ssl
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.cedar_pdp import CedarPdp  # noqa: E402
from common.spiffe_tls import SpiffeIdentity, peer_spiffe_id  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CFG = {
    "agent_socket": os.environ["SPIFFE_AGENT_SOCKET"],
    "workdir": os.environ["SVID_DIR"],
    "listen": ("127.0.0.1", int(os.environ.get("GATEWAY_PORT", "8444"))),
    "pg_host": os.environ.get("PG_HOST", "postgres.gcp.poc.internal"),
    "pg_hostaddr": os.environ.get("PG_HOSTADDR", "127.0.0.1"),
    "pg_port": int(os.environ.get("PG_PORT", "5433")),
    "pg_domain": os.environ.get("PG_TRUST_DOMAIN", "gcp.poc.internal"),
    "agent_domains": os.environ.get("AGENT_TRUST_DOMAINS", "aws.poc.internal").split(","),
    "dogwood_bin": os.environ.get("DOGWOOD_PDP", str(ROOT / "bin" / "dogwood-pdp")),
    "dogwood_policy": str(ROOT / "policies" / "dogwood" / "payments.dw"),
    "dogwood_schema": str(ROOT / "policies" / "dogwood" / "schema.cedarschema"),
    "decision_log": os.environ["DECISION_LOG"],
}
HOURLY_LIMIT = 100_000
TOOLS = {"GetBalance", "CheckApproval", "SendPayment"}

identity = SpiffeIdentity(CFG["agent_socket"], CFG["workdir"])
cedar = CedarPdp()
log_lock = threading.Lock()


class DogwoodClient:
    """Talks to the long-running dogwood-pdp process (stateful history)."""

    def __init__(self):
        self.proc = subprocess.Popen(
            [CFG["dogwood_bin"], CFG["dogwood_policy"], CFG["dogwood_schema"]],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
        )
        self.lock = threading.Lock()
        self.last_ts = 0
        self.ids = re.findall(r'@id\("([^"]+)"\)', Path(CFG["dogwood_policy"]).read_text())

    def event(self, **fields) -> dict:
        with self.lock:
            # Dogwood needs strictly increasing timestamps (seconds).
            ts = max(int(time.time()), self.last_ts + 1)
            self.last_ts = ts
            self.proc.stdin.write(json.dumps({"ts": ts, **fields}) + "\n")
            self.proc.stdin.flush()
            reply = json.loads(self.proc.stdout.readline())
        if "rules" in reply:
            reply["rules"] = [self.ids[i] if i < len(self.ids) else str(i) for i in reply["rules"]]
        return reply


dogwood = DogwoodClient()
payment_lock = threading.Lock()  # serialize SendPayment so in-flight requests can't race the limit


def db():
    return psycopg.connect(**identity.postgres_conninfo(
        host=CFG["pg_host"], hostaddr=CFG["pg_hostaddr"], port=CFG["pg_port"],
        dbname="bank", user="bank_gateway", server_domain=CFG["pg_domain"]))


def log_decision(record: dict) -> None:
    record = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), **record}
    with log_lock, open(CFG["decision_log"], "a") as f:
        f.write(json.dumps(record) + "\n")


def run_tool(tool: str, inp: dict, agent: str, on_behalf_of: str) -> dict:
    with db() as conn, conn.cursor() as cur:
        if tool == "GetBalance":
            cur.execute("SELECT balance FROM accounts WHERE id = %s", (inp["account"],))
            return {"balance": int(cur.fetchone()[0])}
        if tool == "CheckApproval":
            cur.execute(
                """SELECT approver FROM approvals
                   WHERE from_account = %s AND payee = %s AND amount = %s
                     AND created_at > now() - interval '15 minutes'
                   ORDER BY created_at DESC LIMIT 1""",
                (inp["account"], inp["payee"], inp["amount"]))
            row = cur.fetchone()
            return {"approved": row is not None}
        if tool == "SendPayment":
            cur.execute(
                """SELECT approver FROM approvals
                   WHERE from_account = %s AND payee = %s AND amount = %s
                   ORDER BY created_at DESC LIMIT 1""",
                (inp["account"], inp["payee"], inp["amount"]))
            row = cur.fetchone()
            cur.execute(
                """INSERT INTO payments (from_account, payee, amount, requested_by, on_behalf_of, approved_by)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                (inp["account"], inp["payee"], inp["amount"], agent, on_behalf_of, row[0] if row else None))
            return {"paymentId": int(cur.fetchone()[0])}
    raise ValueError(tool)


def normalize(tool: str, raw: dict) -> dict:
    if tool == "GetBalance":
        return {"account": str(raw["account"])}
    return {"account": str(raw["account"]), "payee": str(raw["payee"]), "amount": int(raw["amount"])}


def handle_tool(agent: str, tool: str, body: dict) -> tuple[int, dict]:
    on_behalf_of = str(body.get("onBehalfOf", ""))
    try:
        inp = normalize(tool, body.get("input", {}))
    except (KeyError, ValueError, TypeError):
        return 400, {"error": "bad input"}
    record = {"agent": agent, "onBehalfOf": on_behalf_of, "tool": tool, "input": inp}

    # Gate 2: Cedar, with the account entity built from live data (the PIP).
    with db() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, desk, owner FROM accounts WHERE id = %s", (inp["account"],))
        row = cur.fetchone()
    if not row:
        return 404, {"error": "no such account"}
    account = {"id": row[0], "desk": row[1], "owner": row[2]}
    allowed, reasons = cedar.decide(("Bank::Agent", agent), tool, account, {"onBehalfOf": on_behalf_of})
    record["cedar"] = {"decision": "Allow" if allowed else "Deny", "policies": reasons}
    if not allowed:
        log_decision({**record, "result": "denied by Cedar"})
        return 403, {"decision": "Deny", "by": "cedar", "policies": reasons}

    # Gate 3: Dogwood, with history. The gateway (not the agent) computes headroom.
    request_id = str(uuid.uuid4())
    event = {"action": tool, "agent": agent, "requestId": request_id, "input": inp}
    if tool == "SendPayment":
        event["gateway"] = {"headroom": HOURLY_LIMIT - inp["amount"]}

    def decide_and_run():
        verdict = dogwood.event(kind="request", **event)
        record["dogwood"] = verdict
        if verdict.get("decision") != "Allow":
            log_decision({**record, "result": "denied by Dogwood"})
            return 403, {"decision": "Deny", "by": "dogwood", "policies": verdict.get("rules", []),
                         "errors": verdict.get("errors", [])}
        output = run_tool(tool, inp, agent, on_behalf_of)
        dogwood.event(kind="response", output=output, **{k: v for k, v in event.items() if k != "gateway"})
        log_decision({**record, "result": "executed", "output": output})
        return 200, {"decision": "Allow", "output": output, "policies": verdict.get("rules", [])}

    if tool == "SendPayment":
        with payment_lock:
            return decide_and_run()
    return decide_and_run()


class Handler(BaseHTTPRequestHandler):
    server_version = "tool-gateway/0.1"

    def log_message(self, fmt, *args):  # quieter logs
        sys.stderr.write("gateway: " + fmt % args + "\n")

    def _reply(self, code: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        # Gate 1: who is calling? (TLS already verified the chain.)
        agent = peer_spiffe_id(self.connection)
        if agent is None or agent not in cedar.directory["agents"]:
            log_decision({"agent": agent, "tool": self.path, "result": "unknown workload identity"})
            return self._reply(403, {"decision": "Deny", "by": "identity"})
        m = re.fullmatch(r"/tools/(\w+)", self.path)
        if not m or m.group(1) not in TOOLS:
            return self._reply(404, {"error": "no such tool"})
        length = int(self.headers.get("Content-Length", "0"))
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._reply(400, {"error": "bad json"})
        code, payload = handle_tool(agent, m.group(1), body)
        self._reply(code, payload)

    def do_GET(self):
        if self.path == "/health":
            return self._reply(200, {"spiffeId": identity.spiffe_id, "expires": identity.expires_at})
        self._reply(404, {})


class MtlsServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr):
        super().__init__(addr, Handler)
        self._rot = -1
        self._ctx = None

    def context(self) -> ssl.SSLContext:
        # Rebuild the TLS context whenever SPIRE has rotated our SVID.
        if self._rot != identity.rotations:
            self._ctx = identity.server_context(CFG["agent_domains"])
            self._rot = identity.rotations
        return self._ctx

    def get_request(self):
        sock, addr = self.socket.accept()
        return self.context().wrap_socket(sock, server_side=True), addr

    def handle_error(self, request, client_address):
        sys.stderr.write(f"gateway: connection from {client_address} failed: {sys.exc_info()[1]}\n")


if __name__ == "__main__":
    print(f"tool gateway {identity.spiffe_id} on https://{CFG['listen'][0]}:{CFG['listen'][1]}", flush=True)
    MtlsServer(CFG["listen"]).serve_forever()
