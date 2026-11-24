"""SPIFFE workload identity helpers built on py-spiffe.

Each service holds an X509Source (a live stream from the local SPIRE agent).
Whenever SPIRE rotates the SVID, the current certificate, key and trust
bundles are rewritten to a private directory so that stdlib `ssl` and libpq
(Postgres) can use them. No secret is ever configured by hand.
"""

from __future__ import annotations

import os
import ssl
import threading
from datetime import timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from spiffe import X509Source


class SpiffeIdentity:
    def __init__(self, agent_socket: str, workdir: str):
        self.workdir = Path(workdir)
        self.workdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.source = X509Source(socket_path=f"unix://{agent_socket}", timeout_in_seconds=30)
        self.rotations = 0
        self._materialize()
        self.source.subscribe_for_updates(self._materialize)

    # -- files ---------------------------------------------------------------
    def _write(self, name: str, data: bytes, mode: int = 0o644) -> None:
        tmp = self.workdir / f".{name}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, self.workdir / name)

    def _materialize(self) -> None:
        with self._lock:
            svid = self.source.svid
            chain = b"".join(c.public_bytes(serialization.Encoding.PEM) for c in svid.cert_chain)
            key = svid.private_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            self._write("svid.pem", chain)
            self._write("svid.key", key, 0o600)
            for bundle in self.source.bundles:
                pem = b"".join(
                    a.public_bytes(serialization.Encoding.PEM) for a in bundle.x509_authorities
                )
                self._write(f"bundle-{bundle.trust_domain.name}.pem", pem)
            self.rotations += 1

    # -- facts ---------------------------------------------------------------
    @property
    def spiffe_id(self) -> str:
        return str(self.source.svid.spiffe_id)

    @property
    def trust_domain(self) -> str:
        return self.source.svid.spiffe_id.trust_domain.name

    @property
    def expires_at(self) -> str:
        leaf = self.source.svid.leaf
        return leaf.not_valid_after_utc.astimezone(timezone.utc).isoformat()

    @property
    def serial(self) -> str:
        return format(self.source.svid.leaf.serial_number, "x")

    @property
    def trust_domains(self) -> list[str]:
        return sorted(b.trust_domain.name for b in self.source.bundles)

    def path(self, name: str) -> str:
        return str(self.workdir / name)

    def bundle_path(self, trust_domain: str) -> str:
        return self.path(f"bundle-{trust_domain}.pem")

    # -- TLS -----------------------------------------------------------------
    def server_context(self, trusted_domains: list[str]) -> ssl.SSLContext:
        """mTLS server: require a client SVID from one of the trusted domains."""
        with self._lock:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_3
            ctx.load_cert_chain(self.path("svid.pem"), self.path("svid.key"))
            for td in trusted_domains:
                ctx.load_verify_locations(self.bundle_path(td))
            ctx.verify_mode = ssl.CERT_REQUIRED
            return ctx

    def client_context(self, trusted_domains: list[str]) -> ssl.SSLContext:
        """mTLS client. Hostname checks are off: callers authorize the peer by
        SPIFFE ID (see expect_peer), which is the SPIFFE way to do it."""
        with self._lock:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_3
            ctx.check_hostname = False
            ctx.load_cert_chain(self.path("svid.pem"), self.path("svid.key"))
            for td in trusted_domains:
                ctx.load_verify_locations(self.bundle_path(td))
            ctx.verify_mode = ssl.CERT_REQUIRED
            return ctx

    def postgres_conninfo(self, *, host: str, hostaddr: str, port: int, dbname: str,
                          user: str, server_domain: str) -> dict:
        """libpq settings: present our SVID, verify the server's SVID chain
        against its trust domain's bundle, and check its DNS name."""
        with self._lock:
            return dict(
                host=host, hostaddr=hostaddr, port=port, dbname=dbname, user=user,
                sslmode="verify-full",
                sslcert=self.path("svid.pem"),
                sslkey=self.path("svid.key"),
                sslrootcert=self.bundle_path(server_domain),
                connect_timeout=5,
            )


def peer_spiffe_id(sock: ssl.SSLSocket) -> str | None:
    cert = sock.getpeercert()
    if not cert:
        return None
    uris = [v for k, v in cert.get("subjectAltName", ()) if k == "URI" and v.startswith("spiffe://")]
    return uris[0] if len(uris) == 1 else None
