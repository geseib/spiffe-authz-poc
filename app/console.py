"""Live demo console: watch every identity and policy step as it happens.

  * Merges $EVENTS/*.jsonl (one file per component) plus SPIRE and Postgres
    logs into one time-ordered stream, served to the browser over SSE.
  * Shows an architecture map that lights up per step, the gateway's seven
    gates, the fact cache's age against each action's staleness budget, and a
    timeline grouped by trace (one task = one trace id).
  * Scenario buttons run fixed, allow-listed local scripts (local/*.sh). The
    console binds to 127.0.0.1 only and every run needs the per-start token
    embedded in the page.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RUN = Path(os.environ.get("RUN", "/tmp/spiffe-poc"))
EVENTS = RUN / "events"
STATE = RUN / "state"
POC = Path(os.environ.get("POC_ROOT", Path(__file__).resolve().parents[1]))
PORT = int(os.environ.get("CONSOLE_PORT", "8088"))
TOKEN = secrets.token_urlsafe(16)

buf: deque = deque(maxlen=4000)
cv = threading.Condition()
seq = 0


def push(ev: dict) -> None:
    global seq
    with cv:
        seq += 1
        ev["n"] = seq
        buf.append(ev)
        cv.notify_all()


# ------------------------------------------------------------------ tailers
def tail_events():
    pos: dict[Path, int] = {}
    pending: list[dict] = []
    while True:
        for p in sorted(EVENTS.glob("*.jsonl")) if EVENTS.exists() else []:
            try:
                size = p.stat().st_size
                if size < pos.get(p, 0):
                    pos[p] = 0
                if size == pos.get(p, 0):
                    continue
                with p.open() as f:
                    f.seek(pos.get(p, 0))
                    for line in f:
                        if line.endswith("\n"):
                            try:
                                pending.append(json.loads(line))
                            except json.JSONDecodeError:
                                pass
                    pos[p] = f.tell()
            except FileNotFoundError:
                pass
        if pending:
            for ev in sorted(pending, key=lambda e: e.get("ts", 0)):
                push(ev)
            pending = []
        time.sleep(0.15)


SPIRE_RE = re.compile(r'time="([^"]+)" level=(\w+) msg="([^"]+)"(.*)')


def field(rest: str, name: str) -> str | None:
    m = re.search(rf'{name}="?([^" ]+)"?', rest)
    return m.group(1) if m else None


def tail_infra():
    """SPIRE server/agent logs (attestation, SVID signing) and Postgres logins."""
    files = {RUN / "aws" / "server.log": "spire-aws", RUN / "gcp" / "server.log": "spire-gcp",
             RUN / "aws" / "agent.log": "spire-aws", RUN / "gcp" / "agent.log": "spire-gcp",
             RUN / "pgdata" / "postgres.log": "postgres"}
    pos: dict[Path, int] = {}
    while True:
        for p, comp in files.items():
            try:
                size = p.stat().st_size
            except FileNotFoundError:
                continue
            start = pos.get(p, size if p not in pos else 0)  # start at the end on first sight
            if p not in pos:
                pos[p] = start
                continue
            if size <= start:
                continue
            with p.open(errors="replace") as f:
                f.seek(start)
                for line in f:
                    ev = parse_infra(comp, line)
                    if ev:
                        push(ev)
                pos[p] = f.tell()
        time.sleep(0.3)


def parse_infra(comp: str, line: str) -> dict | None:
    now = round(time.time(), 3)
    if comp == "postgres":
        m = re.search(r"connection authorized: user=(\S+) database=(\S+) SSL enabled \(protocol=([^,]+)", line)
        if m:
            return {"ts": now, "comp": comp, "kind": "db.login", "lane": "data", "level": "ok", "infra": True,
                    "title": f"Postgres login as {m.group(1)}: client certificate verified ({m.group(3)}), no password"}
        if "certificate authentication failed" in line or "no pg_hba.conf entry" in line:
            return {"ts": now, "comp": comp, "kind": "db.refused", "lane": "data", "level": "deny",
                    "title": "Postgres refused a login: " + line.split("FATAL:", 1)[-1].strip()[:140]}
        if "received SIGHUP" in line:
            return {"ts": now, "comp": comp, "kind": "db.reload", "lane": "identity", "level": "ok",
                    "title": "Postgres reloaded its configuration (rotated SVID from spiffe-helper)"}
        return None
    m = SPIRE_RE.match(line)
    if not m:
        return None
    msg, rest = m.group(3), m.group(4)
    if msg == "Agent attestation request completed":
        return {"ts": now, "comp": comp, "kind": "spire.attest", "lane": "identity", "level": "ok",
                "title": f"Node attestation ({field(rest, 'node_attestor_type')}) accepted: {field(rest, 'agent_id')}"}
    if msg in ("Creating X509-SVID", "Signed X509 SVID", "Renewing X509-SVID"):
        sid = field(rest, "spiffe_id")
        return {"ts": now, "comp": comp, "kind": "spire.sign", "lane": "identity", "level": "info", "infra": True,
                "title": f"SPIRE signed an X.509-SVID{(' for ' + sid) if sid else ''}"}
    if msg.startswith("Bundle refreshed") or msg == "Trust domain is now managed":
        return {"ts": now, "comp": comp, "kind": "spire.bundle", "lane": "identity", "level": "info", "infra": True,
                "title": f"Federated trust bundle refreshed for {field(rest, 'trust_domain')}"}
    return None


# ------------------------------------------------------------------ scenarios
L = str(POC / "local")
SCENARIOS = {
    "login": ("Alice signs in and delegates to the agent", f"bash {L}/agent.sh login --user alice"),
    "approve": ("Dana approves 60,000 to ACME Ltd", f"bash {L}/approve.sh dana ACC-100 'ACME Ltd' 60000"),
    "task": ("Agent pays 60,000 to ACME Ltd for Alice",
             f"bash {L}/agent.sh task --for alice --account ACC-100 --payee 'ACME Ltd' --amount 60000"),
    "overlimit": ("Agent tries 61,000 with the same token",
                  f"bash {L}/agent.sh SendPayment --for alice --account ACC-100 --payee 'ACME Ltd' --amount 61000 --reuse"),
    "otheracct": ("Agent tries Bob's account with Alice's token",
                  f"bash {L}/agent.sh GetBalance --for alice --account ACC-200 --reuse"),
    "stolen": ("Research agent replays a copied token", f"bash {L}/steal.sh"),
    "naive": ("Gateway: naive SpiceDB checks (fastest snapshot)", f"bash {L}/consistency.sh naive"),
    "safe": ("Gateway: safe SpiceDB checks (ZedToken, fully consistent)", f"bash {L}/consistency.sh safe"),
    "withdraw": ("Alice withdraws the agent, which retries 1 s later",
                 f"bash {L}/delegation.sh withdraw alice ACC-100 payments-agent; sleep 1; "
                 f"bash {L}/agent.sh GetBalance --for alice --account ACC-100 --reuse"),
    "restore": ("Alice restores the agent", f"bash {L}/delegation.sh restore alice ACC-100 payments-agent"),
    "revoke": ("IdP revokes Alice's session", f"bash {L}/revoke.sh alice"),
    "reuse": ("Agent reuses its still-valid token",
              f"bash {L}/agent.sh CheckApproval --for alice --account ACC-100 --payee 'ACME Ltd' --amount 60000 --reuse"),
    "newtoken": ("Agent asks for a new token", f"bash {L}/agent.sh GetBalance --for alice --account ACC-100"),
    "leaver": ("HR marks Alice a leaver", f"bash {L}/hr.sh leaver alice"),
    "rehire": ("HR rehires Alice", f"bash {L}/hr.sh rehire alice"),
    "pause": ("Cut the signals stream", f"bash {L}/signals.sh pause"),
    "resume": ("Restore the signals stream", f"bash {L}/signals.sh resume"),
}
running = threading.Lock()


def run_scenario(key: str):
    title, cmd = SCENARIOS[key]
    trace = secrets.token_hex(4)
    push({"ts": round(time.time(), 3), "comp": "console", "kind": "scenario.start", "lane": "console",
          "level": "info", "title": f"▶ {title}", "trace": trace, "detail": {"command": cmd}})
    env = {**os.environ, "TRACE": trace}
    try:
        p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=90, env=env)
        time.sleep(0.8)  # let the components' own events land first, then the result
        for line in (p.stdout + p.stderr).splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                d = {"output": line}
            st = d.get("status")
            lvl = "deny" if d.get("decision") == "Deny" or (isinstance(st, int) and st >= 400) or "error" in d else "ok"
            push({"ts": round(time.time(), 3), "comp": "console", "kind": "scenario.result", "lane": "console",
                  "level": lvl, "trace": trace, "title": summarize(d), "detail": d})
    finally:
        running.release()


def summarize(d: dict) -> str:
    if "output" in d and isinstance(d["output"], str):
        return d["output"][:160]
    if d.get("decision") == "Allow":
        return f"Result: {d.get('tool')} allowed → {json.dumps(d.get('output'))}"
    if d.get("decision") == "Deny":
        return f"Result: denied by {d.get('by')}: {d.get('why') or ', '.join(d.get('policies') or [])}"
    if "signedIn" in d:
        return f"Result: {d['signedIn']} signed in (session {str(d.get('sid'))[:8]}…, scope {d.get('scope')})"
    return "Result: " + json.dumps(d)[:160]


def state() -> dict:
    out = {"paused": (STATE / "signals.paused").exists(), "now": time.time()}
    for name in ("gateway", "signals"):
        try:
            out[name] = json.loads((STATE / f"{name}.json").read_text())
        except Exception:  # noqa: BLE001
            out[name] = None
    return out


# ------------------------------------------------------------------ http
class Handler(BaseHTTPRequestHandler):
    server_version = "poc-console/0.2"

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            html = PAGE.replace("__TOKEN__", TOKEN).replace("__SCENARIOS__", json.dumps(
                {k: v[0] for k, v in SCENARIOS.items()}))
            return self.send(200, html, "text/html; charset=utf-8")
        if self.path == "/state":
            return self.send(200, json.dumps(state()))
        if self.path.startswith("/stream"):
            return self.stream()
        self.send(404, "{}")

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with cv:
            backlog = list(buf)[-600:]
            last = backlog[-1]["n"] if backlog else 0
        try:
            for ev in backlog:
                self.wfile.write(f"data: {json.dumps(ev, default=str)}\n\n".encode())
            self.wfile.flush()
            while True:
                with cv:
                    cv.wait(timeout=10)
                    new = [e for e in buf if e["n"] > last]
                if new:
                    last = new[-1]["n"]
                    for ev in new:
                        self.wfile.write(f"data: {json.dumps(ev, default=str)}\n\n".encode())
                else:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_POST(self):
        m = re.fullmatch(r"/run/(\w+)", self.path)
        if not m or m.group(1) not in SCENARIOS:
            return self.send(404, "{}")
        if self.headers.get("X-Console-Token") != TOKEN:
            return self.send(403, json.dumps({"error": "bad console token"}))
        if not running.acquire(blocking=False):
            return self.send(409, json.dumps({"error": "a scenario is already running"}))
        threading.Thread(target=run_scenario, args=(m.group(1),), daemon=True).start()
        self.send(202, json.dumps({"started": m.group(1)}))


PAGE = (Path(__file__).resolve().parent / "console.html").read_text()

if __name__ == "__main__":
    threading.Thread(target=tail_events, daemon=True).start()
    threading.Thread(target=tail_infra, daemon=True).start()
    print(f"console on http://127.0.0.1:{PORT}  ({datetime.now():%H:%M:%S})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
