"""A local fact cache fed by the signals hub (a CAEP/SSF receiver).

Facts arrive as signed Security Event Tokens (SETs) pushed over mTLS, plus a
heartbeat (SSF verification event) every few seconds. The cache never asks
anyone at request time; it answers from memory and reports how old its view is.

Staleness: the age of a fact is the time since we last heard from the stream
(an event or a heartbeat). If that age is over an action's budget, the fact is
withheld ("unknown"), so permits that require it can't match: fail closed.
"""

from __future__ import annotations

import threading
import time

CAEP_SESSION_REVOKED = "https://schemas.openid.net/secevent/caep/event-type/session-revoked"
RISC_ACCOUNT_DISABLED = "https://schemas.openid.net/secevent/risc/event-type/account-disabled"
RISC_ACCOUNT_ENABLED = "https://schemas.openid.net/secevent/risc/event-type/account-enabled"
SSF_VERIFICATION = "https://schemas.openid.net/secevent/ssf/event-type/verification"

SHORT = {CAEP_SESSION_REVOKED: "session-revoked", RISC_ACCOUNT_DISABLED: "account-disabled",
         RISC_ACCOUNT_ENABLED: "account-enabled", SSF_VERIFICATION: "heartbeat"}


class Facts:
    def __init__(self):
        self.lock = threading.Lock()
        self.status: dict[str, str] = {}       # user -> active | leaver
        self.revoked: dict[str, float] = {}    # sid -> when we learned it
        self.last_heard = 0.0
        self.events = 0

    def load_snapshot(self, snap: dict) -> None:
        with self.lock:
            self.status.update(snap.get("status", {}))
            for sid in snap.get("revoked", []):
                self.revoked.setdefault(sid, time.time())
            self.last_heard = time.time()

    def apply(self, set_claims: dict) -> list[str]:
        """Apply one verified SET; returns the short event names it carried."""
        names = []
        with self.lock:
            self.last_heard = time.time()
            for uri, ev in (set_claims.get("events") or {}).items():
                names.append(SHORT.get(uri, uri))
                subj = ev.get("subject", {})
                if uri == CAEP_SESSION_REVOKED and subj.get("session"):
                    self.revoked[subj["session"]] = time.time()
                elif uri == RISC_ACCOUNT_DISABLED and subj.get("user"):
                    self.status[subj["user"]] = "leaver"
                elif uri == RISC_ACCOUNT_ENABLED and subj.get("user"):
                    self.status[subj["user"]] = "active"
            if names and names != ["heartbeat"]:
                self.events += 1
        return names

    def age(self) -> float:
        return time.time() - self.last_heard if self.last_heard else float("inf")

    def subject(self, user: str, sid: str, budget: float) -> dict:
        """What the decision may rely on for this person, given a staleness budget."""
        with self.lock:
            age = self.age()
            fresh = age <= budget
            status = self.status.get(user, "unknown")
            session = "revoked" if sid in self.revoked else "active"
        out = {"status": status if fresh else "unknown", "session": session, "factAgeSeconds": round(age, 1),
               "budgetSeconds": budget, "fresh": fresh}
        # A revocation we already hold is never withheld: it can only deny.
        if not fresh and session != "revoked":
            out["session"] = "unknown"
        return out

    def view(self) -> dict:
        with self.lock:
            return {"status": dict(self.status), "revokedSessions": [s[:8] + "…" for s in self.revoked],
                    "ageSeconds": round(self.age(), 1) if self.last_heard else None, "events": self.events}
