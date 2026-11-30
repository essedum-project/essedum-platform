"""Service-token verification for ICIP -> executor calls.

Accepts a Keycloak client-credentials JWT (audience essedum-training-executor),
verified against JWKS. A static token is supported for dev / kind only.
Fails closed: with auth enabled and nothing configured, every request is refused.
"""
import hmac
from functools import wraps
from typing import Callable, Optional

import jwt
from flask import jsonify, request

from .config import Config

_jwk_clients = {}


def _jwks_client(url: str) -> "jwt.PyJWKClient":
    if url not in _jwk_clients:
        _jwk_clients[url] = jwt.PyJWKClient(url, cache_keys=True)
    return _jwk_clients[url]


def _bearer() -> Optional[str]:
    h = request.headers.get("Authorization", "")
    return h[7:].strip() if h.startswith("Bearer ") else None


def verify_token(token: str, cfg: Config) -> bool:
    if cfg.static_token and hmac.compare_digest(token, cfg.static_token):
        return True
    if not cfg.jwks_url:
        return False
    try:
        key = _jwks_client(cfg.jwks_url).get_signing_key_from_jwt(token).key
        options = {"require": ["exp", "aud"]}
        jwt.decode(token, key, algorithms=["RS256", "ES256"],
                   audience=cfg.jwt_audience,
                   issuer=cfg.jwt_issuer or None, options=options)
        return True
    except jwt.PyJWTError:
        return False


def require_service_token(cfg: Config) -> Callable:
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not cfg.auth_enabled:
                return fn(*args, **kwargs)
            token = _bearer()
            if not token or not verify_token(token, cfg):
                return jsonify({"type": "about:blank", "title": "Unauthorized",
                                "status": 401, "detail": "service token required"}), 401
            return fn(*args, **kwargs)
        return wrapper
    return decorator
