"""Token service: OAuth 2.0 Token Exchange (RFC 8693) for agents.

An agent trades a person's access token for a narrow, short-lived token it
may use for one task. The call is made over mTLS with the agent's X.509-SVID,
and the new token is bound to that certificate (RFC 8705 cnf x5t#S256).

Checks, in order (each one is a console event):
  1. Caller is authenticated by mTLS (its SPIFFE ID).
  2. subject_token: the person's IdP access token (typ at+jwt, right audience, scope).
  3. actor_token: a JWT-SVID for this service; its SPIFFE ID must equal the mTLS caller.
  4. Delegation policy: may this workload act for people, for these task types?
  5. Live facts from the signals hub: person active, session not revoked
     (revoke at the issuer first, so revoked people get no new tokens).
  6. authorization_details: within the limits for each task type.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.events import emit, short_id  # noqa: E402
from common.jose import JwksCache, SigningKey, cert_thumbprint  # noqa: E402
from common.mtls import JsonHandler, MtlsServer  # noqa: E402
from common.receiver import SignalsReceiver  # noqa: E402
from common.relations import SpiceDB, agent_id  # noqa: E402
from common.spiffe_tls import SpiffeIdentity  # noqa: E402

COMP = "sts"
TD = os.environ.get("TRUST_DOMAIN", "aws.poc.internal")
PORT = int(os.environ.get("STS_PORT", "8445"))
IDP = os.environ.get("IDP_ISSUER", "http://127.0.0.1:8090")
TOKEN_LIFETIME = int(os.environ.get("EXCHANGED_TOKEN_SECONDS", "300"))
FACT_BUDGET = float(os.environ.get("STS_FACT_BUDGET", "30"))
TE_GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"
AT_TYPE = "urn:ietf:params:oauth:token-type:access_token"
JWT_TYPE = "urn:ietf:params:oauth:token-type:jwt"

# Who may act for people, toward which service, for which task types.
DELEGATION = {
    f"spiffe://{TD}/ns/bank/sa/payments-agent": {"client": "payments-agent-app", "audiences": ["payments-gateway"],
                                                "types": {"payment": {"max": 100_000}, "account_read": {}}},
    f"spiffe://{TD}/ns/bank/sa/research-agent": {"client": "payments-agent-app", "audiences": ["payments-gateway"],
                                                "types": {"account_read": {}}},
}

rels = SpiceDB()
identity = SpiffeIdentity(os.environ["SPIFFE_AGENT_SOCKET"], os.environ["SVID_DIR"])
key = SigningKey(f"spiffe://{TD}/ns/iam/sa/token-service")


def idp_jwks():
    with urllib.request.urlopen(IDP + "/jwks", timeout=5) as r:
        return json.loads(r.read())


idp_keys = JwksCache(IDP, idp_jwks)
signals = SignalsReceiver(COMP, identity)


class Refused(Exception):
    def __init__(self, error: str, why: str, **detail):
        super().__init__(why)
        self.error, self.why, self.detail = error, why, detail


class Handler(JsonHandler):
    name = COMP

    def do_GET(self):
        if self.path == "/jwks":
            return self.reply(200, key.jwks())
        self.reply(404, {})

    def do_POST(self):
        trace = self.headers.get("X-Trace-Id") or None
        if self.path == "/ssf/events":
            code, payload = signals.handle(self.peer_id(), self.json_body(), trace)
            return self.reply(code, payload)
        if self.path != "/token":
            return self.reply(404, {})
        try:
            self.reply(200, self.exchange(self.form_body(), trace))
        except Refused as r:
            emit(COMP, "exchange.refused", f"Token exchange refused: {r.why}", level="deny", lane="identity",
                 trace=trace, error=r.error, **r.detail)
            self.reply(400, {"error": r.error, "error_description": r.why})

    def exchange(self, f: dict, trace: str | None) -> dict:
        caller = self.peer_id()
        der = self.peer_cert_der()
        emit(COMP, "exchange.request", f"Token exchange requested over mTLS by {short_id(caller)}",
             lane="identity", trace=trace, caller=caller,
             request={k: (v[:24] + "…" if k.endswith("_token") else v) for k, v in f.items()})
        if f.get("grant_type") != TE_GRANT:
            raise Refused("unsupported_grant_type", "not a token-exchange request")
        if f.get("subject_token_type") != AT_TYPE or f.get("actor_token_type") != JWT_TYPE:
            raise Refused("invalid_request", "subject_token_type and actor_token_type are required")

        # 2. Who is the person? (their IdP access token)
        try:
            subj = idp_keys.verify(f.get("subject_token", ""), audience="payments-agent-app", typ="at+jwt")
        except Exception as e:  # noqa: BLE001
            raise Refused("invalid_grant", f"subject token rejected: {e}") from None
        if "payments" not in subj.get("scope", "").split():
            raise Refused("invalid_scope", "the person did not grant the payments scope")
        emit(COMP, "exchange.subject", f"Subject token OK: {subj['sub']} (signed by the IdP, MFA, scope payments)",
             level="ok", lane="identity", trace=trace, sub=subj["sub"], sid=subj["sid"], amr=subj.get("amr"))

        # 3. Who is the actor? Its JWT-SVID must name the same workload as the mTLS certificate.
        try:
            actor = identity.validate_jwt_svid(f.get("actor_token", ""), identity.spiffe_id)
        except Exception as e:  # noqa: BLE001
            raise Refused("invalid_grant", f"actor token rejected: {e}") from None
        if actor != caller:
            raise Refused("invalid_grant", f"actor token is for {short_id(actor)} but the mTLS caller is {short_id(caller)}")
        emit(COMP, "exchange.actor", f"Actor token OK: JWT-SVID for {short_id(actor)}, signed by SPIRE, matches the mTLS caller",
             level="ok", lane="identity", trace=trace, actor=actor)

        # 4. Delegation policy
        rule = DELEGATION.get(actor)
        audience = f.get("audience", "")
        if not rule or audience not in rule["audiences"] or subj.get("client_id") != rule["client"]:
            raise Refused("unauthorized_client", f"{short_id(actor)} may not act for people toward {audience!r}")

        # 5. Live facts: revoke at the issuer first
        facts = signals.facts.subject(subj["sub"], subj["sid"], FACT_BUDGET)
        if facts["session"] != "active" or facts["status"] != "active":
            raise Refused("invalid_grant", f"{subj['sub']} is not allowed new tokens right now "
                          f"(status {facts['status']}, session {facts['session']}, facts {facts['factAgeSeconds']} s old)",
                          facts=facts)

        # 6. Task scope
        try:
            details = json.loads(f.get("authorization_details", "[]"))
        except json.JSONDecodeError:
            raise Refused("invalid_authorization_details", "authorization_details is not JSON") from None
        if not details:
            raise Refused("invalid_authorization_details", "ask for a specific task")
        for d in details:
            limits = rule["types"].get(d.get("type"))
            if limits is None:
                raise Refused("invalid_authorization_details", f"{short_id(actor)} may not request {d.get('type')!r} tasks")
            if d["type"] == "payment" and (int(d.get("max", 0)) <= 0 or int(d["max"]) > limits["max"] or not d.get("creditor")):
                raise Refused("invalid_authorization_details", f"payment tasks need a creditor and max ≤ {limits['max']:,}")
            if not d.get("account"):
                raise Refused("invalid_authorization_details", "task must name an account")

        # 7. Standing authorization (SpiceDB, newest data): has each account's owner authorized this agent?
        for acct in sorted({d["account"] for d in details}):
            try:
                r = rels.check(("account", acct), "agent_may_act", ("agent", agent_id(actor)), "fully_consistent")
            except Exception as e:  # noqa: BLE001
                raise Refused("temporarily_unavailable", f"relationship store unreachable ({type(e).__name__})") from None
            if not r["allowed"]:
                raise Refused("access_denied", f"the owner of {acct} has not authorized {short_id(actor)} (SpiceDB)")
            emit(COMP, "exchange.relationship", f"SpiceDB: {short_id(actor)} is authorized on {acct} (newest data, {r['ms']} ms)",
                 level="ok", lane="policy", trace=trace, account=acct, consistency="fully_consistent", checkedAt=r["checkedAt"])

        claims = {"sub": subj["sub"], "act": {"sub": actor}, "aud": audience, "sid": subj["sid"],
                  "client_id": rule["client"], "authorization_details": details,
                  "cnf": {"x5t#S256": cert_thumbprint(der)}}
        token = key.sign(claims, typ="at+jwt", lifetime=TOKEN_LIFETIME)
        emit(COMP, "exchange.issued",
             f"Issued a {TOKEN_LIFETIME // 60}-minute token: {subj['sub']} via {short_id(actor)}, one task, bound to the agent's certificate",
             level="ok", lane="identity", trace=trace,
             claims={**claims, "iss": key.issuer, "exp": f"now + {TOKEN_LIFETIME} s"}, factsUsed=facts)
        return {"access_token": token, "issued_token_type": AT_TYPE, "token_type": "Bearer",
                "expires_in": TOKEN_LIFETIME}


if __name__ == "__main__":
    print(f"token service {identity.spiffe_id} on {PORT}", flush=True)
    emit(COMP, "service.start", "Token service up (RFC 8693 token exchange, mTLS-bound tokens)", level="ok")
    MtlsServer(("127.0.0.1", PORT), Handler, identity, [TD]).serve_forever()
