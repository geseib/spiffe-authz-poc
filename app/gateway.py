"""Tool gateway: the policy enforcement point for agent tool calls.

Every call passes seven gates, in order, and each gate is a console event:
  1. Identity    mTLS with SPIFFE SVIDs; the caller must be a registered agent.
  2. Token       a token-service token: signature, issuer, audience, expiry,
                 cnf bound to THIS connection's client certificate, act = caller.
  3. Task        the request fits the token's authorization_details.
  4. Facts       person's status and session from the local cache, withheld
                 ("unknown") if older than this action's staleness budget.
  5. Relations   SpiceDB: has the account owner authorized this agent on this
                 account? Fresh enough to see the owner's latest change (ZedToken).
  6. Cedar       stateless policy over principal, action, resource, context.
  7. Dogwood     temporal policy over this agent's recorded history.
Then the gateway itself logs into Postgres with its own SVID and a narrow role.
Decisions are also appended to a JSON-lines decision log.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.cedar_pdp import CedarPdp  # noqa: E402
from common.events import emit, short_id  # noqa: E402
from common.jose import JwksCache, cert_thumbprint  # noqa: E402
from common.mtls import JsonHandler, MtlsServer, mtls_call  # noqa: E402
from common.receiver import SignalsReceiver  # noqa: E402
from common.relations import SpiceDB, agent_id  # noqa: E402
from common.spiffe_tls import SpiffeIdentity  # noqa: E402

COMP = "gateway"
ROOT = Path(__file__).resolve().parents[1]
TD = os.environ.get("TRUST_DOMAIN", "aws.poc.internal")
CFG = {
    "agent_socket": os.environ["SPIFFE_AGENT_SOCKET"],
    "workdir": os.environ["SVID_DIR"],
    "listen": ("127.0.0.1", int(os.environ.get("GATEWAY_PORT", "8444"))),
    "pg_host": os.environ.get("PG_HOST", "postgres.gcp.poc.internal"),
    "pg_hostaddr": os.environ.get("PG_HOSTADDR", "127.0.0.1"),
    "pg_port": int(os.environ.get("PG_PORT", "5433")),
    "pg_domain": os.environ.get("PG_TRUST_DOMAIN", "gcp.poc.internal"),
    "agent_domains": os.environ.get("AGENT_TRUST_DOMAINS", TD).split(","),
    "dogwood_bin": os.environ.get("DOGWOOD_PDP", str(ROOT / "bin" / "dogwood-pdp")),
    "dogwood_policy": str(ROOT / "policies" / "dogwood" / "payments.dw"),
    "dogwood_schema": str(ROOT / "policies" / "dogwood" / "schema.cedarschema"),
    "decision_log": os.environ["DECISION_LOG"],
    "state_dir": Path(os.environ.get("STATE_DIR", "/tmp")),
    "sts_id": os.environ.get("STS_SPIFFE_ID", f"spiffe://{TD}/ns/iam/sa/token-service"),
    "sts_port": int(os.environ.get("STS_PORT", "8445")),
}
AUDIENCE = "payments-gateway"
HOURLY_LIMIT = 100_000
TOOLS = {"GetBalance", "CheckApproval", "SendPayment"}
# Staleness budgets per action (seconds): how old the person's facts may be.
BUDGET = {"GetBalance": float(os.environ.get("BUDGET_READ", "120")),
          "CheckApproval": float(os.environ.get("BUDGET_CHECK", "60")),
          "SendPayment": float(os.environ.get("BUDGET_PAY", "15"))}

identity = SpiffeIdentity(CFG["agent_socket"], CFG["workdir"])
cedar = CedarPdp()
rels = SpiceDB()

# How fresh SpiceDB's answer must be, per action (Zanzibar's consistency levels):
#   at_least_as_fresh  answer from data no older than the account's last relationship
#                      change (its ZedToken, stored on the account row). Newer data
#                      is fine; anything older than that change is not.
#   fully_consistent   answer from the newest data, bypassing the cache. Slowest; used
#                      for money movement.
#   minimize_latency   whatever snapshot is cheapest. Can be several seconds stale.
# Demo switch: if $STATE_DIR/authz.naive exists, every check uses minimize_latency,
# to show the stale answer ZedTokens prevent (the "new enemy" problem).
CONSISTENCY = {"GetBalance": "at_least_as_fresh", "CheckApproval": "at_least_as_fresh",
               "SendPayment": "fully_consistent"}


def naive_mode() -> bool:
    return (CFG["state_dir"] / "authz.naive").exists()
signals = SignalsReceiver(COMP, identity)
sts_keys = JwksCache(CFG["sts_id"], lambda: mtls_call(identity, CFG["sts_port"], "GET", "/jwks",
                                                      expect_id=CFG["sts_id"])[1])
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
            ts = max(int(time.time()), self.last_ts + 1)  # strictly increasing seconds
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


def run_tool(tool: str, inp: dict, agent: str, person: str, token_id: str) -> dict:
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
            return {"approved": cur.fetchone() is not None}
        if tool == "SendPayment":
            cur.execute(
                """SELECT approver FROM approvals WHERE from_account = %s AND payee = %s AND amount = %s
                   ORDER BY created_at DESC LIMIT 1""", (inp["account"], inp["payee"], inp["amount"]))
            row = cur.fetchone()
            cur.execute(
                """INSERT INTO payments (from_account, payee, amount, requested_by, on_behalf_of, approved_by, token_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (inp["account"], inp["payee"], inp["amount"], agent, person, row[0] if row else None, token_id))
            return {"paymentId": int(cur.fetchone()[0])}
    raise ValueError(tool)


def normalize(tool: str, raw: dict) -> dict:
    if tool == "GetBalance":
        return {"account": str(raw["account"])}
    return {"account": str(raw["account"]), "payee": str(raw["payee"]), "amount": int(raw["amount"])}


class Deny(Exception):
    def __init__(self, gate: str, why: str, code: int = 403, **detail):
        super().__init__(why)
        self.gate, self.why, self.code, self.detail = gate, why, code, detail


def verify_token(auth: str, agent: str, cert_der: bytes, trace: str | None) -> dict:
    if not auth.startswith("Bearer "):
        raise Deny("token", "no token: agents must present a token from the token service", 401)
    token = auth[7:]
    try:
        claims = sts_keys.verify(token, audience=AUDIENCE, typ="at+jwt")
    except Exception as e:  # noqa: BLE001
        raise Deny("token", f"token rejected: {e}", 401) from None
    want = cert_thumbprint(cert_der)
    got = (claims.get("cnf") or {}).get("x5t#S256")
    if got != want:
        raise Deny("token", "token is bound to a different certificate (stolen or stale copy)", 401,
                   tokenCnf=got, callerCertThumbprint=want, tokenActor=(claims.get("act") or {}).get("sub"))
    if (claims.get("act") or {}).get("sub") != agent:
        raise Deny("token", "token names a different actor", 401)
    emit(COMP, "gate.token", f"Token OK: issued by the token service for {claims['sub']} via {short_id(agent)}, "
         f"bound to this connection's certificate, {int(claims['exp'] - time.time())} s left",
         level="ok", lane="identity", trace=trace, sub=claims["sub"], act=claims["act"], sid=claims["sid"],
         cnf=got, callerCert=want, expiresIn=int(claims["exp"] - time.time()), jti=claims["jti"],
         jwksFetches=sts_keys.fetches)
    return claims


def explain(tool: str, context: dict, account: dict) -> str:
    """Plain-language reasons why no permit matched (for the log; Cedar decides)."""
    why = []
    if account["owner"] != context["onBehalfOf"]:
        why.append(f"{account['id']} belongs to {account['owner']}, not {context['onBehalfOf']}")
    if not context.get("ownerAuthorized", True):
        why.append(f"{account['owner']} has withdrawn this agent's authorization on {account['id']}")
    subj = context["subject"]
    if subj["status"] != "active" or subj["session"] != "active":
        why.append(f"person status {subj['status']}, session {subj['session']}")
    if tool == "SendPayment":
        d = context["delegation"]
        if context["payee"] != d["creditor"]:
            why.append(f"payee {context['payee']} isn't the delegated creditor {d['creditor']}")
        if context["amount"] > d["max"]:
            why.append(f"amount {context['amount']:,} is over the delegated maximum {d['max']:,}")
    return "; ".join(why)


def task_for(tool: str, inp: dict, details: list[dict]) -> dict:
    for d in details:
        if d.get("account") != inp["account"]:
            continue
        if tool == "SendPayment":
            if d.get("type") == "payment":
                return d
        elif d.get("type") in ("payment", "account_read"):
            return d
    raise Deny("task", f"{tool} on {inp['account']} is outside the task this token was issued for",
               details=details)


def handle_tool(agent: str, cert_der: bytes, tool: str, body: dict, auth: str, trace: str | None) -> tuple[int, dict]:
    try:
        inp = normalize(tool, body.get("input", {}))
    except (KeyError, ValueError, TypeError):
        return 400, {"error": "bad input"}
    record = {"trace": trace, "agent": agent, "tool": tool, "input": inp}
    try:
        # Gate 2: token
        claims = verify_token(auth, agent, cert_der, trace)
        person = claims["sub"]
        record.update(onBehalfOf=person, tokenId=claims["jti"])

        # Gate 3: task scope
        task = task_for(tool, inp, claims.get("authorization_details") or [])
        emit(COMP, "gate.task", f"Task OK: {tool} fits the delegated task ({task.get('type')} on {task['account']}"
             + (f", to {task.get('creditor')}, max {int(task.get('max', 0)):,}" if task.get("type") == "payment" else "") + ")",
             level="ok", lane="policy", trace=trace, task=task)

        # Gate 4: facts with a staleness budget
        facts = signals.facts.subject(person, claims["sid"], BUDGET[tool])
        record["facts"] = facts
        emit(COMP, "gate.facts",
             f"Facts for {person}: status {facts['status']}, session {facts['session']}, "
             f"{facts['factAgeSeconds']} s old (budget {int(BUDGET[tool])} s){'' if facts['fresh'] else ': TOO OLD, withheld'}",
             level="ok" if facts["fresh"] and facts["session"] == "active" and facts["status"] == "active" else "warn",
             lane="time", trace=trace, **facts)

        # The account as Postgres has it now, including its ZedToken
        with db() as conn, conn.cursor() as cur:
            cur.execute("SELECT id, desk, owner, authz_token FROM accounts WHERE id = %s", (inp["account"],))
            row = cur.fetchone()
        if not row:
            return 404, {"error": "no such account"}
        account = {"id": row[0], "desk": row[1], "owner": row[2]}
        zedtoken = row[3]

        # Gate 5: relationships. Has the owner authorized this agent on this account, right now?
        naive = naive_mode()
        mode = "minimize_latency" if naive else CONSISTENCY[tool]
        if mode == "at_least_as_fresh" and not zedtoken:
            mode = "minimize_latency"  # the account has no ZedToken yet (the seed step normally saves one)
        try:
            rel = rels.check(("account", account["id"]), "agent_may_act", ("agent", agent_id(agent)), mode, zedtoken)
        except Exception as e:  # noqa: BLE001
            raise Deny("relationships", f"relationship store unreachable ({type(e).__name__}): denied, fail closed",
                       consistency=mode) from None
        record["relationships"] = {**rel, "zedtoken": zedtoken, "naive": naive}
        how = {"minimize_latency": "fastest snapshot, may be stale" + ("; naive demo mode" if naive else ""),
               "at_least_as_fresh": "at least as fresh as the account's ZedToken",
               "fully_consistent": "newest data"}[mode]
        emit(COMP, "gate.relationships",
             f"SpiceDB: {short_id(agent)} {'is' if rel['allowed'] else 'is NOT'} authorized by {account['owner']} on "
             f"{account['id']} ({how}) in {rel['ms']} ms",
             level="ok" if rel["allowed"] and not naive else "warn", lane="policy", trace=trace,
             permission="account#agent_may_act", consistency=mode, zedtoken=zedtoken, checkedAt=rel["checkedAt"],
             allowed=rel["allowed"], naive=naive, ms=rel["ms"])

        # Gate 6: Cedar decides, with the relationship answer as context
        context = {"onBehalfOf": person,
                   "subject": {"status": facts["status"], "session": facts["session"]},
                   "delegation": {"account": task["account"], "creditor": str(task.get("creditor", "")),
                                  "max": int(task.get("max", 0))},
                   "ownerAuthorized": rel["allowed"],
                   "account": inp["account"], "payee": inp.get("payee", ""), "amount": inp.get("amount", 0)}
        t0 = time.perf_counter()
        allowed, reasons = cedar.decide(("Bank::Agent", agent), tool, account, context)
        ms = round((time.perf_counter() - t0) * 1000, 2)
        record["cedar"] = {"decision": "Allow" if allowed else "Deny", "policies": reasons}
        if not allowed:
            why = ", ".join(reasons) if reasons else "no permit matched"
            hint = explain(tool, context, account)
            if hint and not reasons:
                why += f" ({hint})"
            if not reasons and not facts["fresh"]:
                why += f": facts {facts['factAgeSeconds']} s old, over the {int(BUDGET[tool])} s budget"
            raise Deny("cedar", f"Cedar denied: {why}", policies=reasons, context=context, account=account, ms=ms)
        emit(COMP, "gate.cedar", f"Cedar allowed ({', '.join(reasons)}) in {ms} ms", level="ok", lane="policy",
             trace=trace, policies=reasons, principal=agent, action=tool, resource=account, context=context, ms=ms)

        # Gate 7: Dogwood, with history. The gateway (not the agent) computes headroom.
        event = {"action": tool, "agent": agent, "requestId": str(uuid.uuid4()), "input": inp}
        if tool == "SendPayment":
            event["gateway"] = {"headroom": HOURLY_LIMIT - inp["amount"]}

        def decide_and_run():
            verdict = dogwood.event(kind="request", **event)
            record["dogwood"] = verdict
            if verdict.get("decision") != "Allow":
                raise Deny("dogwood", "Dogwood denied: " + (", ".join(verdict.get("rules") or []) or
                                                            "no matching approval in this agent's history"),
                           rules=verdict.get("rules", []), errors=verdict.get("errors", []))
            emit(COMP, "gate.dogwood", f"Dogwood allowed ({', '.join(verdict.get('rules') or [])})", level="ok",
                 lane="time", trace=trace, rules=verdict.get("rules"))
            output = run_tool(tool, inp, agent, person, claims["jti"])
            dogwood.event(kind="response", output=output, **{k: v for k, v in event.items() if k != "gateway"})
            emit(COMP, "db.write" if tool == "SendPayment" else "db.read",
                 f"Postgres: {tool} done as role bank_gateway over mTLS → {json.dumps(output)}",
                 level="ok", lane="data", trace=trace, role="bank_gateway", output=output,
                 recorded={"on_behalf_of": person, "requested_by": agent, "token_id": claims["jti"]} if tool == "SendPayment" else None)
            log_decision({**record, "result": "executed", "output": output})
            return 200, {"decision": "Allow", "output": output, "policies": reasons + (verdict.get("rules") or [])}

        if tool == "SendPayment":
            with payment_lock:
                return decide_and_run()
        return decide_and_run()
    except Deny as d:
        emit(COMP, f"gate.{d.gate}", d.why, level="deny", lane={"token": "identity", "task": "policy", "cedar": "policy", "relationships": "policy",
             "dogwood": "time"}.get(d.gate, "policy"), trace=trace, **d.detail)
        log_decision({**record, "result": f"denied at {d.gate}", "why": d.why})
        return d.code, {"decision": "Deny", "by": d.gate, "why": d.why,
                        "policies": d.detail.get("policies") or d.detail.get("rules") or []}


class Handler(JsonHandler):
    name = COMP

    def do_POST(self):
        trace = self.headers.get("X-Trace-Id") or None
        if self.path == "/ssf/events":
            code, payload = signals.handle(self.peer_id(), self.json_body(), trace)
            return self.reply(code, payload)
        # Gate 1: who is calling? (TLS already verified the chain.)
        agent = self.peer_id()
        if agent is None or agent not in cedar.directory["agents"]:
            emit(COMP, "gate.identity", f"Refused: {agent or 'no SPIFFE ID'} is not a registered agent",
                 level="deny", lane="transport", trace=trace)
            log_decision({"agent": agent, "tool": self.path, "result": "unknown workload identity"})
            return self.reply(403, {"decision": "Deny", "by": "identity"})
        m = re.fullmatch(r"/tools/(\w+)", self.path)
        if not m or m.group(1) not in TOOLS:
            return self.reply(404, {"error": "no such tool"})
        emit(COMP, "gate.identity", f"mTLS OK: caller is {short_id(agent)} (SVID verified against aws.poc.internal bundle); tool {m.group(1)}",
             level="ok", lane="transport", trace=trace, caller=agent, tool=m.group(1),
             callerCert=cert_thumbprint(self.peer_cert_der()))
        code, payload = handle_tool(agent, self.peer_cert_der(), m.group(1), self.json_body(),
                                    self.headers.get("Authorization", ""), trace)
        self.reply(code, payload)

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"spiffeId": identity.spiffe_id, "expires": identity.expires_at})
        self.reply(404, {})


def write_state():
    while True:
        try:
            snap = {"updated": time.time(), "facts": signals.facts.view(), "budgets": BUDGET,
                    "relationships": {"mode": "naive" if naive_mode() else "safe", "consistency": CONSISTENCY},
                    "svid": {"id": identity.spiffe_id, "serial": identity.serial, "expires": identity.expires_at}}
            p = CFG["state_dir"] / ".gateway.json"
            p.write_text(json.dumps(snap))
            os.replace(p, CFG["state_dir"] / "gateway.json")
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)


if __name__ == "__main__":
    print(f"tool gateway {identity.spiffe_id} on https://{CFG['listen'][0]}:{CFG['listen'][1]}", flush=True)
    emit(COMP, "service.start", "Tool gateway up: identity → token → task → facts → relationships → Cedar → Dogwood → Postgres",
         level="ok", lane="policy", budgets=BUDGET)
    threading.Thread(target=write_state, daemon=True).start()
    MtlsServer(CFG["listen"], Handler, identity, CFG["agent_domains"]).serve_forever()
