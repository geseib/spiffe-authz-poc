"""A small OpenID Connect identity provider for the POC.

  * Authorization code flow, PKCE (S256) required for every client.
  * Password + push-style MFA ("approve on your phone") sign-in, amr=[pwd, mfa].
  * ID tokens and RFC 9068 access tokens (typ at+jwt), ES256, published as JWKS.
  * Sessions with ids (sid). Revoking one pushes a CAEP session-revoked
    event to the signals hub over mTLS, using the IdP's own SPIFFE SVID.

It is deliberately tiny and in-memory: a stand-in for Okta / Entra ID / ADFS.
Demo passwords are "demo" for every user.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.events import emit  # noqa: E402
from common.jose import SigningKey  # noqa: E402
from common.mtls import mtls_call  # noqa: E402
from common.spiffe_tls import SpiffeIdentity  # noqa: E402

COMP = "idp"
PORT = int(os.environ.get("IDP_PORT", "8090"))
ISSUER = os.environ.get("IDP_ISSUER", f"http://127.0.0.1:{PORT}")
SIGNALS_PORT = int(os.environ.get("SIGNALS_PORT", "8446"))
SIGNALS_ID = os.environ.get("SIGNALS_SPIFFE_ID", "spiffe://aws.poc.internal/ns/iam/sa/signals")
ROOT = Path(__file__).resolve().parents[1]
USERS = json.loads((ROOT / "policies" / "cedar" / "entities.json").read_text())["users"]
PASSWORD = "demo"
CLIENTS = {
    "bank-webapp": {"redirect": f"http://127.0.0.1:{os.environ.get('WEBAPP_PORT', '8080')}/callback",
                    "aud": "bank-webapp", "scope": "openid accounts"},
    "payments-agent-app": {"redirect": "http://127.0.0.1:8099/callback",
                           "aud": "payments-agent-app", "scope": "openid payments"},
}

identity = SpiffeIdentity(os.environ["SPIFFE_AGENT_SOCKET"], os.environ["SVID_DIR"])
key = SigningKey(ISSUER)
lock = threading.Lock()
pending: dict[str, dict] = {}   # in-progress sign-ins
codes: dict[str, dict] = {}     # one-time authorization codes
sessions: dict[str, dict] = {}  # sid -> {user, client, created, revoked}


def s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def push_signal(event: dict, trace: str | None = None) -> None:
    try:
        code, resp = mtls_call(identity, SIGNALS_PORT, "POST", "/events", expect_id=SIGNALS_ID,
                               body=event, headers={"X-Trace-Id": trace or ""})
        emit(COMP, "signal.sent", f"Told the signals hub: {event['type']} for {event['subject'].get('user')}",
             level="ok" if code == 202 else "warn", lane="time", trace=trace, status=code, event=event)
    except Exception as e:  # noqa: BLE001
        emit(COMP, "signal.failed", f"Could not reach the signals hub: {e}", level="warn", lane="time", trace=trace)


CSS = """body{font-family:system-ui,sans-serif;background:#f4f5f7;margin:0;color:#111318}
.card{max-width:380px;margin:60px auto;background:#fff;border-radius:14px;padding:26px 28px;border:1px solid #dfe2e8}
h1{font-size:20px;margin:0 0 4px}p{color:#5b6170;font-size:14px}label{display:block;font-size:13px;font-weight:600;margin:12px 0 4px}
input,select{width:100%;padding:10px;border:1px solid #cfd4dc;border-radius:8px;font-size:15px;box-sizing:border-box}
button{margin-top:16px;width:100%;padding:11px;border:0;border-radius:8px;background:#0a5cff;color:#fff;font-weight:700;font-size:15px;cursor:pointer}
button.no{background:#e6e8ec;color:#111318}.phone{font-size:42px;text-align:center}.err{color:#c4161c}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:6px;border-bottom:1px solid #eee;text-align:left}"""


def page(body: str) -> str:
    return f"<!doctype html><meta charset=utf-8><title>Bank IdP</title><style>{CSS}</style><div class=card>{body}</div>"


class Handler(BaseHTTPRequestHandler):
    server_version = "poc-idp/0.2"

    def log_message(self, fmt, *args):
        sys.stderr.write("idp: " + fmt % args + "\n")

    def send(self, code: int, body: str = "", ctype: str = "text/html; charset=utf-8", headers=None):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def json(self, code: int, payload: dict):
        self.send(code, json.dumps(payload), "application/json")

    def form(self) -> dict:
        n = int(self.headers.get("Content-Length", "0") or 0)
        return {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/.well-known/openid-configuration":
            return self.json(200, {
                "issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token", "jwks_uri": f"{ISSUER}/jwks",
                "code_challenge_methods_supported": ["S256"], "response_types_supported": ["code"],
                "id_token_signing_alg_values_supported": ["ES256"]})
        if url.path == "/jwks":
            return self.json(200, key.jwks())
        if url.path == "/health":
            return self.json(200, {"ok": True})
        if url.path == "/authorize":
            return self.authorize(q)
        if url.path == "/admin":
            return self.admin()
        self.send(404, "not found")

    def authorize(self, q: dict):
        client = CLIENTS.get(q.get("client_id", ""))
        if not client or q.get("redirect_uri") != client["redirect"]:
            emit(COMP, "oidc.reject", "Rejected sign-in: unknown client or redirect URI", level="deny", q=q)
            return self.send(400, page("<h1>Bad request</h1><p>Unknown client or redirect URI.</p>"))
        if q.get("response_type") != "code" or q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
            emit(COMP, "oidc.reject", "Rejected sign-in: PKCE (S256) is required", level="deny", q=q)
            return self.send(400, page("<h1>Bad request</h1><p>PKCE with S256 is required.</p>"))
        rid = secrets.token_urlsafe(12)
        with lock:
            pending[rid] = {"client": q["client_id"], "redirect": client["redirect"], "state": q.get("state", ""),
                            "nonce": q.get("nonce", ""), "challenge": q["code_challenge"], "at": time.time()}
        emit(COMP, "oidc.authorize", f"Sign-in started for client {q['client_id']} (code flow + PKCE)",
             lane="identity", client=q["client_id"], code_challenge=q["code_challenge"][:12] + "…")
        opts = "".join(f"<option>{u}</option>" for u in USERS)
        self.send(200, page(f"""<h1>Sign in to the bank</h1><p>Requested by <b>{html.escape(q['client_id'])}</b></p>
<form method=post action=/authorize/login><input type=hidden name=rid value={rid}>
<label>User</label><select name=user>{opts}</select>
<label>Password</label><input name=password type=password value="" placeholder="demo">
<button>Continue</button></form>"""))

    def admin(self):
        rows = "".join(
            f"<tr><td>{html.escape(s['user'])}</td><td><code>{sid[:10]}</code></td><td>{html.escape(s['client'])}</td>"
            f"<td>{'revoked' if s['revoked'] else 'active'}</td><td>"
            + ("" if s["revoked"] else f"<form method=post action=/admin/revoke style=margin:0><input type=hidden name=sid value={sid}><button style='margin:0;padding:4px 8px;width:auto'>Revoke</button></form>")
            + "</td></tr>" for sid, s in sessions.items())
        self.send(200, page(f"<h1>IdP sessions</h1><table><tr><th>User</th><th>sid</th><th>Client</th><th>State</th><th></th></tr>{rows}</table>"))

    # --------------------------------------------------------------- POST
    def do_POST(self):
        url = urlparse(self.path)
        f = self.form()
        if url.path == "/authorize/login":
            return self.login(f)
        if url.path == "/authorize/mfa":
            return self.mfa(f)
        if url.path == "/token":
            return self.token(f)
        if url.path == "/admin/revoke":
            return self.revoke(f)
        self.send(404, "not found")

    def login(self, f: dict):
        req = pending.get(f.get("rid", ""))
        if not req:
            return self.send(400, page("<h1>Expired</h1><p>Start again.</p>"))
        user = f.get("user", "")
        if user not in USERS or f.get("password") != PASSWORD:
            emit(COMP, "oidc.password", f"Wrong password for {user}", level="deny", user=user)
            return self.send(401, page("<h1>Sign in</h1><p class=err>Wrong user or password.</p>"))
        req["user"] = user
        emit(COMP, "oidc.password", f"{user}: password OK, sending MFA push", level="ok", user=user)
        self.send(200, page(f"""<div class=phone>📱</div><h1>Approve on your phone</h1>
<p>We sent a sign-in request to {html.escape(user)}'s phone.</p>
<form method=post action=/authorize/mfa><input type=hidden name=rid value={f['rid']}>
<button name=decision value=approve>Approve (simulated phone)</button>
<button class=no name=decision value=deny>Deny</button></form>"""))

    def mfa(self, f: dict):
        rid = f.get("rid", "")
        with lock:
            req = pending.pop(rid, None)
        if not req or "user" not in req:
            return self.send(400, page("<h1>Expired</h1><p>Start again.</p>"))
        if f.get("decision") != "approve":
            emit(COMP, "oidc.mfa", f"{req['user']} denied the MFA push", level="deny", user=req["user"])
            return self.send(302, "", headers={"Location": req["redirect"] + "?" + urlencode(
                {"error": "access_denied", "state": req["state"]})})
        sid = secrets.token_urlsafe(10)
        code = secrets.token_urlsafe(16)
        with lock:
            sessions[sid] = {"user": req["user"], "client": req["client"], "created": time.time(), "revoked": False}
            codes[code] = {**req, "sid": sid, "exp": time.time() + 60}
        emit(COMP, "oidc.mfa", f"{req['user']} approved MFA; session {sid[:8]}… created, one-time code issued",
             level="ok", user=req["user"], sid=sid, amr=["pwd", "mfa"])
        self.send(302, "", headers={"Location": req["redirect"] + "?" + urlencode({"code": code, "state": req["state"]})})

    def token(self, f: dict):
        with lock:
            c = codes.pop(f.get("code", ""), None)  # one-time use
        if f.get("grant_type") != "authorization_code" or not c or c["exp"] < time.time():
            emit(COMP, "oidc.token", "Token request refused: bad or reused code", level="deny")
            return self.json(400, {"error": "invalid_grant"})
        if f.get("client_id") != c["client"] or f.get("redirect_uri") != c["redirect"]:
            return self.json(400, {"error": "invalid_grant", "error_description": "client or redirect mismatch"})
        if s256(f.get("code_verifier", "")) != c["challenge"]:
            emit(COMP, "oidc.pkce", "PKCE check failed: code_verifier doesn't match the challenge",
                 level="deny", client=c["client"])
            return self.json(400, {"error": "invalid_grant", "error_description": "PKCE verification failed"})
        client = CLIENTS[c["client"]]
        common = {"sub": c["user"], "sid": c["sid"], "amr": ["pwd", "mfa"], "auth_time": int(time.time())}
        id_token = key.sign({**common, "aud": c["client"], "nonce": c["nonce"]}, lifetime=300)
        access = key.sign({**common, "aud": client["aud"], "client_id": c["client"], "scope": client["scope"]},
                          typ="at+jwt", lifetime=3600)
        emit(COMP, "oidc.token", f"PKCE verified; issued ID token and a 60-minute access token to {c['client']} for {c['user']}",
             level="ok", lane="identity", user=c["user"], client=c["client"],
             access_token_claims={**common, "iss": ISSUER, "aud": client["aud"], "scope": client["scope"], "lifetime": "60 min"})
        self.json(200, {"token_type": "Bearer", "access_token": access, "id_token": id_token, "expires_in": 3600})

    def revoke(self, f: dict):
        sids = [f["sid"]] if f.get("sid") else [s for s, v in sessions.items() if v["user"] == f.get("user")]
        trace = f.get("trace") or secrets.token_hex(4)
        for sid in sids:
            s = sessions.get(sid)
            if not s or s["revoked"]:
                continue
            s["revoked"] = True
            emit(COMP, "session.revoked", f"Session {sid[:8]}… for {s['user']} revoked at the IdP",
                 level="deny", lane="time", trace=trace, user=s["user"], sid=sid)
            push_signal({"type": "session-revoked", "subject": {"user": s["user"], "sid": sid},
                         "reason": f.get("reason", "admin")}, trace)
        if self.headers.get("Accept", "").startswith("application/json"):
            return self.json(200, {"revoked": sids})
        self.send(303, "", headers={"Location": "/admin"})


if __name__ == "__main__":
    print(f"idp {ISSUER} (svid {identity.spiffe_id})", flush=True)
    emit(COMP, "service.start", f"Identity provider up at {ISSUER}", level="ok", issuer=ISSUER)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
