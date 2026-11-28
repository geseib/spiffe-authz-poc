"""Small JWT helpers on PyJWT: an ES256 signing key with a JWKS, and a JWKS
cache for verifiers that refetches only when an unknown key id appears."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
import uuid

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm


class SigningKey:
    def __init__(self, issuer: str):
        self.issuer = issuer
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.kid = uuid.uuid4().hex[:12]

    def jwks(self) -> dict:
        jwk = json.loads(ECAlgorithm.to_jwk(self.key.public_key()))
        jwk.update(kid=self.kid, use="sig", alg="ES256")
        return {"keys": [jwk]}

    def sign(self, claims: dict, typ: str = "JWT", lifetime: int = 300) -> str:
        now = int(time.time())
        body = {"iss": self.issuer, "iat": now, "exp": now + lifetime, "jti": uuid.uuid4().hex, **claims}
        return jwt.encode(body, self.key, algorithm="ES256", headers={"kid": self.kid, "typ": typ})


class JwksCache:
    """Verifies tokens from one issuer. fetch() returns the issuer's JWKS dict."""

    def __init__(self, issuer: str, fetch):
        self.issuer = issuer
        self.fetch = fetch
        self.keys: dict[str, object] = {}
        self.lock = threading.Lock()
        self.fetches = 0

    def _refresh(self):
        data = self.fetch()
        self.fetches += 1
        self.keys = {k["kid"]: ECAlgorithm.from_jwk(json.dumps(k)) for k in data["keys"]}

    def verify(self, token: str, audience: str | None = None, typ: str | None = None) -> dict:
        header = jwt.get_unverified_header(token)
        if typ and header.get("typ") != typ:
            raise jwt.InvalidTokenError(f"wrong token type {header.get('typ')!r}, want {typ!r}")
        kid = header.get("kid")
        with self.lock:
            if kid not in self.keys:  # unknown key id: refetch once (key rotation)
                self._refresh()
            key = self.keys.get(kid)
        if key is None:
            raise jwt.InvalidTokenError("unknown signing key")
        opts = {"verify_aud": audience is not None}
        return jwt.decode(token, key, algorithms=["ES256"], audience=audience, issuer=self.issuer,
                          options=opts, leeway=5)


def cert_thumbprint(der: bytes) -> str:
    """RFC 8705 x5t#S256: base64url(sha256(DER certificate)), no padding."""
    return base64.urlsafe_b64encode(hashlib.sha256(der).digest()).rstrip(b"=").decode()


def peek(token: str) -> dict:
    """Decode claims without verifying, for display only."""
    try:
        return jwt.decode(token, options={"verify_signature": False})
    except Exception:  # noqa: BLE001
        return {}


def pem_public(key) -> str:
    return key.public_key().public_bytes(serialization.Encoding.PEM,
                                         serialization.PublicFormat.SubjectPublicKeyInfo).decode()
