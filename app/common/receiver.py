"""Receiver side of the signals stream, shared by the token service and gateway."""

from __future__ import annotations

import os
import threading
import time

from .events import emit
from .facts import Facts
from .jose import JwksCache
from .mtls import mtls_call
from .spiffe_tls import SpiffeIdentity

TD = os.environ.get("TRUST_DOMAIN", "aws.poc.internal")
HUB_ID = os.environ.get("SIGNALS_SPIFFE_ID", f"spiffe://{TD}/ns/iam/sa/signals")
HUB_PORT = int(os.environ.get("SIGNALS_PORT", "8446"))


class SignalsReceiver:
    def __init__(self, comp: str, identity: SpiffeIdentity):
        self.comp = comp
        self.identity = identity
        self.facts = Facts()
        self.keys = JwksCache(HUB_ID, lambda: mtls_call(identity, HUB_PORT, "GET", "/jwks", expect_id=HUB_ID)[1])
        threading.Thread(target=self._bootstrap, daemon=True).start()

    def _bootstrap(self):
        for _ in range(60):
            try:
                code, snap = mtls_call(self.identity, HUB_PORT, "GET", "/snapshot", expect_id=HUB_ID)
                if code == 200:
                    self.facts.load_snapshot(snap)
                    emit(self.comp, "facts.snapshot", "Loaded the current facts snapshot from the signals hub",
                         level="ok", lane="time", snapshot=snap)
                    return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(1)

    def handle(self, peer: str | None, body: dict, trace: str | None) -> tuple[int, dict]:
        if peer != HUB_ID:
            emit(self.comp, "set.rejected", f"Refused a pushed event from {peer}: not the signals hub",
                 level="deny", lane="time", trace=trace)
            return 403, {"error": "not the signals hub"}
        try:
            claims = self.keys.verify(body.get("set", ""), audience=self.identity.spiffe_id, typ="secevent+jwt")
        except Exception as e:  # noqa: BLE001
            emit(self.comp, "set.rejected", f"Refused a pushed event: {e}", level="deny", lane="time", trace=trace)
            return 400, {"error": str(e)}
        names = self.facts.apply(claims)
        if names != ["heartbeat"]:
            ev = next(iter(claims["events"].values()))
            emit(self.comp, "set.applied", f"Verified SET and updated local facts: {', '.join(names)} for "
                 f"{ev.get('subject', {}).get('user')}", level="warn", lane="time", trace=trace or claims.get("txn"),
                 events=claims["events"], facts=self.facts.view())
        return 202, {}
