"""Bank web app (runs in the "aws" trust domain).

* Connects to Postgres in the "gcp" trust domain with its own SPIFFE SVID:
  no database password exists anywhere.
* Authorizes every human action with embedded Cedar.
* Shows the live workload identity, the database link and the agent decision log.

Humans sign in through the IdP with the OpenID Connect authorization code
flow and PKCE; the ID token is verified against the IdP's JWKS. The user
entity (role, desk) still comes from the demo entity feed.
"""

from __future__ import annotations

import html
import json
import os
import secrets
import sys
import time
import urllib.request
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.browser import pkce_pair  # noqa: E402
from common.cedar_pdp import CedarPdp  # noqa: E402
from common.events import emit  # noqa: E402
from common.jose import JwksCache  # noqa: E402
from common.relations import SpiceDB, agent_id  # noqa: E402
from common.spiffe_tls import SpiffeIdentity  # noqa: E402

CFG = {
    "agent_socket": os.environ["SPIFFE_AGENT_SOCKET"],
    "workdir": os.environ["SVID_DIR"],
    "listen": (os.environ.get("WEBAPP_BIND", "127.0.0.1"), int(os.environ.get("WEBAPP_PORT", "8080"))),
    "pg_host": os.environ.get("PG_HOST", "postgres.gcp.poc.internal"),
    "pg_hostaddr": os.environ.get("PG_HOSTADDR", "127.0.0.1"),
    "pg_port": int(os.environ.get("PG_PORT", "5433")),
    "pg_domain": os.environ.get("PG_TRUST_DOMAIN", "gcp.poc.internal"),
    "decision_log": os.environ.get("DECISION_LOG", ""),
    "idp": os.environ.get("IDP_ISSUER", "http://127.0.0.1:8090"),
}
COMP = "webapp"
CLIENT_ID = "bank-webapp"
REDIRECT = f"http://127.0.0.1:{CFG['listen'][1]}/callback"
rels = SpiceDB()
TD = os.environ.get("TRUST_DOMAIN", "aws.poc.internal")
AGENTS = {"payments-agent": f"spiffe://{TD}/ns/bank/sa/payments-agent",
          "research-agent": f"spiffe://{TD}/ns/bank/sa/research-agent"}
PENDING: dict[str, dict] = {}   # state -> {verifier, nonce}
SESSIONS: dict[str, dict] = {}  # session cookie -> {user, sid, amr}


def idp_get(path: str) -> dict:
    with urllib.request.urlopen(CFG["idp"] + path, timeout=5) as r:
        return json.loads(r.read())


idp_keys = JwksCache(CFG["idp"], lambda: idp_get("/jwks"))

identity = SpiffeIdentity(CFG["agent_socket"], CFG["workdir"])
cedar = CedarPdp()
USERS = list(cedar.directory["users"])


def db():
    return psycopg.connect(**identity.postgres_conninfo(
        host=CFG["pg_host"], hostaddr=CFG["pg_hostaddr"], port=CFG["pg_port"],
        dbname="bank", user="bank_webapp", server_domain=CFG["pg_domain"]))


def esc(v) -> str:
    return html.escape(str(v))


CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#f6f7f9;color:#1d2433}
header{background:#14213d;color:#fff;padding:14px 28px;display:flex;justify-content:space-between;align-items:center}
header a{color:#cfd8ea;margin-left:10px;text-decoration:none}header a.me{color:#fff;font-weight:600;text-decoration:underline}
main{max-width:1100px;margin:0 auto;padding:20px 28px;display:grid;grid-template-columns:1fr 1fr;gap:18px}
section{background:#fff;border:1px solid #dde2ea;border-radius:8px;padding:16px 18px}
section.wide{grid-column:1/3}h2{font-size:15px;margin:0 0 10px}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{text-align:left;padding:6px 8px;border-bottom:1px solid #eef1f5}
th{color:#5a6475;font-weight:600}code{font-size:12px;background:#eef1f5;padding:1px 4px;border-radius:4px}
.ok{color:#1a7f37;font-weight:600}.no{color:#c62828;font-weight:600}.muted{color:#6b7385;font-size:12px}
.flash{grid-column:1/3;padding:10px 14px;border-radius:8px}.flash.ok{background:#e6f4ea}.flash.no{background:#fdecea}
input{padding:6px;border:1px solid #cdd3dd;border-radius:6px;margin-right:6px}button{padding:6px 12px;border:0;border-radius:6px;background:#14213d;color:#fff}
"""


def page(sess: dict, flash: tuple[bool, str] | None) -> str:
    user = sess["user"]
    who = cedar.directory["users"][user]
    parts = []

    # Workload identity
    parts.append(f"""<section><h2>Workload identity (from SPIRE)</h2><table>
<tr><th>SPIFFE ID</th><td><code>{esc(identity.spiffe_id)}</code></td></tr>
<tr><th>SVID serial</th><td><code>{esc(identity.serial)}</code></td></tr>
<tr><th>Expires</th><td>{esc(identity.expires_at)} <span class=muted>(rotated {identity.rotations - 1}x so far)</span></td></tr>
<tr><th>Trusted domains</th><td>{esc(', '.join(identity.trust_domains))}</td></tr></table></section>""")

    # Database link
    try:
        with db() as conn, conn.cursor() as cur:
            cur.execute("""SELECT current_user, s.version, s.client_dn
                           FROM pg_stat_ssl s WHERE s.pid = pg_backend_pid()""")
            role, tls, dn = cur.fetchone()
            cur.execute("SELECT id, desk, owner, balance FROM accounts ORDER BY id")
            accounts = [dict(zip(["id", "desk", "owner", "balance"], r)) for r in cur.fetchall()]
            cur.execute("""SELECT id, from_account, payee, amount, on_behalf_of, approved_by,
                                  requested_by, created_at FROM payments ORDER BY id DESC LIMIT 10""")
            payments = cur.fetchall()
            cur.execute("""SELECT from_account, payee, amount, approver, created_at
                           FROM approvals ORDER BY id DESC LIMIT 10""")
            approvals = cur.fetchall()
        parts.append(f"""<section><h2>Database link (Postgres in gcp.poc.internal)</h2><table>
<tr><th>Logged in as</th><td><code>{esc(role)}</code> <span class=ok>no password</span></td></tr>
<tr><th>Client cert DN</th><td><code>{esc(dn)}</code></td></tr>
<tr><th>TLS</th><td>{esc(tls)}, server verified against <code>{esc(CFG['pg_domain'])}</code> bundle (verify-full)</td></tr>
</table></section>""")
    except Exception as e:  # show the failure rather than crash
        accounts, payments, approvals = [], [], []
        parts.append(f"<section><h2>Database link</h2><p class=no>{esc(e)}</p></section>")

    # Accounts filtered by Cedar
    rows, hidden = [], 0
    for a in accounts:
        ok, _ = cedar.decide(("Bank::User", user), "ViewAccount", a)
        if ok:
            rows.append(f"<tr><td>{esc(a['id'])}</td><td>{esc(a['desk'])}</td><td>{esc(a['owner'])}</td>"
                        f"<td>{float(a['balance']):,.2f}</td></tr>")
        else:
            hidden += 1
    parts.append(f"""<section><h2>Accounts you can see (Cedar: view_own_desk)</h2>
<table><tr><th>Account</th><th>Desk</th><th>Owner</th><th>Balance</th></tr>{''.join(rows)}</table>
<p class=muted>{hidden} account(s) hidden by policy.</p></section>""")

    # Approve form
    parts.append(f"""<section><h2>Approve a payment</h2>
<p class=muted>Cedar: approvers on the account's desk only, never for an account they own.</p>
<form method=post action=/approve>
<input name=account placeholder=ACC-100 size=8><input name=payee placeholder="Payee" size=10>
<input name=amount placeholder=60000 size=7><button>Approve</button></form></section>""")

    # Agents on accounts this person owns: the standing grants live in SpiceDB
    mine = [a for a in accounts if a["owner"] == user]
    if mine:
        grows = []
        for a in mine:
            for short, sid in AGENTS.items():
                try:
                    on = rels.check(("account", a["id"]), "agent_may_act", ("agent", agent_id(sid)),
                                    "fully_consistent")["allowed"]
                except Exception:  # noqa: BLE001
                    on = None
                state = {True: "<span class=ok>authorized</span>", False: "<span class=no>withdrawn</span>",
                         None: "<span class=no>SpiceDB unreachable</span>"}[on]
                act = "withdraw" if on else "restore"
                grows.append(f"<tr><td>{esc(a['id'])}</td><td><code>{esc(short)}</code></td><td>{state}</td><td>"
                             f"<form method=post action=/delegation style='margin:0'><input type=hidden name=account value='{esc(a['id'])}'>"
                             f"<input type=hidden name=agent value='{esc(short)}'><input type=hidden name=action value={act}>"
                             f"<button>{act.capitalize()}</button></form></td></tr>")
        parts.append(f"""<section><h2>AI agents on your accounts (SpiceDB)</h2>
<p class=muted>Withdrawing stops the agent at the gateway at once, even with a token it already holds.</p>
<table><tr><th>Account</th><th>Agent</th><th>Status</th><th></th></tr>{''.join(grows)}</table></section>""")

    prow = "".join(
        f"<tr><td>{p[0]}</td><td>{esc(p[1])}</td><td>{esc(p[2])}</td><td>{float(p[3]):,.0f}</td>"
        f"<td>{esc(p[4])}</td><td>{esc(p[5] or '-')}</td><td><code>{esc(p[6].rsplit('/', 1)[-1])}</code></td></tr>"
        for p in payments)
    arow = "".join(
        f"<tr><td>{esc(a[0])}</td><td>{esc(a[1])}</td><td>{float(a[2]):,.0f}</td><td>{esc(a[3])}</td>"
        f"<td class=muted>{esc(a[4].strftime('%H:%M:%S'))}</td></tr>" for a in approvals)
    parts.append(f"""<section><h2>Recent approvals</h2><table><tr><th>Account</th><th>Payee</th>
<th>Amount</th><th>Approver</th><th>At</th></tr>{arow}</table></section>
<section><h2>Payments sent by agents</h2><table><tr><th>#</th><th>From</th><th>Payee</th><th>Amount</th>
<th>For</th><th>Approved by</th><th>Agent</th></tr>{prow}</table></section>""")

    # Agent decision log
    lines = []
    if CFG["decision_log"] and Path(CFG["decision_log"]).exists():
        lines = Path(CFG["decision_log"]).read_text().splitlines()[-15:]
    drows = []
    for ln in reversed(lines):
        d = json.loads(ln)
        cls = "ok" if d.get("result") == "executed" else "no"
        pol = ", ".join((d.get("dogwood") or {}).get("rules") or (d.get("cedar") or {}).get("policies") or [])
        inp = d.get("input") or {}
        drows.append(f"<tr><td class=muted>{esc(d['time'][11:19])}</td><td>{esc(d.get('tool'))}</td>"
                     f"<td>{esc(d.get('onBehalfOf', ''))}</td><td>{esc(inp.get('account', ''))} "
                     f"{esc(inp.get('payee', ''))} {esc(inp.get('amount', ''))}</td>"
                     f"<td class={cls}>{esc(d.get('result'))}</td><td><code>{esc(pol)}</code></td></tr>")
    parts.append(f"""<section class=wide><h2>Agent decision log (tool gateway: SVID, then Cedar, then Dogwood)</h2>
<table><tr><th>Time</th><th>Tool</th><th>For</th><th>Request</th><th>Result</th><th>Policies</th></tr>
{''.join(drows) or '<tr><td colspan=6 class=muted>No agent calls yet.</td></tr>'}</table></section>""")

    nav = (f'signed in via OIDC ({"+".join(sess["amr"])}), IdP session <code style="color:#14213d">{esc(sess["sid"][:8])}…</code>'
           f' <a href="/logout">Sign out</a> <a href="{CFG["idp"]}/admin">IdP sessions</a>')
    fl = f'<div class="flash {"ok" if flash[0] else "no"}">{esc(flash[1])}</div>' if flash else ""
    return f"""<!doctype html><html><head><meta charset=utf-8><title>SPIFFE + Cedar + Dogwood POC</title>
<style>{CSS}</style></head><body><header><div><b>Bank POC</b> &middot; signed in as <b>{esc(user)}</b>
({esc(who['role'])}, {esc(who['desk'])} desk)</div><div class=muted>{nav}</div></header>
<main>{fl}{''.join(parts)}</main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "bank-webapp/0.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("webapp: " + fmt % args + "\n")

    def cookie(self, name: str) -> str | None:
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return c[name].value if name in c else None

    def session(self) -> dict | None:
        return SESSIONS.get(self.cookie("session") or "")

    def send_html(self, code: int, body: str, headers: dict | None = None):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/login":
            verifier, challenge = pkce_pair()
            state, nonce = secrets.token_urlsafe(12), secrets.token_urlsafe(12)
            PENDING[state] = {"verifier": verifier, "nonce": nonce, "at": time.time()}
            emit(COMP, "oidc.redirect", "Sending the browser to the IdP (code flow, PKCE S256, state + nonce)",
                 lane="identity", code_challenge=challenge[:12] + "…")
            from urllib.parse import urlencode
            loc = CFG["idp"] + "/authorize?" + urlencode({
                "response_type": "code", "client_id": CLIENT_ID, "redirect_uri": REDIRECT, "scope": "openid accounts",
                "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"})
            return self.send_html(302, "", {"Location": loc,
                                            "Set-Cookie": f"oidc_state={state}; Path=/; HttpOnly; SameSite=Lax"})
        if url.path == "/callback":
            return self.callback(q)
        if url.path == "/logout":
            SESSIONS.pop(self.cookie("session") or "", None)
            return self.send_html(303, "", {"Location": "/", "Set-Cookie": "session=; Path=/; Max-Age=0"})
        if url.path == "/health":
            return self.send_html(200, identity.spiffe_id)
        if url.path == "/":
            sess = self.session()
            if not sess:
                return self.send_html(200, f"""<!doctype html><meta charset=utf-8><title>Bank POC</title><style>{CSS}</style>
<header><b>Bank POC</b></header><main><section class=wide><h2>Sign in</h2>
<p>Humans sign in at the bank's identity provider (OpenID Connect, code flow with PKCE, password + MFA push).
Demo password: <code>demo</code>.</p><p><a href="/login"><button>Sign in with the bank IdP</button></a></p></section></main>""")
            flash = None
            if "msg" in q:
                flash = (q.get("ok", ["0"])[0] == "1", q["msg"][0])
            return self.send_html(200, page(sess, flash))
        self.send_html(404, "not found")

    def callback(self, q: dict):
        state = q.get("state", [""])[0]
        p = PENDING.pop(state, None)
        if not p or state != self.cookie("oidc_state"):
            emit(COMP, "oidc.callback", "Callback refused: state doesn't match this browser", level="deny")
            return self.send_html(400, "state mismatch")
        if "error" in q:
            return self.send_html(403, f"sign-in failed: {esc(q['error'][0])}")
        from urllib.parse import urlencode
        req = urllib.request.Request(CFG["idp"] + "/token", data=urlencode({
            "grant_type": "authorization_code", "code": q.get("code", [""])[0], "redirect_uri": REDIRECT,
            "client_id": CLIENT_ID, "code_verifier": p["verifier"]}).encode())
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                tok = json.loads(r.read())
            claims = idp_keys.verify(tok["id_token"], audience=CLIENT_ID)
        except Exception as e:  # noqa: BLE001
            emit(COMP, "oidc.callback", f"Sign-in failed: {e}", level="deny")
            return self.send_html(403, f"sign-in failed: {esc(e)}")
        if claims.get("nonce") != p["nonce"] or claims["sub"] not in USERS:
            return self.send_html(403, "nonce mismatch or unknown user")
        cookie = secrets.token_urlsafe(24)
        SESSIONS[cookie] = {"user": claims["sub"], "sid": claims["sid"], "amr": claims.get("amr", [])}
        emit(COMP, "oidc.login", f"{claims['sub']} signed in: ID token verified (signature, aud, nonce)",
             level="ok", lane="identity", user=claims["sub"], sid=claims["sid"], amr=claims.get("amr"))
        return self.send_html(303, "", {"Location": "/", "Set-Cookie": f"session={cookie}; Path=/; HttpOnly; SameSite=Lax"})

    def do_POST(self):
        if urlparse(self.path).path == "/delegation":
            return self.delegation()
        if urlparse(self.path).path != "/approve":
            return self.send_html(404, "not found")
        sess = self.session()
        if not sess:
            return self.send_html(401, "sign in first")
        user = sess["user"]
        form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
        try:
            account_id = form["account"][0].strip()
            payee = form["payee"][0].strip()
            amount = int(form["amount"][0])
        except (KeyError, ValueError, IndexError):
            return self.send_html(400, "account, payee and amount are required")
        with db() as conn, conn.cursor() as cur:
            cur.execute("SELECT id, desk, owner FROM accounts WHERE id = %s", (account_id,))
            row = cur.fetchone()
            if not row:
                return self.send_html(404, "no such account")
            account = {"id": row[0], "desk": row[1], "owner": row[2]}
            ok, reasons = cedar.decide(("Bank::User", user), "ApprovePayment", account, {"amount": amount})
            if not ok:
                why = ", ".join(reasons) or "no permit matched"
                msg = f"Denied by Cedar ({why}): {user} may not approve payments from {account_id}"
                emit(COMP, "cedar.decision", f"Cedar denied {user} approving {amount:,} from {account_id} ({why})",
                     level="deny", lane="policy", trace=self.headers.get("X-Trace-Id"), user=user, action="ApprovePayment", account=account,
                     policies=reasons)
                return self.send_html(403, page(sess, (False, msg)))
            cur.execute("INSERT INTO approvals (from_account, payee, amount, approver) VALUES (%s,%s,%s,%s)",
                        (account_id, payee, amount, user))
        emit(COMP, "cedar.decision", f"Cedar allowed {user} to approve {amount:,} from {account_id} to {payee}",
             level="ok", lane="policy", trace=self.headers.get("X-Trace-Id"), user=user, action="ApprovePayment", account=account, policies=reasons)
        from urllib.parse import quote
        msg = quote(f"Approved {amount:,} from {account_id} to {payee} (Cedar: {', '.join(reasons)})")
        self.send_html(303, "", {"Location": f"/?ok=1&msg={msg}"})

    def delegation(self):
        """The account owner withdraws or restores an agent's standing authorization."""
        sess = self.session()
        if not sess:
            return self.send_html(401, "sign in first")
        user = sess["user"]
        form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
        account_id = (form.get("account") or [""])[0].strip()
        short = (form.get("agent") or [""])[0].strip()
        action = (form.get("action") or [""])[0]
        if short not in AGENTS or action not in ("withdraw", "restore"):
            return self.send_html(400, "account, agent and action=withdraw|restore are required")
        agent = AGENTS[short]
        # Only the owner may change who acts on the account (asked of SpiceDB, newest data).
        mgr = rels.check(("account", account_id), "manage_agents", ("user", user), "fully_consistent")
        if not mgr["allowed"]:
            emit(COMP, "rel.denied", f"{user} may not change agents on {account_id} (not the owner)",
                 level="deny", lane="policy", trace=self.headers.get("X-Trace-Id"), user=user, account=account_id)
            return self.send_html(403, page(sess, (False, f"Only the owner of {account_id} can change its agents")))
        # 1. Write to SpiceDB. The reply carries the ZedToken of this change.
        t0 = time.perf_counter()
        token = rels.write("DELETE" if action == "withdraw" else "TOUCH",
                           ("account", account_id), "delegate", ("agent", agent_id(agent)))
        ms = round((time.perf_counter() - t0) * 1000, 1)
        # 2. Keep the ZedToken with the account, so every later check can demand data at least this fresh.
        #    (Two separate writes: for a few milliseconds a check can still see the old token, which is
        #    why payments ask SpiceDB for fully consistent data anyway.)
        with db() as conn, conn.cursor() as cur:
            cur.execute("UPDATE accounts SET authz_token = %s WHERE id = %s", (token, account_id))
        verb = "withdrew" if action == "withdraw" else "restored"
        emit(COMP, "rel.write",
             f"{user} {verb} {short}'s authorization on {account_id}: SpiceDB "
             f"{'deleted' if action == 'withdraw' else 'wrote'} account:{account_id}#delegate@agent:…/{short} "
             f"in {ms} ms, ZedToken {token[:12]}… saved on the account",
             level="warn" if action == "withdraw" else "ok", lane="policy", trace=self.headers.get("X-Trace-Id"), user=user, account=account_id,
             agent=agent, relationship=f"account:{account_id}#delegate@agent:{agent_id(agent)}",
             operation="DELETE" if action == "withdraw" else "TOUCH", zedtoken=token, ms=ms)
        from urllib.parse import quote
        msg = quote(f"{verb.capitalize()} {short} on {account_id} (ZedToken {token[:12]}…)")
        self.send_html(303, "", {"Location": f"/?ok=1&msg={msg}"})


if __name__ == "__main__":
    print(f"webapp {identity.spiffe_id} on http://{CFG['listen'][0]}:{CFG['listen'][1]}", flush=True)
    ThreadingHTTPServer(CFG["listen"], Handler).serve_forever()
