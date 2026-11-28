"""mTLS HTTP server and client built on SpiffeIdentity.

Servers require a client SVID from the trusted domains (TLS verifies the
chain) and then authorize the caller by SPIFFE ID. Clients do the same in
reverse: they check the server's SPIFFE ID, not its hostname.
"""

from __future__ import annotations

import http.client
import json
import socketserver
import ssl
import sys
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlencode

from .spiffe_tls import SpiffeIdentity, peer_spiffe_id


class JsonHandler(BaseHTTPRequestHandler):
    server_version = "poc/0.2"
    name = "server"

    def log_message(self, fmt, *args):
        if "/ssf/events" in str(args[:1]) or "/jwks" in str(args[:1]):
            return  # heartbeats every few seconds would drown the log
        sys.stderr.write(f"{self.name}: " + fmt % args + "\n")

    def reply(self, code: int, payload: dict, headers: dict | None = None) -> None:
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def raw_body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))

    def json_body(self) -> dict:
        try:
            return json.loads(self.raw_body() or b"{}")
        except json.JSONDecodeError:
            return {}

    def form_body(self) -> dict:
        return {k: v[0] for k, v in parse_qs(self.raw_body().decode()).items()}

    def peer_id(self) -> str | None:
        return peer_spiffe_id(self.connection)

    def peer_cert_der(self) -> bytes | None:
        return self.connection.getpeercert(binary_form=True)


class MtlsServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr, handler, identity: SpiffeIdentity, trusted_domains: list[str]):
        super().__init__(addr, handler)
        self.identity = identity
        self.trusted = trusted_domains
        self._rot = -1
        self._ctx = None

    def context(self) -> ssl.SSLContext:
        # Rebuild the TLS context whenever SPIRE has rotated our SVID.
        if self._rot != self.identity.rotations:
            self._ctx = self.identity.server_context(self.trusted)
            self._rot = self.identity.rotations
        return self._ctx

    def get_request(self):
        sock, addr = self.socket.accept()
        return self.context().wrap_socket(sock, server_side=True), addr

    def handle_error(self, request, client_address):
        sys.stderr.write(f"mtls: connection from {client_address} failed: {sys.exc_info()[1]}\n")


class PeerMismatch(Exception):
    pass


def mtls_call(identity: SpiffeIdentity, port: int, method: str, path: str, *, expect_id: str,
              body: dict | None = None, form: dict | None = None, headers: dict | None = None,
              trusted: list[str] | None = None, host: str = "127.0.0.1",
              timeout: float = 10) -> tuple[int, dict]:
    """One mTLS request. Raises PeerMismatch if the server isn't expect_id."""
    ctx = identity.client_context(trusted or identity.trust_domains)
    conn = http.client.HTTPSConnection(host, port, context=ctx, timeout=timeout)
    try:
        conn.connect()
        got = peer_spiffe_id(conn.sock)
        if got != expect_id:
            raise PeerMismatch(f"server is {got}, expected {expect_id}")
        hdrs = dict(headers or {})
        data = None
        if form is not None:
            data = urlencode(form)
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body)
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, data, hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            payload = {"raw": raw.decode(errors="replace")}
        return resp.status, payload
    finally:
        conn.close()
