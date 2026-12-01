"""auth_service — minimal OAuth 2.0 Authorization Server (Python replacement
for the old Spring Boot Oauth2Server jar).

Endpoints (RFC 6749 / RFC 7517 / RFC 8414 compliant):

  POST /oauth2/token
        client_credentials grant. Accepts client_id+client_secret either via
        HTTP Basic auth or as form fields. Returns a signed RS256 JWT.

  GET  /oauth2/jwks
        Public key set (JWK). Used by resource servers (agent_proxy, etc.)
        to verify the access tokens this service issues.

  GET  /.well-known/oauth-authorization-server
        Discovery metadata.

  GET  /healthz
        Liveness probe.

Design:
  * Stateless. Tokens are self-contained JWTs; no DB.
  * One RSA keypair (RS256). Generated at startup unless KEY_PATH points to
    an existing PEM (which lets you survive restarts without invalidating
    previously-issued tokens).
  * One registered client. Hardcoded defaults match the old Java config
    (`isna-catalyst-client` / `jmfSgtmhZokojgQ51VUd`). Override via env.
  * No refresh tokens (client_credentials doesn't need them per RFC 6749 ยง4.4.3).
"""

from __future__ import annotations

import base64
import logging
import secrets
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI, Form, HTTPException, Request, status
from fastapi.responses import JSONResponse
from jose import jwk, jwt
from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("auth_service")


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AUTH_", env_file=".env", extra="ignore")

    HOST: str = "0.0.0.0"
    PORT: int = 8084

    # Issuer URI advertised in tokens and discovery doc. Set this to the
    # public-facing URL when behind the ALB, e.g. "https://tmfdemo.idemo-ppc.com".
    ISSUER: str = "http://100.88.40.47:8084"

    # OAuth client (matches the old Java service for drop-in compatibility).
    CLIENT_ID: str = "isna-catalyst-client"
    CLIENT_SECRET: str = "jmfSgtmhZokojgQ51VUd"

    # Token lifetime (seconds).
    TOKEN_TTL: int = 3600

    # If set to a path that exists, load the RSA private key from there.
    # If unset or path missing, generate a fresh key at startup AND write it
    # to that path (so the next restart can reuse it). Set to "" to never persist.
    KEY_PATH: str = "./auth_service_rsa.pem"

    KID: str = "auth-service-key-1"

    LOG_LEVEL: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()


# --------------------------------------------------------------------------- #
# Key management
# --------------------------------------------------------------------------- #

class _Keys:
    private_pem: bytes
    public_pem: bytes
    public_jwk: dict
    kid: str


_KEYS = _Keys()


def _load_or_generate_keys(s: Settings) -> None:
    """Populate _KEYS with either a loaded or freshly-generated RSA keypair."""
    path = Path(s.KEY_PATH) if s.KEY_PATH else None

    if path and path.exists():
        logger.info("Loading RSA private key from %s", path)
        priv = serialization.load_pem_private_key(path.read_bytes(), password=None)
    else:
        logger.info("Generating fresh RSA-2048 keypair")
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        if path:
            path.write_bytes(
                priv.private_bytes(
                    encoding=serialization.Encoding.PEM,
                    format=serialization.PrivateFormat.PKCS8,
                    encryption_algorithm=serialization.NoEncryption(),
                )
            )
            logger.info("Wrote new key to %s", path)

    pub = priv.public_key()
    _KEYS.private_pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    _KEYS.public_pem = pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    # Build JWK from the public key for /oauth2/jwks
    key = jwk.construct(_KEYS.public_pem.decode("utf-8"), algorithm="RS256")
    j = key.to_dict()
    j["kid"] = s.KID
    j["use"] = "sig"
    j["alg"] = "RS256"
    _KEYS.public_jwk = j
    _KEYS.kid = s.KID


# --------------------------------------------------------------------------- #
# Client authentication
# --------------------------------------------------------------------------- #

def _check_client(request: Request, settings: Settings,
                  form_client_id: str | None,
                  form_client_secret: str | None) -> str:
    """Verify client credentials from Basic auth OR form body. Returns client_id."""
    cid: str | None = None
    csec: str | None = None

    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("basic "):
        try:
            raw = base64.b64decode(auth.split(" ", 1)[1]).decode("utf-8")
            cid, csec = raw.split(":", 1)
        except Exception:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid_client",
                                headers={"WWW-Authenticate": "Basic"})

    # Form fallback (RFC 6749 ยง2.3.1 — clients MAY include credentials in body)
    if cid is None:
        cid = form_client_id
        csec = form_client_secret

    if not cid or not csec:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid_client",
                            headers={"WWW-Authenticate": "Basic"})

    if not (secrets.compare_digest(cid, settings.CLIENT_ID) and
            secrets.compare_digest(csec, settings.CLIENT_SECRET)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid_client",
                            headers={"WWW-Authenticate": "Basic"})

    return cid


# --------------------------------------------------------------------------- #
# FastAPI app
# --------------------------------------------------------------------------- #

app = FastAPI(title="ISNA OAuth2 Authorization Server", version="0.1.0")


@app.on_event("startup")
def _startup() -> None:
    s = get_settings()
    logging.basicConfig(
        level=getattr(logging, s.LOG_LEVEL.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    _load_or_generate_keys(s)
    logger.info("auth_service ready on :%d (issuer=%s, client=%s, kid=%s)",
                s.PORT, s.ISSUER, s.CLIENT_ID, _KEYS.kid)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/oauth2/jwks")
def jwks() -> dict:
    """Public key set — resource servers fetch this to verify access tokens."""
    return {"keys": [_KEYS.public_jwk]}


@app.get("/.well-known/oauth-authorization-server")
def discovery() -> dict:
    s = get_settings()
    return {
        "issuer": s.ISSUER,
        "token_endpoint": f"{s.ISSUER}/oauth2/token",
        "jwks_uri": f"{s.ISSUER}/oauth2/jwks",
        "grant_types_supported": ["client_credentials"],
        "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        "response_types_supported": ["token"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    scope: str | None = None


@app.post("/oauth2/token", response_model=TokenResponse)
def token(
    request: Request,
    grant_type: Annotated[str, Form()],
    scope: Annotated[str | None, Form()] = None,
    client_id: Annotated[str | None, Form()] = None,
    client_secret: Annotated[str | None, Form()] = None,
    settings: Settings = Depends(get_settings),
):
    if grant_type != "client_credentials":
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"unsupported_grant_type: {grant_type}")

    cid = _check_client(request, settings, client_id, client_secret)

    now = int(time.time())
    claims = {
        "iss": settings.ISSUER,
        "sub": cid,
        "aud": cid,
        "iat": now,
        "nbf": now,
        "exp": now + settings.TOKEN_TTL,
        "jti": uuid.uuid4().hex,
        "client_id": cid,
    }
    if scope:
        claims["scope"] = scope

    access_token = jwt.encode(
        claims,
        _KEYS.private_pem.decode("utf-8"),
        algorithm="RS256",
        headers={"kid": _KEYS.kid, "typ": "JWT"},
    )
    logger.info("issued token: sub=%s exp=%d jti=%s", cid, claims["exp"], claims["jti"])

    return JSONResponse(
        content={
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": settings.TOKEN_TTL,
            **({"scope": scope} if scope else {}),
        },
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def main() -> None:
    import uvicorn
    s = get_settings()
    uvicorn.run("main:app", host=s.HOST, port=s.PORT, log_level=s.LOG_LEVEL.lower())


if __name__ == "__main__":
    main()
