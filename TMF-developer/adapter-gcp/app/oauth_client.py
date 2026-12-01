"""OAuth2 client-credentials token cache for the GCP adapter.

Fetches a JWT once from the ISNA auth_service (via the ALB /oauth2/token route)
and caches it until shortly before expiry. Thread-safe via an asyncio.Lock so
concurrent requests don't trigger duplicate token fetches.

Usage:
    from app.oauth_client import OAuthTokenCache

    cache = OAuthTokenCache(settings)
    token = await cache.get_token()
    headers["Authorization"] = f"Bearer {token}"
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class OAuthTokenCache:
    """Lazy fetch + in-memory cache for a client_credentials access token."""

    def __init__(
        self,
        token_url: str,
        client_id: str,
        client_secret: str,
        *,
        refresh_skew: int = 60,
        verify_tls: bool = True,
    ) -> None:
        self._token_url = token_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._refresh_skew = refresh_skew
        self._verify_tls = verify_tls

        self._token: str | None = None
        self._expires_at: float = 0.0
        self._lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return bool(self._token_url and self._client_id and self._client_secret)

    def _expired(self) -> bool:
        return (not self._token) or (time.time() >= self._expires_at - self._refresh_skew)

    async def get_token(self) -> str:
        """Return a valid access token, fetching/refreshing as needed."""
        if not self.configured:
            raise RuntimeError("OAuth token cache not configured (missing URL/client_id/secret)")

        if not self._expired():
            return self._token  # type: ignore[return-value]

        async with self._lock:
            if not self._expired():
                return self._token  # type: ignore[return-value]
            await self._refresh()
            return self._token  # type: ignore[return-value]

    async def _refresh(self) -> None:
        logger.info("Fetching new OAuth token from %s", self._token_url)
        async with httpx.AsyncClient(verify=self._verify_tls, timeout=15.0) as http:
            resp = await http.post(
                self._token_url,
                data={"grant_type": "client_credentials"},
                auth=(self._client_id, self._client_secret),
                headers={"Accept": "application/json"},
            )
        if resp.status_code != 200:
            raise RuntimeError(
                f"OAuth token endpoint returned {resp.status_code}: {resp.text[:200]}"
            )
        body: dict[str, Any] = resp.json()
        token = body.get("access_token")
        ttl = int(body.get("expires_in", 3600))
        if not token:
            raise RuntimeError(f"OAuth response missing access_token: {body}")
        self._token = token
        self._expires_at = time.time() + ttl
        logger.info("OAuth token cached (ttl=%ds, sub=%s)", ttl, body.get("sub", "?"))

    def invalidate(self) -> None:
        """Force a refresh on next get_token() (e.g. after a 401 from upstream)."""
        self._token = None
        self._expires_at = 0.0
