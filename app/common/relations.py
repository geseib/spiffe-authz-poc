"""Tiny client for SpiceDB's HTTP API (the JSON gateway in front of its gRPC API).

Only what the POC needs: check a permission at a chosen consistency level, and
write or delete one relationship. Every write returns a ZedToken: an opaque
marker for "the relationship data as of this write". Passing it back as
at_least_as_fresh makes SpiceDB answer from data no older than that write.

Production notes: run SpiceDB with TLS (or behind an mTLS sidecar; SpiceDB
authenticates callers with preshared keys, not SPIFFE certificates) and a
durable datastore (Postgres, CockroachDB or Spanner). The POC uses the
in-memory datastore on loopback.
"""
import json
import os
import time
import urllib.request

URL = os.environ.get("SPICEDB_URL", "http://127.0.0.1:8447")
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def agent_id(spiffe_id: str) -> str:
    """spiffe://aws.poc.internal/ns/bank/sa/payments-agent -> aws_poc_internal/ns/bank/sa/payments-agent"""
    return spiffe_id.removeprefix("spiffe://").replace(".", "_")


class SpiceDB:
    def __init__(self, key_file: str | None = None, timeout: float = 2.0):
        path = key_file or os.environ["SPICEDB_KEY_FILE"]
        with open(path) as f:
            self.key = f.read().strip()
        self.timeout = timeout

    def _call(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(URL + path, json.dumps(body).encode(),
                                     {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        with _opener.open(req, timeout=self.timeout) as r:
            return json.loads(r.read())

    @staticmethod
    def consistency(mode: str, zedtoken: str | None = None) -> dict:
        if mode == "fully_consistent":
            return {"fullyConsistent": True}
        if mode == "at_least_as_fresh":
            if not zedtoken:
                raise ValueError("at_least_as_fresh needs a ZedToken")
            return {"atLeastAsFresh": {"token": zedtoken}}
        return {"minimizeLatency": True}

    def check(self, resource: tuple[str, str], permission: str, subject: tuple[str, str],
              mode: str = "minimize_latency", zedtoken: str | None = None) -> dict:
        """Returns {"allowed": bool, "checkedAt": zedtoken, "consistency": mode, "ms": float}."""
        t0 = time.perf_counter()
        r = self._call("/v1/permissions/check", {
            "consistency": self.consistency(mode, zedtoken),
            "resource": {"objectType": resource[0], "objectId": resource[1]},
            "permission": permission,
            "subject": {"object": {"objectType": subject[0], "objectId": subject[1]}},
        })
        return {"allowed": r.get("permissionship") == "PERMISSIONSHIP_HAS_PERMISSION",
                "checkedAt": (r.get("checkedAt") or {}).get("token"), "consistency": mode,
                "ms": round((time.perf_counter() - t0) * 1000, 1)}

    def write(self, op: str, resource: tuple[str, str], relation: str, subject: tuple[str, str]) -> str:
        """op: "TOUCH" (create or keep) or "DELETE". Returns the ZedToken of the write."""
        r = self._call("/v1/relationships/write", {"updates": [{
            "operation": "OPERATION_" + op,
            "relationship": {"resource": {"objectType": resource[0], "objectId": resource[1]},
                             "relation": relation,
                             "subject": {"object": {"objectType": subject[0], "objectId": subject[1]}}}}]})
        return r["writtenAt"]["token"]

    def write_schema(self, schema: str) -> str:
        return self._call("/v1/schema/write", {"schema": schema})["writtenAt"]["token"]
