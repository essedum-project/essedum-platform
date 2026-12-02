from __future__ import annotations

import logging
import ssl
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.config import get_settings
from app.jws import load_intermediate_from_chain
from app.oauth_client import OAuthTokenCache
from app.routes import agent as agent_routes
from app.routes import fabric as fabric_routes


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    _configure_logging(s.LOG_LEVEL)
    log = logging.getLogger("app.lifespan")

    app.state.settings = s
    app.state.http_fabric = httpx.AsyncClient(
        base_url=s.FABRIC_BASE_URL,
        cert=(s.CLIENT_CERT, s.CLIENT_KEY),
        verify=True,
        timeout=httpx.Timeout(30.0, connect=10.0),
        headers={"User-Agent": f"{s.ADAPTER_NAME}/{s.ADAPTER_VERSION}"},
    )
    app.state.http_agent = httpx.AsyncClient(
        # SSE streams from agents (Phase B + Claude tool calls) can run for
        # several minutes before the first frame is flushed. Disable the read
        # timeout entirely; keep a sane connect timeout.
        timeout=httpx.Timeout(None, connect=10.0),
    )

    # Load the intermediate cert once at startup so the /register route can
    # JWS-sign agent cards (x5c = [leaf, intermediate]) without disk I/O per request.
    try:
        app.state.intermediate_cert = load_intermediate_from_chain(s.CA_CHAIN)
        log.info("Loaded intermediate cert from %s for JWS signing", s.CA_CHAIN)
    except Exception:
        app.state.intermediate_cert = None
        log.exception("Could not load intermediate cert from %s; /register signing disabled", s.CA_CHAIN)

    # OAuth token cache โ€” fetches a JWT from auth_service (via the ALB) and
    # caches it. Used by fabric.py to attach `Authorization: Bearer ...` on
    # outbound calls to the agent_proxy.
    if s.OAUTH_TOKEN_URL and s.OAUTH_CLIENT_ID and s.OAUTH_CLIENT_SECRET:
        app.state.oauth = OAuthTokenCache(
            token_url=s.OAUTH_TOKEN_URL,
            client_id=s.OAUTH_CLIENT_ID,
            client_secret=s.OAUTH_CLIENT_SECRET,
            refresh_skew=s.OAUTH_REFRESH_SKEW,
            verify_tls=s.OAUTH_VERIFY_TLS,
        )
        log.info("OAuth token cache enabled (token_url=%s, client_id=%s)",
                 s.OAUTH_TOKEN_URL, s.OAUTH_CLIENT_ID)
    else:
        app.state.oauth = None
        log.info("OAuth token cache DISABLED (OAUTH_TOKEN_URL/ID/SECRET not all set); "
                 "falling back to AGENT_BEARER_TOKEN=%s",
                 "set" if s.AGENT_BEARER_TOKEN else "unset")

    log.info(
        "Adapter ready (inbound_tls=%s fabric=%s agent=%s bearer=%s)",
        s.INBOUND_TLS_ENABLED,
        s.FABRIC_BASE_URL,
        s.AGENT_CALLBACK_URL or "(unset)",
        "set" if s.AGENT_BEARER_TOKEN else "unset",
    )
    try:
        yield
    finally:
        log.info("Shutting down")
        try:
            await app.state.http_agent.aclose()
        except Exception:
            log.exception("Agent http close error")
        try:
            await app.state.http_fabric.aclose()
        except Exception:
            log.exception("Fabric http close error")


app = FastAPI(title="adapter-gcp", version="0.1.0", lifespan=lifespan)
app.include_router(agent_routes.router)
app.include_router(fabric_routes.router)


def main() -> None:
    import uvicorn

    s = get_settings()
    kwargs: dict = {
        "host": s.HOST,
        "port": s.PORT,
        "log_level": s.LOG_LEVEL.lower(),
    }
    if s.INBOUND_TLS_ENABLED:
        kwargs.update(
            ssl_certfile=s.CLIENT_CERT,
            ssl_keyfile=s.CLIENT_KEY,
            ssl_ca_certs=s.CA_CHAIN,
            ssl_cert_reqs=ssl.CERT_OPTIONAL,
        )
    uvicorn.run("app.main:app", **kwargs)


if __name__ == "__main__":
    main()
