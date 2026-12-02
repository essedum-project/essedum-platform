"""status_service — simulated site-status backend for network operations.

Runs on port 8085. Maintains an in-memory set of "red" sites.
A site not in the set is green.

Endpoints:
  POST /api/site/{site_id}/set     Mark site red (add to red-set)
  POST /api/site/{site_id}/reset   Mark site green (remove from red-set)
  GET  /api/site/{site_id}/status  Query current site status
  GET  /healthz                    Liveness probe

Run:
  uvicorn main:app --host 0.0.0.0 --port 8085

Config (env, prefix STATUS_)
  STATUS_HOST       0.0.0.0
  STATUS_PORT       8085
  STATUS_LOG_LEVEL  INFO
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from functools import lru_cache

import httpx
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("status_service")

# Incident payload sent to the agent gateway when a site is marked red.
# (IP backbone congestion -> MPLS-TE reroute scenario.)
_INCIDENT_PAYLOAD: dict = {
    "incident_id": "COMPL-2026-04871",
    "goal": "Resolve video degradation on BIP-VIDEO-001",
    "node": "PE-CORE-03",
    "interface": "TenGigE0/0/1",
    "tunnel": "TUN-BACKBONE-07",
    "symptom": "queue_congestion",
    "affected_node": "PE-CORE-03",
    "affected_device_type": "ASR9001",
    "telemetry": {
        "tx_util_pct": 97.3,
        "ef_queue_depth_ms": 62,
        "drop_rate_pps": 12400,
        "mpls_te_load_pct": 98,
        "utilisation_trend": "linear ramp 52%->97% over 40m",
    },
    "alarms": [
        {"alarmId": "ALM-88412", "severity": "CRITICAL", "message": "Tx exceeded 90%"}
    ],
    "kpi_breaches": {
        "latency_ms": 145,
        "jitter_ms": 18,
        "loss_pct": 0.42,
        "mos": 2.1,
        "throughput_mbps": 31,
    },
}

# Strong refs to in-flight fire-and-forget tasks (so they aren't GC'd mid-run).
_background_tasks: set[asyncio.Task] = set()


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STATUS_", env_file=".env", extra="ignore")

    HOST: str = "0.0.0.0"
    PORT: int = 8089
    LOG_LEVEL: str = "INFO"

    # Agent invocation triggered when a site is marked red (fire-and-forget).
    INVOKE_ENABLED: bool = True
    INVOKE_URL: str = "http://100.88.3.85:32727/agents/invoke/stream"
    INVOKE_AGENT_ID: str = "tmf-supervisor-agent"
    INVOKE_LLM_PROVIDER: str = "azure_openai"
    INVOKE_LLM_MODEL: str = "gpt-4"


@lru_cache
def get_settings() -> Settings:
    return Settings()


# --------------------------------------------------------------------------- #
# In-memory state
# --------------------------------------------------------------------------- #

class _Registry:
    """In-memory registry of red sites."""
    def __init__(self) -> None:
        self.red_sites: set[str] = set()

    def set_red(self, site_id: str) -> None:
        """Add site to red-set."""
        self.red_sites.add(site_id)
        logger.info("site %s marked red", site_id)

    def reset_green(self, site_id: str) -> None:
        """Remove site from red-set (idempotent)."""
        self.red_sites.discard(site_id)
        logger.info("site %s marked green", site_id)

    def get_status(self, site_id: str) -> str:
        """Return status: 'red' if in red-set, else 'green'."""
        return "red" if site_id in self.red_sites else "green"


_registry = _Registry()


# --------------------------------------------------------------------------- #
# Agent invocation (fire-and-forget on site -> red)
# --------------------------------------------------------------------------- #

async def _invoke_agent_stream(site_id: str) -> None:
    """POST the incident to the agent gateway's streaming endpoint and drain the
    SSE in the background so the gateway actually runs the workflow.

    Runs detached from the request that triggered it; never raises into the caller.
    """
    s = get_settings()
    payload = {
        "agent_id": s.INVOKE_AGENT_ID,
        "message": json.dumps(_INCIDENT_PAYLOAD),
        "streaming": True,
        "llm_provider": s.INVOKE_LLM_PROVIDER,
        "llm_model": s.INVOKE_LLM_MODEL,
    }
    # No read timeout: the stream stays open until the agent reaches its first
    # pause (e.g. HITL approval). We discard the events — we only need to trigger.
    timeout = httpx.Timeout(connect=10.0, read=None, write=10.0, pool=10.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, verify=False) as client:
            async with client.stream("POST", s.INVOKE_URL, json=payload) as resp:
                logger.info(
                    "Triggered agent invoke for site %s -> %s (HTTP %s)",
                    site_id, s.INVOKE_URL, resp.status_code,
                )
                async for _line in resp.aiter_lines():
                    pass
        logger.info("Agent invoke stream finished for site %s", site_id)
    except Exception as e:  # noqa: BLE001 - fire-and-forget must not surface errors
        logger.warning("Agent invoke trigger failed for site %s: %s", site_id, e)


def _trigger_agent_invoke(site_id: str) -> None:
    """Schedule the agent invocation without blocking the caller."""
    s = get_settings()
    if not s.INVOKE_ENABLED:
        logger.info("Agent invoke disabled (STATUS_INVOKE_ENABLED=false); skipping for %s", site_id)
        return
    task = asyncio.create_task(_invoke_agent_stream(site_id))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


# --------------------------------------------------------------------------- #
# Lifespan
# --------------------------------------------------------------------------- #

@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    logging.basicConfig(
        level=getattr(logging, s.LOG_LEVEL.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logger.info("status_service ready on :%d", s.PORT)
    try:
        yield
    finally:
        pass


app = FastAPI(
    title="Status Service",
    description="Simulated site-status backend for network operations.",
    version="1.0.0",
    lifespan=lifespan,
)


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}


@app.post("/api/site/{site_id}/set")
async def set_site(site_id: str, request: Request) -> JSONResponse:
    """Mark site as red (add to red-set)."""
    try:
        status_val = _registry.get_status(site_id)
        if status_val:
            if status_val != "red":
                _registry.set_red(site_id)
                # Fire-and-forget: kick off the supervisor workflow; do not wait for it.
                _trigger_agent_invoke(site_id)
            else:
               logger.info("site %s already red, skipping", site_id)
        return JSONResponse(
            {"site_id": site_id, "status": "red"},
            status_code=status.HTTP_200_OK
        )
    except Exception as e:
        logger.error("Error in set_site: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error"
        ) from e


@app.post("/api/site/{site_id}/reset")
async def reset_site(site_id: str, request: Request) -> JSONResponse:
    """Mark site as green (remove from red-set, idempotent)."""
    try:
        _registry.reset_green(site_id)
        return JSONResponse(
            {"site_id": site_id, "status": "green"},
            status_code=status.HTTP_200_OK
        )
    except Exception as e:
        logger.error("Error in reset_site: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error"
        ) from e


@app.get("/api/site/{site_id}/status")
async def get_status(site_id: str, request: Request) -> JSONResponse:
    """Query current site status."""
    try:
        status_val = _registry.get_status(site_id)
        return JSONResponse(
            {"site_id": site_id, "status": status_val},
            status_code=status.HTTP_200_OK
        )
    except Exception as e:
        logger.error("Error in get_status: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error"
        ) from e


def main() -> None:
    import uvicorn
    s = get_settings()
    uvicorn.run("main:app", host=s.HOST, port=s.PORT,
                log_level=s.LOG_LEVEL.lower())


if __name__ == "__main__":
    main()
