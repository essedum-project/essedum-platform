"""JWS Flattened JSON signing for A2A-T Agent Cards.

Mirrors the wire format used by proxy_flow/jws.py and the Fabric reference:
    agent_card.signatures = [
        {"protected": "<b64url(JSON header)>", "signature": "<b64url(sig)>"}
    ]

Header carries `alg=RS256`, `kid=<cert organization>`, `x5c=[leaf, intermediate]`.
Signed payload = canonical JSON of the card with `signatures` stripped
(sort_keys=True, separators=(",", ":")).
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID


_PEM_CERT_RE = re.compile(
    rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
    re.DOTALL,
)


def _load_pem_x509_certificates(pem_bytes: bytes) -> list[x509.Certificate]:
    return [x509.load_pem_x509_certificate(m.group(0))
            for m in _PEM_CERT_RE.finditer(pem_bytes)]


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64der(cert: x509.Certificate) -> str:
    return base64.b64encode(cert.public_bytes(Encoding.DER)).decode("ascii")


def _snake_to_camel(key: str) -> str:
    parts = key.split("_")
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


def _camelify_card(obj):
    """Recursively convert snake_case dict keys to camelCase, dropping None values.

    Mirrors ``AgentCard.model_dump(by_alias=True, exclude_none=True)`` so the
    JWS signing payload matches what the Fabric server reconstructs during
    verification (``canonical_card_payload`` in ``ca/signing.py``).
    Required as of A2A-T v0.4.0 (2026-05-19).
    """
    if isinstance(obj, dict):
        return {
            _snake_to_camel(k): _camelify_card(v)
            for k, v in obj.items()
            if v is not None
        }
    if isinstance(obj, list):
        return [_camelify_card(i) for i in obj]
    return obj


def _canonical_payload(card: dict) -> bytes:
    payload = _camelify_card({k: v for k, v in card.items() if k != "signatures"})
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _cert_organization(cert: x509.Certificate) -> str:
    for attr in cert.subject:
        if attr.oid == NameOID.ORGANIZATION_NAME:
            return attr.value
    for attr in cert.subject:
        if attr.oid == NameOID.COMMON_NAME:
            return attr.value
    return "unknown"


def load_intermediate_from_chain(ca_chain_path: str | Path) -> x509.Certificate:
    """Pick the first cert in a concatenated chain PEM (intermediate first by convention)."""
    certs = _load_pem_x509_certificates(Path(ca_chain_path).read_bytes())
    if not certs:
        raise RuntimeError(f"No certificates found in {ca_chain_path}")
    return certs[0]


def sign_agent_card(
    card: dict,
    cert_path: str | Path,
    key_path: str | Path,
    intermediate_cert: x509.Certificate | None = None,
) -> dict:
    """Return one JWS signature object to append to card['signatures']."""
    leaf = x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
    private_key = serialization.load_pem_private_key(
        Path(key_path).read_bytes(), password=None
    )

    x5c = [_b64der(leaf)]
    if intermediate_cert is not None:
        x5c.append(_b64der(intermediate_cert))

    protected = {"alg": "RS256", "kid": _cert_organization(leaf), "x5c": x5c}
    protected_b64 = _b64url(
        json.dumps(protected, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    payload_b64 = _b64url(_canonical_payload(card))

    signing_input = f"{protected_b64}.{payload_b64}".encode("ascii")
    sig_bytes = private_key.sign(signing_input, asym_padding.PKCS1v15(), hashes.SHA256())

    return {"protected": protected_b64, "signature": _b64url(sig_bytes)}
