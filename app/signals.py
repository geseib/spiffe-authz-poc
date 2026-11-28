"""Signals hub: a small Shared Signals Framework (SSF) transmitter.

  * Transmitters (the IdP for sessions, the HR feed for joiners/leavers) POST
    events here over mTLS; only their SPIFFE IDs are accepted.
  * Each event becomes a signed Security Event Token (SET, RFC 8417) with the
    CAEP / RISC event type, pushed to every receiver over mTLS (RFC 8935 push).
  * Revocations jump the queue (priority lane); a heartbeat (SSF verification
    event) goes out every few seconds so receivers know how fresh they are.
  * Pause the stream by creating $STATE_DIR/signals.paused: deliveries queue
    up and drain in order when the file is removed (delayed, never lost).
"""

from __future__ import annotations

import heapq
import itertools
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.events import emit, short_id  # noqa: E402
from common.facts import (CAEP_SESSION_REVOKED, RISC_ACCOUNT_DISABLED,  # noqa: E402
                          RISC_ACCOUNT_ENABLED, SSF_VERIFICATION)
from common.jose import SigningKey  # noqa: E402
from common.mtls import JsonHandler, MtlsServer, mtls_call  # noqa: E402
from common.spiffe_tls import SpiffeIdentity  # noqa: E402

COMP = "signals"
TD = os.environ.get("TRUST_DOMAIN", "aws.poc.internal")
PORT = int(os.environ.get("SIGNALS_PORT", "8446"))
STATE_DIR = Path(os.environ.get("STATE_DIR", "/tmp"))
PAUSE_FLAG = STATE_DIR / "signals.paused"
HEARTBEAT = float(os.environ.get("SIGNALS_HEARTBEAT", "2"))
TRANSMITTERS = {f"spiffe://{TD}/ns/iam/sa/idp": "idp", f"spiffe://{TD}/ns/hr/sa/hr-feed": "hr"}
# name=spiffe-id@port
RECEIVERS = {}
for item in os.environ.get("SIGNALS_RECEIVERS", "").split(","):
    if item:
        name, rest = item.split("=", 1)
        sid, port = rest.rsplit("@", 1)
        RECEIVERS[name] = {"id": sid, "port": int(port)}
USERS = json.loads((Path(__file__).resolve().parents[1] / "policies" / "cedar" / "entities.json").read_text())["users"]

identity = SpiffeIdentity(os.environ["SPIFFE_AGENT_SOCKET"], os.environ["SVID_DIR"])
key = SigningKey(f"spiffe://{TD}/ns/iam/sa/signals")
state = {"status": {u: "active" for u in USERS}, "revoked": []}
state_lock = threading.Lock()
seq = itertools.count()


class Outbox:
    """Per-receiver priority queue: revocations (priority 0) before heartbeats (2)."""

    def __init__(self, name: str, rid: str, port: int):
        self.name, self.rid, self.port = name, rid, port
        self.q: list = []
        self.cv = threading.Condition()
        self.delivered = 0
        self.last_ok = None
        self.last_err = None
        threading.Thread(target=self.run, daemon=True).start()

    def put(self, prio: int, item: dict):
        with self.cv:
            if item["kind"] == "heartbeat" and any(i[2]["kind"] == "heartbeat" for i in self.q):
                return  # one pending heartbeat is enough
            heapq.heappush(self.q, (prio, next(seq), item))
            self.cv.notify()

    def run(self):
        paused_said = False
        while True:
            with self.cv:
                while not self.q:
                    self.cv.wait()
            if PAUSE_FLAG.exists():
                if not paused_said:
                    emit(COMP, "stream.paused", f"Stream to {self.name} paused: {len(self.q)} event(s) waiting",
                         level="warn", lane="time", receiver=self.name)
                    paused_said = True
                time.sleep(0.5)
                continue
            if paused_said:
                emit(COMP, "stream.resumed", f"Stream to {self.name} resumed: draining {len(self.q)} queued event(s) in order",
                     level="ok", lane="time", receiver=self.name)
                paused_said = False
            with self.cv:
                if not self.q:
                    continue
                entry = heapq.heappop(self.q)  # take it off first; put it back if delivery fails
            prio, _, item = entry
            set_jwt = key.sign({"aud": self.rid, "txn": item.get("trace") or "",
                                "events": {item["uri"]: item["payload"]}}, typ="secevent+jwt", lifetime=600)
            try:
                code, _ = mtls_call(identity, self.port, "POST", "/ssf/events", expect_id=self.rid,
                                    body={"set": set_jwt}, headers={"X-Trace-Id": item.get("trace") or ""}, timeout=5)
                ok = code == 202
            except Exception as e:  # noqa: BLE001
                ok, code = False, str(e)
            if ok:
                self.delivered += 1
                self.last_ok = time.time()
                if item["kind"] != "heartbeat":
                    emit(COMP, "set.delivered",
                         f"Pushed signed {item['kind']} event to {self.name} ({'priority lane' if prio == 0 else 'normal lane'})",
                         level="ok", lane="time", trace=item.get("trace"), receiver=self.name,
                         eventType=item["uri"], subject=item["payload"].get("subject"),
                         queuedForSeconds=round(time.time() - item["at"], 2))
            else:
                self.last_err = str(code)
                with self.cv:
                    heapq.heappush(self.q, entry)
                time.sleep(1)


outboxes = {n: Outbox(n, r["id"], r["port"]) for n, r in RECEIVERS.items()}


def broadcast(kind: str, uri: str, payload: dict, prio: int, trace: str | None = None):
    item = {"kind": kind, "uri": uri, "payload": payload, "trace": trace, "at": time.time()}
    for ob in outboxes.values():
        ob.put(prio, item)


def heartbeats():
    while True:
        broadcast("heartbeat", SSF_VERIFICATION, {"state": str(int(time.time()))}, 2)
        write_state()
        time.sleep(HEARTBEAT)


def write_state():
    snap = {"paused": PAUSE_FLAG.exists(), "updated": time.time(),
            "receivers": {n: {"queued": len(o.q), "delivered": o.delivered,
                              "lastDeliveredAgo": round(time.time() - o.last_ok, 1) if o.last_ok else None,
                              "lastError": o.last_err} for n, o in outboxes.items()},
            "facts": state}
    tmp = STATE_DIR / ".signals.json"
    tmp.write_text(json.dumps(snap))
    os.replace(tmp, STATE_DIR / "signals.json")


class Handler(JsonHandler):
    name = COMP

    def do_GET(self):
        if self.path == "/jwks":
            return self.reply(200, key.jwks())
        if self.path == "/snapshot":
            if self.peer_id() not in {r["id"] for r in RECEIVERS.values()}:
                return self.reply(403, {"error": "not a receiver"})
            with state_lock:
                return self.reply(200, state)
        self.reply(404, {})

    def do_POST(self):
        if self.path != "/events":
            return self.reply(404, {})
        who = TRANSMITTERS.get(self.peer_id() or "")
        trace = self.headers.get("X-Trace-Id") or None
        if not who:
            emit(COMP, "event.rejected", f"Rejected an event from {self.peer_id()}: not a known transmitter",
                 level="deny", lane="time", trace=trace)
            return self.reply(403, {"error": "not a transmitter"})
        ev = self.json_body()
        subj = ev.get("subject", {})
        user = subj.get("user")
        if ev.get("type") == "session-revoked" and who == "idp":
            with state_lock:
                state["revoked"].append(subj.get("sid"))
            uri, payload, prio = CAEP_SESSION_REVOKED, {
                "subject": {"format": "complex", "user": user, "session": subj.get("sid")},
                "event_timestamp": int(time.time()), "initiating_entity": "admin",
                "reason_admin": {"en": ev.get("reason", "revoked")}}, 0
        elif ev.get("type") == "user-status" and who == "hr" and ev.get("status") in ("leaver", "active"):
            with state_lock:
                state["status"][user] = ev["status"]
            leaver = ev["status"] == "leaver"
            uri = RISC_ACCOUNT_DISABLED if leaver else RISC_ACCOUNT_ENABLED
            payload, prio = {"subject": {"format": "complex", "user": user}, "event_timestamp": int(time.time())}, 0 if leaver else 1
        else:
            return self.reply(400, {"error": "unsupported event for this transmitter"})
        emit(COMP, "event.received", f"{who} reported {ev['type']} for {user}; fanning out to {len(outboxes)} receiver(s)",
             level="warn" if prio == 0 else "info", lane="time", trace=trace, transmitter=who, event=ev,
             lane_name="priority" if prio == 0 else "normal")
        broadcast(ev["type"], uri, payload, prio, trace)
        self.reply(202, {"accepted": True})


if __name__ == "__main__":
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    print(f"signals hub {identity.spiffe_id} on {PORT}; receivers: {', '.join(RECEIVERS)}", flush=True)
    emit(COMP, "service.start", f"Signals hub up; pushing to {', '.join(short_id(r['id']) for r in RECEIVERS.values())}",
         level="ok", lane="time", receivers=RECEIVERS)
    threading.Thread(target=heartbeats, daemon=True).start()
    MtlsServer(("127.0.0.1", PORT), Handler, identity, [TD]).serve_forever()
