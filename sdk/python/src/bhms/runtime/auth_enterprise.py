"""BHMS v1.0 Enterprise Security: OAuth 2.1 / RFC 9728 Metadata, JWT Verification, TOFU SPKI Pinning & mTLS.

Optional for networked/enterprise deployments — local ``stdio`` and same-UID Unix links never require
OAuth 2.1 or TLS. When configured on a ``Policy`` (via ``oauth_verifier=...`` or ``cert_fingerprints=...``)
and ``serve_http(..., oauth_resource_metadata=...)``, this module provides:

* **RFC 9728 Protected Resource Metadata** builder (``/.well-known/oauth-protected-resource``)
* **OAuth 2.1 JWT Verifier** (``JwtOAuthVerifier`` supporting RS256/ES256/HS256 via ``PyJWT``,
  validating ``iss``, ``aud``, ``exp``, ``nbf`` and mapping OAuth ``scope`` claims to BHMS ``Principal``!)
* **SPKI Certificate Pinning (TOFU)** (``SpkiPinStore`` + X.509 DER/PEM SHA-256 SPKI fingerprinting)
* **mTLS TLS 1.3 SSLContext builders** + ephemeral test PKI generator (via ``cryptography``).
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import ssl
import tempfile
from pathlib import Path
from typing import Any

from bhms.runtime.authority import Principal

try:
    import jwt as pyjwt
except ImportError:  # pragma: no cover
    pyjwt = None  # type: ignore[assignment]


def build_protected_resource_metadata(
    resource_uri: str,
    authorization_servers: list[str],
    *,
    scopes_supported: list[str] | None = None,
    bearer_methods_supported: list[str] = ("header",),
) -> dict[str, Any]:
    """Build an RFC 9728 ``/.well-known/oauth-protected-resource`` JSON document."""
    return {
        "resource": resource_uri,
        "authorization_servers": list(authorization_servers),
        "bearer_methods_supported": list(bearer_methods_supported),
        "scopes_supported": list(scopes_supported or [
            "read", "lease", "stop", "blobs:write", "streams:write", "operations:read", "operations:resolve",
            "programs:run", "programs:register", "discovery:read", "discovery:commission",
            "provisioning:read", "provisioning:flash",
        ]),
    }


class JwtOAuthVerifier:
    """Verifies OAuth 2.1 JWT access tokens and returns a BHMS :class:`Principal` for ``Policy(oauth_verifier=...)``."""

    def __init__(
        self,
        *,
        verification_key: Any,
        algorithms: tuple[str, ...] = ("RS256", "ES256"),
        issuer: str,
        audience: str,
        scope_map: dict[str, tuple[str, ...]] | None = None,
        bounds_by_role: dict[str, dict[str, Any]] | None = None,
        allow_unmapped_scopes: bool = False,
    ) -> None:
        if pyjwt is None:
            raise RuntimeError("PyJWT is required for JwtOAuthVerifier (pip install PyJWT cryptography)")
        self.verification_key = verification_key
        self.algorithms = list(algorithms)
        self.issuer = issuer
        self.audience = audience
        self.scope_map = dict(scope_map or {})
        self.bounds_by_role = dict(bounds_by_role or {})
        self.allow_unmapped_scopes = allow_unmapped_scopes

    def __call__(self, token: str) -> Principal | None:
        return self.verify(token)

    def verify(self, token: str) -> Principal | None:
        try:
            claims = pyjwt.decode(
                token,
                self.verification_key,
                algorithms=self.algorithms,
                audience=self.audience,
                issuer=self.issuer,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except Exception:
            return None
        sub = str(claims.get("sub") or "")
        if not sub:
            return None
        raw_scopes = claims.get("scope") or claims.get("scp") or ""
        if isinstance(raw_scopes, str):
            tok_scopes = [s for s in raw_scopes.split() if s]
        elif isinstance(raw_scopes, list):
            tok_scopes = [str(s) for s in raw_scopes if s]
        else:
            tok_scopes = []
        mapped: list[str] = []
        for s in tok_scopes:
            if s in self.scope_map:
                mapped.extend(self.scope_map[s])
            elif not self.scope_map or self.allow_unmapped_scopes:
                # Only pass raw scopes through when no explicit scope_map is configured or explicitly opted in.
                mapped.append(s)
        role = claims.get("role")
        bounds = dict(self.bounds_by_role.get(str(role), {})) if role else {}
        return Principal(id=f"oauth:{sub}", scopes=tuple(dict.fromkeys(mapped)), bounds=bounds)


def cert_spki_fingerprint(cert_der: bytes) -> str:
    """Compute canonical ``sha256:<hex>`` SubjectPublicKeyInfo (SPKI) fingerprint from a DER certificate."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    cert = x509.load_der_x509_certificate(cert_der)
    spki = cert.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return "sha256:" + hashlib.sha256(spki).hexdigest()


def cert_der_fingerprint(cert_der: bytes) -> str:
    """Compute canonical ``sha256:<hex>`` whole-certificate SHA-256 fingerprint (matching websocket.py Peer)."""
    return "sha256:" + hashlib.sha256(cert_der).hexdigest()


class SpkiPinStore:
    """Persistent TOFU (Trust On First Use) SPKI fingerprint store for mTLS/discovered endpoints."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._pins: dict[str, str] = {}
        if self.path is not None and self.path.is_file():
            self._pins = json.loads(self.path.read_text(encoding="utf-8"))

    def pin(self, endpoint_id: str, fingerprint: str) -> None:
        self._pins[endpoint_id] = fingerprint
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self._pins, indent=2) + "\n"
            fd, tmp_name = tempfile.mkstemp(prefix=".spki-", suffix=".tmp", dir=str(self.path.parent))
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_name, self.path)
            except BaseException:
                with os.unlink if False else __import__("contextlib").suppress(OSError):
                    os.unlink(tmp_name)
                raise

    def verify(self, endpoint_id: str, presented_fingerprint: str) -> bool:
        expected = self._pins.get(endpoint_id)
        return expected is not None and hmac.compare_digest(expected, presented_fingerprint)

    def get(self, endpoint_id: str) -> str | None:
        return self._pins.get(endpoint_id)


def build_mtls_server_context(cert_file: str | Path, key_file: str | Path, ca_file: str | Path) -> ssl.SSLContext:
    """Build a hardened TLS 1.2+ mTLS server SSLContext requiring client certificates signed by ``ca_file``."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    ctx.load_verify_locations(cafile=str(ca_file))
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def build_mtls_client_context(cert_file: str | Path, key_file: str | Path, ca_file: str | Path) -> ssl.SSLContext:
    """Build a hardened mTLS client SSLContext presenting a client certificate and validating server against ``ca_file``."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    ctx.load_verify_locations(cafile=str(ca_file))
    ctx.check_hostname = True
    return ctx


def generate_test_mtls_pki(out_dir: str | Path, *, server_cn: str = "localhost", client_cn: str = "agent-mtls",
                           ca_cn: str = "BHMS Test CA") -> dict[str, Any]:
    """Generate a test CA, server cert (SAN=localhost,127.0.0.1,::1) and client cert for mTLS tests."""
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc)

    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, ca_cn)])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=7))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )

    def _issue(cn: str, is_server: bool) -> tuple[Path, Path, str, str]:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        builder = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
            .issuer_name(ca_name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=7))
        )
        if is_server:
            builder = builder.add_extension(
                x509.SubjectAlternativeName([
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                    x509.IPAddress(ipaddress.IPv6Address("::1")),
                ]),
                critical=False,
            )
        cert = builder.sign(ca_key, hashes.SHA256())
        cert_pem = cert.public_bytes(serialization.Encoding.PEM)
        cert_der = cert.public_bytes(serialization.Encoding.DER)
        key_pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
        cpath = out / f"{cn}.crt"
        kpath = out / f"{cn}.key"
        cpath.write_bytes(cert_pem)
        kpath.write_bytes(key_pem)
        return cpath, kpath, cert_der_fingerprint(cert_der), cert_spki_fingerprint(cert_der)

    ca_path = out / "ca.crt"
    ca_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    srv_crt, srv_key, srv_fp, srv_spki = _issue(server_cn, True)
    cli_crt, cli_key, cli_fp, cli_spki = _issue(client_cn, False)
    return {
        "ca_cert": ca_path,
        "server_cert": srv_crt,
        "server_key": srv_key,
        "server_fingerprint": srv_fp,
        "server_spki": srv_spki,
        "client_cert": cli_crt,
        "client_key": cli_key,
        "client_fingerprint": cli_fp,
        "client_spki": cli_spki,
    }


__all__ = [
    "JwtOAuthVerifier",
    "SpkiPinStore",
    "build_mtls_client_context",
    "build_mtls_server_context",
    "build_protected_resource_metadata",
    "cert_der_fingerprint",
    "cert_spki_fingerprint",
    "generate_test_mtls_pki",
]
