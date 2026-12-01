"""JWS Flattened JSON signing/verification for A2A-T Agent Cards.

Implements the same wire format used by the real Fabric (and by
[A2A-T/src/python/tests/test_fabric_e2e.py:_provider_signature]):

  agent_card.signatures = [
    {
      "protected": "<base64url(JSON header)>",
      "signature": "<base64url(RSA-SHA256 signature bytes)>"
    },
    ...
  ]

Protected header carries `alg`, `kid`, and `x5c` (the leaf-first cert chain).
The signed payload is the canonical JSON of the agent card with the
`signatures` field stripped (sort_keys=True, separators=(",", ":")).
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID


# Plural-loader compatibility shim. cryptography >= 36.0 ships
# x509.load_pem_x509_certificates(); older versions (e.g. Ubuntu 22.04's
# system python3-cryptography 3.4.8) only have the singular loader. We
# split the bundle by hand and call the singular loader on each block,
# which works on every version.
_PEM_CERT_RE = re.compile(
    rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
    re.DOTALL,
)


def _load_pem_x509_certificates(pem_bytes: bytes) -> list[x509.Certificate]:
    return [x509.load_pem_x509_certificate(m.group(0))
            for m in _PEM_CERT_RE.finditer(pem_bytes)]


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    s = s + "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode(s)


def _b64der(cert: x509.Certificate) -> str:
    """Standard (non-URL-safe) base64 DER per RFC 7515 §4.1.6."""
    return base64.b64encode(cert.public_bytes(Encoding.DER)).decode("ascii")


def _b64der_decode(s: str) -> x509.Certificate:
    return x509.load_der_x509_certificate(base64.b64decode(s))


def _canonical_payload(card: dict) -> bytes:
    payload = {k: v for k, v in card.items() if k != "signatures"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _cert_organization(cert: x509.Certificate) -> str:
    for attr in cert.subject:
        if attr.oid == NameOID.ORGANIZATION_NAME:
            return attr.value
    for attr in cert.subject:
        if attr.oid == NameOID.COMMON_NAME:
            return attr.value
    return "unknown"


def sign_agent_card(
    card: dict,
    cert_path: Path,
    key_path: Path,
    chain_paths: list[Path] | None = None,
) -> dict:
    """Return one JWS signature object to append to card['signatures']."""
    leaf = x509.load_pem_x509_certificate(cert_path.read_bytes())
    private_key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)

    x5c = [_b64der(leaf)]
    if chain_paths:
        for p in chain_paths:
            x5c.append(_b64der(x509.load_pem_x509_certificate(p.read_bytes())))

    protected = {"alg": "RS256", "kid": _cert_organization(leaf), "x5c": x5c}
    protected_b64 = _b64url(json.dumps(protected, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url(_canonical_payload(card))

    signing_input = f"{protected_b64}.{payload_b64}".encode("ascii")
    sig_bytes = private_key.sign(signing_input, asym_padding.PKCS1v15(), hashes.SHA256())

    return {"protected": protected_b64, "signature": _b64url(sig_bytes)}


def _verify_cert_chain(x5c: list[str], trust_anchors: list[x509.Certificate]) -> str | None:
    """Walk an x5c chain (leaf-first) and verify each link, ending at any
    cert in the trust_anchors bundle. Returns None on success, error string otherwise.

    Certs in x5c that already match one of the trust anchors are stripped before
    walking (avoids a self-signed-loop check when caller put the intermediate
    in x5c and we trust the intermediate directly).
    """
    try:
        chain = [_b64der_decode(c) for c in x5c]
    except Exception as exc:
        return f"cannot decode x5c entry: {exc}"

    anchor_ders = {a.public_bytes(Encoding.DER) for a in trust_anchors}
    chain = [c for c in chain if c.public_bytes(Encoding.DER) not in anchor_ders]
    if not chain:
        return None

    # Each cert in chain (except the last) must be signed by the next.
    for i in range(len(chain) - 1):
        try:
            chain[i + 1].public_key().verify(
                chain[i].signature,
                chain[i].tbs_certificate_bytes,
                asym_padding.PKCS1v15(),
                chain[i].signature_hash_algorithm,
            )
        except InvalidSignature:
            who = "leaf" if i == 0 else f"x5c[{i}]"
            return f"{who} not signed by next cert in chain"

    # The last cert in chain must be signed by some trust anchor.
    last = chain[-1]
    for anchor in trust_anchors:
        try:
            anchor.public_key().verify(
                last.signature,
                last.tbs_certificate_bytes,
                asym_padding.PKCS1v15(),
                last.signature_hash_algorithm,
            )
            return None
        except InvalidSignature:
            continue
    return "x5c does not chain up to any trusted CA"


def verify_signed_card(card: dict, ca_cert_path: Path) -> tuple[bool, str]:
    """Verify every JWS signature on the card. Returns (ok, reason)."""
    signatures = card.get("signatures") or []
    if not signatures:
        return False, "no signatures present"

    trust_anchors = _load_pem_x509_certificates(ca_cert_path.read_bytes())
    if not trust_anchors:
        return False, "trust bundle is empty"
    payload_b64 = _b64url(_canonical_payload(card))

    for idx, sig in enumerate(signatures):
        protected_b64 = sig.get("protected", "")
        sig_b64 = sig.get("signature", "")
        if not protected_b64 or not sig_b64:
            return False, f"signature[{idx}] malformed"

        try:
            protected_dict = json.loads(_b64url_decode(protected_b64))
        except Exception:
            return False, f"signature[{idx}] protected header not JSON"

        if protected_dict.get("alg") != "RS256":
            return False, f"signature[{idx}] unsupported alg {protected_dict.get('alg')!r}"

        x5c = protected_dict.get("x5c") or []
        if not x5c:
            return False, f"signature[{idx}] x5c chain missing"

        chain_err = _verify_cert_chain(x5c, trust_anchors)
        if chain_err:
            return False, f"signature[{idx}] {chain_err}"

        try:
            leaf = _b64der_decode(x5c[0])
            sig_bytes = _b64url_decode(sig_b64)
            signing_input = f"{protected_b64}.{payload_b64}".encode("ascii")
            leaf.public_key().verify(sig_bytes, signing_input, asym_padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature:
            return False, f"signature[{idx}] does not match canonical payload"
        except Exception as exc:
            return False, f"signature[{idx}] verification error: {exc}"

    return True, "ok"
