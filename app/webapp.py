"""Bank web app (runs in the "aws" trust domain).

* Connects to Postgres in the "gcp" trust domain with its own SPIFFE SVID:
  no database password exists anywhere.
* Authorizes every human action with embedded Cedar.
* Shows the live workload identity, the database link and the agent decision log.

Human sign-in is simulated with a ?as=<user> picker. In production this is the
corporate IdP (OIDC), and the user entity comes from HR/entitlement feeds.
"""

from __future__ import annotations

import html
import json
import os
import sys
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.cedar_pdp import CedarPdp  # noqa: E402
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
}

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


def page(user: str, flash: tuple[bool, str] | None) -> str:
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

    nav = "".join(f'<a class="{"me" if u == user else ""}" href="/login?as={u}">{u}</a>' for u in USERS)
    fl = f'<div class="flash {"ok" if flash[0] else "no"}">{esc(flash[1])}</div>' if flash else ""
    return f"""<!doctype html><html><head><meta charset=utf-8><title>SPIFFE + Cedar + Dogwood POC</title>
<style>{CSS}</style></head><body><header><div><b>Bank POC</b> &middot; signed in as <b>{esc(user)}</b>
({esc(who['role'])}, {esc(who['desk'])} desk)</div><div class=muted>demo sign-in: {nav}</div></header>
<main>{fl}{''.join(parts)}</main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "bank-webapp/0.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("webapp: " + fmt % args + "\n")

    def user(self) -> str:
        c = SimpleCookie(self.headers.get("Cookie", ""))
        u = c["user"].value if "user" in c else "alice"
        return u if u in USERS else "alice"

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
            u = q.get("as", ["alice"])[0]
            u = u if u in USERS else "alice"
            return self.send_html(303, "", {"Location": "/", "Set-Cookie": f"user={u}; Path=/; HttpOnly; SameSite=Strict"})
        if url.path == "/health":
            return self.send_html(200, identity.spiffe_id)
        if url.path == "/":
            flash = None
            if "msg" in q:
                flash = (q.get("ok", ["0"])[0] == "1", q["msg"][0])
            return self.send_html(200, page(self.user(), flash))
        self.send_html(404, "not found")

    def do_POST(self):
        if urlparse(self.path).path != "/approve":
            return self.send_html(404, "not found")
        user = self.user()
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
                return self.send_html(403, page(user, (False, msg)))
            cur.execute("INSERT INTO approvals (from_account, payee, amount, approver) VALUES (%s,%s,%s,%s)",
                        (account_id, payee, amount, user))
        from urllib.parse import quote
        msg = quote(f"Approved {amount:,} from {account_id} to {payee} (Cedar: {', '.join(reasons)})")
        self.send_html(303, "", {"Location": f"/?ok=1&msg={msg}"})


if __name__ == "__main__":
    print(f"webapp {identity.spiffe_id} on http://{CFG['listen'][0]}:{CFG['listen'][1]}", flush=True)
    ThreadingHTTPServer(CFG["listen"], Handler).serve_forever()
