"""A stand-in for an AI payments agent.

It holds no secrets and has no database access. A person signs in once and
grants it the payments scope; for each task the agent exchanges that token
(plus its own JWT-SVID) at the token service for a 5-minute token bound to its
certificate, then calls the tool gateway over mTLS with that token.

  agent.py login --user alice                       # person signs in (OIDC + PKCE + MFA)
  agent.py task --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
                                                    # balance, approval check, payment: one token
  agent.py GetBalance --for alice --account ACC-100 [--reuse] [--token-file F]
  agent.py SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000

Exit code: 0 = allowed, 3 = denied, 1 = error.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.browser import Browser, idp_sign_in, pkce_pair  # noqa: E402
from common.events import emit, short_id  # noqa: E402
from common.jose import peek  # noqa: E402
from common.mtls import mtls_call  # noqa: E402
from common.spiffe_tls import SpiffeIdentity  # noqa: E402

TD = os.environ.get("TRUST_DOMAIN", "aws.poc.internal")
IDP = os.environ.get("IDP_ISSUER", "http://127.0.0.1:8090")
GATEWAY_ID = os.environ.get("GATEWAY_SPIFFE_ID", f"spiffe://{TD}/ns/bank/sa/tool-gateway")
STS_ID = os.environ.get("STS_SPIFFE_ID", f"spiffe://{TD}/ns/iam/sa/token-service")
GATEWAY_PORT = int(os.environ.get("GATEWAY_PORT", "8444"))
STS_PORT = int(os.environ.get("STS_PORT", "8445"))
CLIENT_ID = "payments-agent-app"
REDIRECT = "http://127.0.0.1:8099/callback"
HOME = Path(os.environ.get("SVID_DIR") or "/tmp/agent")
COMP = os.environ.get("COMPONENT", "agent")
TRACE = os.environ.get("TRACE") or secrets.token_hex(4)


def out(obj: dict) -> None:
    print(json.dumps(obj, indent=None))


# ------------------------------------------------------------------ sign-in
def login(user: str, mfa: str) -> int:
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(8)
    emit(COMP, "oidc.start", f"{user} asked to delegate to the agent: opening the IdP (code flow, PKCE S256)",
         lane="identity", trace=TRACE, user=user, code_challenge=challenge[:12] + "…")
    url = IDP + "/authorize?" + urlencode({
        "response_type": "code", "client_id": CLIENT_ID, "redirect_uri": REDIRECT, "scope": "openid payments",
        "state": state, "nonce": secrets.token_urlsafe(8), "code_challenge": challenge, "code_challenge_method": "S256"})
    back = idp_sign_in(Browser(), url, user, mfa=mfa)
    q = {k: v[0] for k, v in parse_qs(urlparse(back).query).items()}
    if q.get("state") != state or "code" not in q:
        out({"error": q.get("error", "sign-in failed")})
        return 3
    req = urllib.request.Request(IDP + "/token", data=urlencode({
        "grant_type": "authorization_code", "code": q["code"], "redirect_uri": REDIRECT,
        "client_id": CLIENT_ID, "code_verifier": verifier}).encode())
    with urllib.request.urlopen(req, timeout=5) as r:
        tok = json.loads(r.read())
    path = HOME / f"{user}.access_token"
    path.write_text(tok["access_token"])
    os.chmod(path, 0o600)
    claims = peek(tok["access_token"])
    emit(COMP, "oidc.done", f"Agent holds {user}'s access token (60 min, scope payments); it will never send it to a tool",
         level="ok", lane="identity", trace=TRACE, claims={k: claims.get(k) for k in ("iss", "sub", "aud", "scope", "sid", "amr")})
    out({"signedIn": user, "sid": claims.get("sid"), "scope": claims.get("scope")})
    return 0


# ------------------------------------------------------------------ token exchange
def exchange(ident: SpiffeIdentity, user: str, details: list[dict]) -> str:
    subject = (HOME / f"{user}.access_token").read_text().strip()
    actor = ident.jwt_svid(STS_ID)
    emit(COMP, "exchange.ask", f"Asking the token service for a task token: {describe(details)}", lane="identity",
         trace=TRACE, actor_jwt_svid_claims={k: v for k, v in peek(actor).items() if k in ("sub", "aud", "exp")},
         authorization_details=details)
    code, resp = mtls_call(ident, STS_PORT, "POST", "/token", expect_id=STS_ID, headers={"X-Trace-Id": TRACE}, form={
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token": subject, "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "actor_token": actor, "actor_token_type": "urn:ietf:params:oauth:token-type:jwt",
        "audience": "payments-gateway", "authorization_details": json.dumps(details)})
    if code != 200:
        raise PermissionError(resp.get("error_description") or resp.get("error") or str(code))
    token = resp["access_token"]
    (HOME / "last.token").write_text(token)
    return token


def describe(details: list[dict]) -> str:
    d = details[0]
    if d["type"] == "payment":
        return f"pay {d['creditor']} up to {int(d['max']):,} from {d['account']}"
    return f"read {d['account']}"


def call(ident: SpiffeIdentity, tool: str, token: str, inp: dict) -> tuple[int, dict]:
    return mtls_call(ident, GATEWAY_PORT, "POST", f"/tools/{tool}", expect_id=GATEWAY_ID,
                     body={"input": inp}, headers={"Authorization": f"Bearer {token}", "X-Trace-Id": TRACE})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["login", "task", "GetBalance", "CheckApproval", "SendPayment"])
    ap.add_argument("--user")
    ap.add_argument("--mfa", default="approve")
    ap.add_argument("--for", dest="person")
    ap.add_argument("--account")
    ap.add_argument("--payee")
    ap.add_argument("--amount", type=int)
    ap.add_argument("--task-max", type=int, help="delegated maximum (default: --amount)")
    ap.add_argument("--reuse", action="store_true", help="reuse the last task token instead of exchanging")
    ap.add_argument("--token-file", help="present this token (e.g. one copied from another agent)")
    a = ap.parse_args()
    HOME.mkdir(parents=True, exist_ok=True)
    if a.cmd == "login":
        return login(a.user, a.mfa)

    ident = SpiffeIdentity(os.environ["SPIFFE_AGENT_SOCKET"], str(HOME / "svid"))
    if a.payee and a.amount is not None:
        details = [{"type": "payment", "account": a.account, "creditor": a.payee, "max": a.task_max or a.amount}]
    else:
        details = [{"type": "account_read", "account": a.account}]

    try:
        if a.token_file:
            token = Path(a.token_file).read_text().strip()
            emit(COMP, "token.replay", f"{short_id(ident.spiffe_id)} presents a token it did not get from the token service",
                 level="warn", lane="identity", trace=TRACE, claims=peek(token))
        elif a.reuse and (HOME / "last.token").exists():
            token = (HOME / "last.token").read_text().strip()
            emit(COMP, "token.reuse", "Reusing the task token issued earlier", lane="identity", trace=TRACE,
                 claims={k: v for k, v in peek(token).items() if k in ("sub", "act", "exp", "jti")})
        else:
            token = exchange(ident, a.person, details)
    except PermissionError as e:
        out({"agent": ident.spiffe_id, "status": 400, "decision": "Deny", "by": "token-service", "why": str(e)})
        return 3

    steps = ["GetBalance", "CheckApproval", "SendPayment"] if a.cmd == "task" else [a.cmd]
    rc = 0
    for tool in steps:
        inp = {"account": a.account}
        if tool != "GetBalance":
            inp.update(payee=a.payee, amount=a.amount)
        code, resp = call(ident, tool, token, inp)
        # Our certificate rotated since the token was bound to it: exchange again (RFC 8705 §6.3).
        if code == 401 and "different certificate" in resp.get("why", "") and not a.token_file:
            emit(COMP, "token.rebind", "Certificate rotated since the token was issued: exchanging again",
                 level="warn", lane="identity", trace=TRACE)
            token = exchange(ident, a.person, details)
            code, resp = call(ident, tool, token, inp)
        out({"agent": ident.spiffe_id, "tool": tool, "status": code, **resp})
        if code != 200:
            rc = 3 if code in (401, 403) else 1
            break
        if tool == "CheckApproval" and not resp.get("output", {}).get("approved") and a.cmd == "task":
            out({"note": "no approval yet: ask an approver, then run the task again"})
            rc = 3
            break
    ident.source.close()
    return rc


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        out({"error": str(e)})
        sys.exit(1)
