"""ui_gateway — UI-facing gateway for the ISNA UI.

Runs on a GCP VM (or Cloud Run). The UI talks ONLY to this service.

Responsibilities
  1. Hold the OAuth client_id/client_secret. On startup (and on 401 / token
     expiry) fetch an access_token from auth_service at  {ALB}/oauth2/token .
  2. Cache the token in-memory until ~60 s before expiry; auto-refresh.
  3. Expose UI-friendly REST endpoints. Each one proxies to the corresponding
     agent_proxy endpoint at {ALB}/...  with  Authorization: Bearer <token>.
  4. SSE pass-through for /api/conversations/stream .

Wire-up
                 ┌──────────────┐
   UI ─────────► │  ui_gateway  │ ── POST /oauth2/token ──► AWS ALB :443
                 │ (this svc)   │ ── GET  /execution-history ─► AWS ALB :443
                 └──────────────┘   (ALB default rule → agent_proxy :8082)

Run
  uvicorn main:app --host 0.0.0.0 --port 9000

Config (env, prefix UIGW_)
  UIGW_ALB_BASE       e.g. https://tmfdemo.idemo-ppc.com
  UIGW_CLIENT_ID      isna-catalyst-client
  UIGW_CLIENT_SECRET  jmfSgtmhZokojgQ51VUd
  UIGW_CORS_ORIGINS   comma-separated allowed origins for the UI
  UIGW_LOG_LEVEL      INFO
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from functools import lru_cache
from typing import AsyncIterator

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("ui_gateway")


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="UIGW_", env_file=".env", extra="ignore")

    HOST: str = "0.0.0.0"
    PORT: int = 9000

    # Public ALB base — same host you use for /a2a/ + /oauth2/.
    ALB_BASE: str = "http://internal-isna-alb.us-east-1.elb.amazonaws.com"

    # OAuth client_credentials (same client agent_proxy verifies).
    CLIENT_ID: str = "isna-catalyst-client"
    CLIENT_SECRET: str = "jmfSgtmhZokojgQ51VUd"
    TOKEN_PATH: str = "/oauth2/token"
    TOKEN_REFRESH_SKEW: int = 60        # refresh this many seconds before exp

    # Upstream timeouts (seconds). None on read so SSE can hang open.
    HTTP_CONNECT_TIMEOUT: float = 10.0
    HTTP_READ_TIMEOUT: float | None = None

    # CORS for the UI.
    CORS_ORIGINS: str = "*"             # comma-sep, "*" only for dev
    CORS_ALLOW_CREDENTIALS: bool = False

    LOG_LEVEL: str = "INFO"

    # Boyle Fabric mTLS — used by POST /api/test (Test button).
    FABRIC_BASE: str = "https://agent-fabric-api.boyle-rc.org"
    FABRIC_CERT: str = ""   # absolute path to infosys.cert.pem
    FABRIC_KEY: str = ""    # absolute path to infosys.key.pem
    FABRIC_KID: str = "infosys--infosys-network-triaging-agent-c1989910"
    FABRIC_AGENT_ID: str = "9d58a9e9-04c1-4f13-9b55-692c97a13f92"


@lru_cache
def get_settings() -> Settings:
    return Settings()


# --------------------------------------------------------------------------- #
# Token cache
# --------------------------------------------------------------------------- #

class _Token:
    value: str | None = None
    expires_at: float = 0.0
    lock: asyncio.Lock

    def __init__(self) -> None:
        self.lock = asyncio.Lock()


_TOKEN = _Token()


async def _fetch_token(client: httpx.AsyncClient, s: Settings) -> None:
    """Hit auth_service via the ALB, store the access token + expiry."""
    url = s.ALB_BASE.rstrip("/") + s.TOKEN_PATH
    data = {
        "grant_type": "client_credentials",
        "client_id": s.CLIENT_ID,
        "client_secret": s.CLIENT_SECRET,
    }
    r = await client.post(url, data=data,
                          headers={"Accept": "application/json"})
    if r.status_code != 200:
        logger.error("token endpoint %s returned %d: %s",
                     url, r.status_code, r.text)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                            f"auth service refused: {r.status_code} {r.text}")
    body = r.json()
    _TOKEN.value = body["access_token"]
    _TOKEN.expires_at = time.time() + int(body.get("expires_in", 3600))
    logger.info("got new access_token, expires in %ds",
                int(_TOKEN.expires_at - time.time()))


async def _get_token(app: FastAPI, force_refresh: bool = False) -> str:
    s: Settings = app.state.settings
    client: httpx.AsyncClient = app.state.http
    async with _TOKEN.lock:
        now = time.time()
        if (force_refresh or _TOKEN.value is None
                or now >= _TOKEN.expires_at - s.TOKEN_REFRESH_SKEW):
            await _fetch_token(client, s)
        return _TOKEN.value  # type: ignore[return-value]


# --------------------------------------------------------------------------- #
# Upstream call helper
# --------------------------------------------------------------------------- #

async def _proxy_json(app: FastAPI, method: str, path: str,
                      *, params: dict | None = None,
                      json_body: dict | None = None) -> JSONResponse:
    """Forward a non-streaming request to the ALB, attach Bearer token,
    auto-retry once on 401."""
    s: Settings = app.state.settings
    client: httpx.AsyncClient = app.state.http
    url = s.ALB_BASE.rstrip("/") + path

    for attempt in (1, 2):
        token = await _get_token(app, force_refresh=(attempt == 2))
        r = await client.request(
            method, url,
            params=params,
            json=json_body,
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/json"},
        )
        if r.status_code != 401 or attempt == 2:
            break
        logger.info("upstream 401, refreshing token and retrying once")

    try:
        body = r.json()
    except ValueError:
        body = {"raw": r.text}
    return JSONResponse(content=body, status_code=r.status_code)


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
    app.state.settings = s
    app.state.http = httpx.AsyncClient(
        timeout=httpx.Timeout(s.HTTP_READ_TIMEOUT, connect=s.HTTP_CONNECT_TIMEOUT),
        follow_redirects=False,
    )
    # Separate mTLS client for Boyle Fabric (Test button trigger).
    if s.FABRIC_CERT and s.FABRIC_KEY:
        app.state.fabric_http = httpx.AsyncClient(
            cert=(s.FABRIC_CERT, s.FABRIC_KEY),
            timeout=httpx.Timeout(None, connect=10.0),
            follow_redirects=False,
        )
        logger.info("Fabric mTLS client ready (kid=%s)", s.FABRIC_KID)
    else:
        app.state.fabric_http = None
        logger.warning("UIGW_FABRIC_CERT/KEY not set — POST /api/test will return 503")
    # Best-effort prefetch a token so first UI call is fast.
    try:
        await _get_token(app)
    except Exception:
        logger.warning("token prefetch failed; will retry on first request")
    logger.info("ui_gateway ready on :%d (alb=%s)", s.PORT, s.ALB_BASE)
    try:
        yield
    finally:
        await app.state.http.aclose()
        if app.state.fabric_http:
            await app.state.fabric_http.aclose()


app = FastAPI(title="ISNA UI Gateway", version="0.1.0", lifespan=lifespan)


@app.on_event("startup")
def _install_cors() -> None:
    s = get_settings()
    origins = [o.strip() for o in s.CORS_ORIGINS.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins or ["*"],
        allow_credentials=s.CORS_ALLOW_CREDENTIALS,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )


# --------------------------------------------------------------------------- #
# Routes — read-only DB endpoints exposed to the UI
# --------------------------------------------------------------------------- #

@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "alb": get_settings().ALB_BASE}


@app.get("/api/agents")
async def list_agents(request: Request):
    return await _proxy_json(request.app, "GET", "/agents")


@app.get("/api/agents/by-url")
async def get_agent_by_url(url: str, request: Request):
    return await _proxy_json(request.app, "GET", "/agents/by-url",
                             params={"url": url})


@app.get("/api/conversations")
async def list_conversations(
    request: Request,
    task_id: str | None = None,
    req_type: str | None = None,
    state: str | None = None,
    kid: str | None = None,
    agent_id: str | None = None,
    agent_status: str | None = None,
    limit: int = 100,
    offset: int = 0,
):
    params = {k: v for k, v in {
        "task_id": task_id, "req_type": req_type, "state": state,
        "kid": kid, "agent_id": agent_id, "agent_status": agent_status,
        "limit": limit, "offset": offset,
    }.items() if v is not None}
    return await _proxy_json(request.app, "GET", "/conversations",
                             params=params)


@app.get("/api/execution-history")
async def list_execution_history(
    request: Request,
    context_id: str | None = None,
    task_id: str | None = None,
    kid: str | None = None,
    agent_id: str | None = None,
    execution_status: str | None = None,
    limit: int = 100,
    offset: int = 0,
):
    params = {k: v for k, v in {
        "context_id": context_id, "task_id": task_id, "kid": kid,
        "agent_id": agent_id, "execution_status": execution_status,
        "limit": limit, "offset": offset,
    }.items() if v is not None}
    return await _proxy_json(request.app, "GET", "/execution-history",
                             params=params)


@app.get("/api/execution-status")
async def get_execution_status(kid: str, request: Request):
    return await _proxy_json(request.app, "GET", "/get-execution-status",
                             params={"kid": kid})


# --------------------------------------------------------------------------- #
# Site status (red / green) — proxied to agent_proxy โ†’ status_service
#
#   POST /api/site/{site_id}/set     mark site red
#   POST /api/site/{site_id}/reset   mark site green (idempotent)
#   GET  /api/site/{site_id}/status  query current site status
#
# Backend chain:
#   UI โ†’ ui_gateway โ†’ ALB (default rule, TG-TMF-8082)
#      โ†’ agent_proxy :8082 (JWT verify)
#      โ†’ status_service :8085 on 100.88.40.49
# --------------------------------------------------------------------------- #

@app.post("/api/site/{site_id}/set")
async def site_set(site_id: str, request: Request):
    return await _proxy_json(request.app, "POST",
                             f"/api/site/{site_id}/set")


@app.post("/api/site/{site_id}/reset")
async def site_reset(site_id: str, request: Request):
    return await _proxy_json(request.app, "POST",
                             f"/api/site/{site_id}/reset")


@app.get("/api/site/{site_id}/status")
async def site_status(site_id: str, request: Request):
    return await _proxy_json(request.app, "GET",
                             f"/api/site/{site_id}/status")


# --------------------------------------------------------------------------- #
# HITL approvals
#
#   GET  /api/approvals/pending              list executions awaiting approval
#   POST /api/executions/{id}/resume         resume a paused execution
#
# Backend chain:
#   UI → ui_gateway → ALB → agent_proxy :8082 (JWT verify)
#
# Note: /api/approvals/pending is not yet implemented on agent_proxy; the UI
# falls back to mock data in api.ts until the backend team adds it.
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# Test button — POST /api/test
#
# Fires the hardcoded A2A-T fault-management task at Boyle Fabric over mTLS
# and returns immediately (fire-and-forget).  The actual agent execution flows
# through adapter-gcp → agent_proxy → NTA agent and will surface in the
# notification bell via /api/approvals/pending polling.
#
# Config (env, prefix UIGW_):
#   UIGW_FABRIC_CERT      absolute path to infosys.cert.pem
#   UIGW_FABRIC_KEY       absolute path to infosys.key.pem
#   UIGW_FABRIC_KID       agent KID  (default: infosys--infosys-network-triaging-agent-c1989910)
#   UIGW_FABRIC_AGENT_ID  X-Agent-Id (default: 9d58a9e9-04c1-4f13-9b55-692c97a13f92)
#   UIGW_FABRIC_BASE      Boyle Fabric base URL (default: https://agent-fabric-api.boyle-rc.org)
# --------------------------------------------------------------------------- #

_FABRIC_PAYLOAD: dict = {
    "message": {
        "messageId": "msg-test-1",
        "role": "ROLE_USER",
        "parts": [
            {
                "text": (
                    "Investigate service degradation for BIP-VIDEO-001 "
                    "(P1 CRITICAL) BACKBONE-TRK-07-segment."
                ),
                "metadata": {
                    "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
                        "taskDescription": (
                            "InvestigateServiceDegradation: BIP-VIDEO-001 "
                            "breaching SLA-BIP-VIDEO-PLAT."
                        ),
                        "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT",
                        "targetObject": {
                            "identifier": "BIP-VIDEO-001",
                            "objectType": "Service",
                            "attributes": {
                                "affectedServiceId": "BIP-VIDEO-001",
                                "slaProfile": "SLA-BIP-VIDEO-PLAT",
                                "backboneHint": "BACKBONE-TRK-07-segment",
                                "correlationId": "COMPL-2026-04871",
                                "customerId": "ENT-001",
                                "kpiBreaches": {
                                    "latencyMs": 145,
                                    "jitterMs": 18,
                                    "packetLossPct": 0.42,
                                    "mos": 2.1,
                                    "throughputMbps": 31,
                                },
                            },
                        },
                        "environmentalInfo": {
                            "eventTime": "2026-05-06T09:00:00Z",
                            "domains": ["NETWORK_DOMAIN_IP", "NETWORK_DOMAIN_TRANSPORT"],
                            "networkLayer": "NETWORK_LAYER_NETWORK",
                            "additionalContext": {
                                "backboneHint": "BACKBONE-TRK-07-segment",
                                "correlationId": "COMPL-2026-04871",
                            },
                        },
                        "constraints": {"priority": "TASK_PRIORITY_HIGH"},
                    }
                },
            }
        ],
    },
    "extensions": ["https://github.com/a2a-t/extensions-telecom/task-t/nl/v1"],
}


async def _fire_fabric_trigger(
    client: httpx.AsyncClient, url: str, agent_id: str
) -> None:
    """Fire-and-forget: POST to Boyle Fabric over mTLS and drain the SSE stream."""
    try:
        async with client.stream(
            "POST", url,
            json=_FABRIC_PAYLOAD,
            headers={
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "X-Agent-Id": agent_id,
            },
        ) as r:
            logger.info("Fabric trigger response status: %d", r.status_code)
            async for _ in r.aiter_bytes():
                pass
    except Exception as exc:
        logger.warning("Fabric trigger failed: %s", exc)


@app.post("/api/test")
async def trigger_test_execution(request: Request):
    """Trigger a live A2A-T agent execution via the Test button in tmf-ui."""
    s: Settings = request.app.state.settings
    client: httpx.AsyncClient | None = getattr(request.app.state, "fabric_http", None)
    if client is None:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "Fabric mTLS not configured. "
                    "Set UIGW_FABRIC_CERT and UIGW_FABRIC_KEY in the environment."
                )
            },
        )
    url = s.FABRIC_BASE.rstrip("/") + f"/a2a/{s.FABRIC_KID}/message:stream"
    asyncio.create_task(_fire_fabric_trigger(client, url, s.FABRIC_AGENT_ID))
    return {"ok": True, "status": "IN_PROGRESS", "execution_id": "fabric-trigger", "kid": s.FABRIC_KID}


@app.get("/api/approvals/pending")
async def approvals_pending(request: Request):
    return await _proxy_json(request.app, "GET", "/api/approvals/pending")


@app.post("/api/executions/{execution_id}/resume")
async def resume_execution(execution_id: str, request: Request):
    """Forward HITL resume to agent_proxy.

    agent_proxy returns a StreamingResponse (SSE).  _proxy_json() would buffer
    the entire SSE body before returning, blocking for the full agent run
    (minutes).  Instead we open a streaming connection, check the status code
    immediately, and return a JSON acknowledgement without reading the body.
    """
    try:
        json_body = await request.json()
    except Exception:
        json_body = {}

    s: Settings = request.app.state.settings
    client: httpx.AsyncClient = request.app.state.http
    url = s.ALB_BASE.rstrip("/") + f"/executions/{execution_id}/resume"

    for attempt in (1, 2):
        token = await _get_token(request.app, force_refresh=(attempt == 2))
        try:
            async with client.stream(
                "POST", url,
                json=json_body,
                headers={"Authorization": f"Bearer {token}",
                         "Content-Type": "application/json"},
            ) as resp:
                if resp.status_code == 401 and attempt == 1:
                    continue  # retry with refreshed token
                if resp.status_code >= 400:
                    err_body = (await resp.aread()).decode("utf-8", errors="replace")
                    logger.warning("resume upstream %s for %s: %s",
                                   resp.status_code, execution_id, err_body[:200])
                    return JSONResponse(
                        content={"error": err_body[:500]},
                        status_code=resp.status_code,
                    )
                # 2xx — resume accepted.  Do NOT buffer the SSE body; return
                # immediately so the browser gets a fast acknowledgement.
                return JSONResponse(
                    content={"status": "resuming", "execution_id": execution_id},
                    status_code=200,
                )
        except httpx.HTTPError as exc:
            logger.exception("resume stream to %s failed", url)
            return JSONResponse(content={"error": str(exc)}, status_code=502)

    return JSONResponse(content={"error": "authentication failed"}, status_code=401)


# --------------------------------------------------------------------------- #
# tmf-ui shim layer  (/backend/*)
#
# The tmf-ui SPA (Vite/React, runs on :3000) calls a flat /backend/* contract
# that the colleague originally served from a local mock backend
# (tmf-ui/backend/main.py). Instead of pointing the UI at the mock, we expose
# the same contract here and delegate red/green state to the real
# status_service via the existing /api/site/{site_id}/* routes.
#
# Deploy: in the UI "Backend Configuration" settings modal, replace each
#         http://localhost:9000/backend/* URL with the public ui_gateway URL,
#         e.g. http://34.172.115.172:9000/backend/*
#
# Tunables (env, prefix UIGW_):
#   UIGW_SHIM_SITE_ID         site whose red/green state backs the UI  (SITE-101)
#   UIGW_SHIM_AUTO_RED_DELAY  seconds after monitor.start to auto-set red (10)
# --------------------------------------------------------------------------- #

UI_SHIM_SITE_ID: str = os.getenv("UIGW_SHIM_SITE_ID", "SITE-101")
UI_SHIM_AUTO_RED_DELAY_SEC: float = float(os.getenv("UIGW_SHIM_AUTO_RED_DELAY", "10"))


class _MonitorState:
    status: str = "STOPPED"  # "STARTED" | "STOPPED"
    transition_task: asyncio.Task | None = None


_MONITOR = _MonitorState()


async def _get_site_state(app: FastAPI) -> str:
    """Read current site red/green via /api/site/{id}/status, map to UI vocab.
    Defaults to HEALTHY on any error so the UI doesn't show a false alarm."""
    try:
        resp = await _proxy_json(app, "GET",
                                 f"/api/site/{UI_SHIM_SITE_ID}/status")
        body = json.loads(resp.body)
    except Exception:
        logger.exception("shim: failed to read site status")
        return "HEALTHY"
    return "UNHEALTHY" if str(body.get("status", "")).lower() == "red" else "HEALTHY"


async def _set_site(app: FastAPI, action: str) -> None:
    """action = 'set' (mark red) | 'reset' (mark green). Best-effort."""
    try:
        await _proxy_json(app, "POST",
                          f"/api/site/{UI_SHIM_SITE_ID}/{action}")
    except Exception:
        logger.exception("shim: failed to %s site", action)


def _kpi_metrics(state: str) -> dict:
    if state == "UNHEALTHY":
        return {
            "txUtil": round(random.uniform(93.0, 99.0), 1),
            "efDropRate": int(random.uniform(10000, 15000)),
            "afDropRate": int(random.uniform(700, 950)),
            "beDropRate": int(random.uniform(300, 420)),
            "rsvpUtil": round(random.uniform(95.0, 99.0), 1),
        }
    return {
        "txUtil": round(random.uniform(18.0, 42.0), 1),
        "efDropRate": 0,
        "afDropRate": 0,
        "beDropRate": 0,
        "rsvpUtil": round(random.uniform(28.0, 45.0), 1),
    }


def _live_alert_list(state: str) -> list[dict]:
    if state != "UNHEALTHY":
        return []
    return [{
        "id": "ALT-LIVE-001",
        "description": "Anomaly Detected \u2014 Network Degradation",
        "descriptionShort": "Live telemetry anomaly \u2014 degradation in progress",
        "nodeId": "PE-CORE-03",
        "severity": "critical",
        "lifecycle": "OPEN",
        "actionStatus": "UNACTIONED",
        "ticketId": None,
        "lastOccurrence": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "hasAction": True,
        "workflowAvailable": True,
    }]


# Verbatim copy of WORKFLOW_STEPS from tmf-ui/backend/state.py so the UI
# animates the same 4-step Triaging/RCA/MOP/Remediation sequence.
_MOP_PLAN = (
    "## Method of Procedure \u2014 MPLS-TE Congestion Reroute\n\n"
    "**Change Reference:** CAB-2026-NET-007\n"
    "**Risk Score:** 0.18 (LOW)\n"
    "**Rollback:** Automated via gNMI KPI threshold breach\n\n"
    "### Pre-Flight Checks\n"
    "1. Confirm TRK-11 (P-CORE-06 \u2192 CORE-01) has \u22654.5 Gbps available headroom\n"
    "2. Verify no active maintenance window on PE-CORE-03 or CORE-01\n"
    "3. Validate change authority CAB-2026-NET-007 is current and approved\n"
    "4. Confirm rollback path TUN-BACKBONE-07 original route is restorable\n\n"
    "### Execution Steps\n"
    "5. Push NETCONF edit-config to PE-CORE-03\n"
    "6. Re-signal TUN-BACKBONE-07 to explicit path: TenGigE0/0/1 \u2192 P-CORE-06 \u2192 CORE-01 via BACKBONE-TRK-11\n"
    "7. Execute make-before-break switchover (target: \u22647 seconds)\n"
    "8. Monitor traffic shift \u2014 confirm PE-CORE-03 TenGigE0/0/1 utilisation drops below 75%\n\n"
    "### Post-Change Validation\n"
    "9. Wait 120 seconds for traffic to stabilise\n"
    "10. Validate all 7 KPIs via gNMI streaming: Tx utilisation, EF/AF/BE drop rates, RSVP BW, BGP session state, OSPF adjacency\n"
    "11. Confirm EF Queue Drop Rate returns to 0 pps (Platinum SLA restored)\n"
    "12. Arm automated rollback \u2014 revert if any KPI breaches threshold within 30 minutes"
)


_WORKFLOW_STEPS: list[dict] = [
    {
        "id": "triaging",
        "name": "Network Triaging Agent",
        "role": "SUPERVISOR",
        "type": "agent",
        "status": "COMPLETE",
        "timeRange": "T+2m10s \u2192 T+4m30s",
        "subtitle": "Infosys \u00b7 Catalyst Agent Fabric \u00b7 orchestrator",
        "body": (
            "Receives live telemetry anomaly \u2014 PE-CORE-03 TenGigE0/0/1 degradation "
            "detected. Resolves service path: ACCESS-14 \u2192 PE-CORE-03 \u2192 BACKBONE-TRK-07 "
            "\u2192 CORE-01. Pulls gNMI streaming telemetry confirming sustained utilisation "
            "surge. Queries NMS \u2014 retrieves correlated alarms. Decides to invoke RCA "
            "Agent with full evidence package."
        ),
        "tools": [
            {"label": "resolveNetworkPath()"},
            {"label": "getInterfaceTelemetry() gNMI"},
            {"label": "getAlarms() NMS"},
        ],
        "invokes": "RCA Agent",
    },
    {
        "id": "rca",
        "name": "RCA Agent",
        "role": "",
        "type": "agent",
        "status": "COMPLETE",
        "timeRange": "T+4m30s \u2192 T+9m15s",
        "subtitle": "Infosys \u00b7 root cause analysis sub-agent",
        "body": (
            "Eliminates micro-burst hypothesis (linear 40-min ramp). Config-change ruled out "
            "(CMDB clean). Physical fault ruled out (no CRC/FCS errors). Confirms: sustained "
            "surge \u2192 RSVP exhausted \u2192 EF tail-drop \u2192 +62ms queuing. Confidence 0.94. "
            "TRK-11 has 4.5 Gbps headroom \u2014 viable reroute path confirmed via PCEP."
        ),
        "tools": [
            {"label": "queryHypothesis() CMDB"},
            {"label": "getSyslogEvents() NMS"},
            {"label": "getPCEPTopology() PCE-01"},
        ],
        "invokes": "MOP Agent",
    },
    {
        "id": "mop",
        "name": "MOP Agent",
        "role": "MOP",
        "type": "mop",
        "status": "COMPLETE",
        "timeRange": "T+9m15s \u2192 T+10m30s",
        "subtitle": "Infosys \u00b7 Method of Procedure generator \u00b7 requires supervisor approval",
        "body": (
            "Root cause confirmed as RSVP exhaustion on PE-CORE-03 TenGigE0/0/1 due to "
            "sustained traffic surge. Generating Method of Procedure for traffic reroute via "
            "TRK-11. Pre-flight validation complete. MOP generated \u2014 awaiting NOC Supervisor "
            "approval before executing NETCONF changes."
        ),
        "tools": [
            {"label": "generateMOP() v2.3"},
            {"label": "validatePreFlight()"},
            {"label": "checkChangeAuthority() CAB"},
        ],
        "mopPlan": _MOP_PLAN,
        "invokes": "Remediation Agent",
    },
    {
        "id": "remediation",
        "name": "Remediation Agent",
        "role": "",
        "type": "agent",
        "status": "COMPLETE",
        "timeRange": "T+10m30s \u2192 T+19m30s",
        "subtitle": "Infosys \u00b7 NETCONF execution \u00b7 playbook v2.3",
        "body": (
            "Pre-flight gate passed: TRK-11 headroom confirmed, no maintenance window, change "
            "authority valid, risk score 0.18 LOW, rollback path verified. Pushes NETCONF "
            "edit-config to PE-CORE-03: re-signals tunnel to explicit path via BACKBONE-TRK-11. "
            "Make-before-break switchover in 7 seconds. Validates all 7 KPIs via gNMI. Arms "
            "automated rollback throughout."
        ),
        "tools": [
            {"label": "NETCONF edit-config"},
            {"label": "RSVP explicit-path re-signal"},
            {"label": "make-before-break 7s"},
            {"label": "gNMI KPI validation"},
            {"label": "MPLS-TE-CONGEST-REROUTE v2.3"},
        ],
    },
]


async def _auto_turn_red(app: FastAPI, delay: float) -> None:
    """Background task: after `delay` seconds, set the site red (UNHEALTHY)
    so the UI sees a degraded state without manual intervention."""
    try:
        await asyncio.sleep(delay)
        if _MONITOR.status == "STARTED":
            await _set_site(app, "set")
            logger.info("shim: auto-transition site=red after %.1fs", delay)
    except asyncio.CancelledError:
        pass


def _cancel_pending_transition() -> None:
    if _MONITOR.transition_task and not _MONITOR.transition_task.done():
        _MONITOR.transition_task.cancel()
    _MONITOR.transition_task = None


@app.post("/backend/monitor")
async def backend_monitor(payload: dict, request: Request):
    action = (payload or {}).get("action")
    if action not in ("start", "stop"):
        raise HTTPException(400, "action must be 'start' or 'stop'")
    _cancel_pending_transition()
    if action == "start":
        _MONITOR.status = "STARTED"
        _MONITOR.transition_task = asyncio.create_task(
            _auto_turn_red(request.app, UI_SHIM_AUTO_RED_DELAY_SEC)
        )
        return {"ok": True, "status": "STARTED", "state": "HEALTHY"}
    _MONITOR.status = "STOPPED"
    await _set_site(request.app, "reset")
    return {"ok": True, "status": "STOPPED", "state": "HEALTHY"}


@app.get("/backend/stats")
async def backend_stats(request: Request):
    state = await _get_site_state(request.app)
    return {
        "status": _MONITOR.status,
        "state": state,
        "metrics": _kpi_metrics(state),
    }


@app.get("/backend/alerts")
async def backend_alerts(request: Request):
    state = await _get_site_state(request.app)
    return _live_alert_list(state)


@app.get("/backend/agent-workflow/{alert_id}")
async def backend_agent_workflow(alert_id: str):
    return {"alertId": alert_id, "steps": _WORKFLOW_STEPS}


@app.post("/backend/agent-action")
async def backend_agent_action(payload: dict, request: Request):
    alert_id = (payload or {}).get("alertId")
    if not alert_id:
        raise HTTPException(400, "alertId required")
    _cancel_pending_transition()
    await _set_site(request.app, "reset")
    return {"ok": True, "alertId": alert_id, "state": "HEALTHY"}


@app.put("/backend/network-status")
async def backend_network_status(payload: dict, request: Request):
    state = (payload or {}).get("state")
    if state not in ("HEALTHY", "UNHEALTHY"):
        raise HTTPException(400, "state must be 'HEALTHY' or 'UNHEALTHY'")
    _cancel_pending_transition()
    await _set_site(request.app, "set" if state == "UNHEALTHY" else "reset")
    return {"ok": True, "state": state}


# --------------------------------------------------------------------------- #
# Explainability (XAI) - dummy data matching tmf-ui/backend/execution_factory.py
# --------------------------------------------------------------------------- #

XAI_SCENARIO_NAME = "Link Congestion Auto-Remediation"

_XAI_PROFILES: list[dict] = [
    {
        "agent": "Network Triaging Agent",
        "agent_name": "core-ip-monitoring-agent",
        "tools_executed": ["fetch_site_alarms", "analyze_alarms"],
        "key_observations": [
            "Latency anomaly correlated on the affected backbone link",
            "Single proactive anomaly alarm raised - no alarm storm",
        ],
        "llm_iterations": 6,
        "total_latency_ms": 8174.384,
        "confidence": {
            "overall": 0.92,
            "components": {
                "tool_completion_rate": 1.0,
                "observation_quality": 0.95,
                "action_certainty": 0.88,
                "decision_confidence": 0.9,
                "anomaly_correlation": 0.94,
                "alarm_noise_suppression": 0.97,
            },
            "hypothesis_match": "link-congestion",
        },
        "justification": (
            "Pulled site alarms and ran anomaly analysis (2/2 tools, both returning data). "
            "The telemetry deviation on the backbone link was correlated to a single causal "
            "signal rather than a broad alarm storm, so triage escalated one proactive anomaly "
            "instead of many symptomatic alerts."
        ),
    },
    {
        "agent": "RCA Agent",
        "agent_name": "root-cause-analysis-agent",
        "tools_executed": ["query_hypothesis", "get_syslog_events", "get_pcep_topology"],
        "key_observations": [
            "RSVP bandwidth exhaustion under sustained traffic surge",
            "Micro-burst, config-change and physical-fault hypotheses eliminated",
        ],
        "llm_iterations": 9,
        "total_latency_ms": 14920.117,
        "confidence": {
            "overall": 0.94,
            "components": {
                "tool_completion_rate": 1.0,
                "observation_quality": 0.95,
                "action_certainty": 0.92,
                "decision_confidence": 0.93,
                "hypothesis_elimination": 0.96,
                "evidence_corroboration": 0.91,
            },
            "hypothesis_match": "rsvp-bandwidth-exhaustion",
        },
        "justification": (
            "Queried the hypothesis store, syslog history and PCEP topology (3/3 tools, all "
            "returning data) to test competing explanations. Micro-burst, config-change and "
            "physical-fault hypotheses were each ruled out by direct evidence, leaving RSVP "
            "bandwidth exhaustion under sustained traffic surge as the surviving root cause."
        ),
    },
    {
        "agent": "MOP Agent",
        "agent_name": "method-of-procedure-agent",
        "tools_executed": ["generate_mop", "validate_preflight", "check_change_authority"],
        "key_observations": [
            "Reroute via standby path viable (make-before-break, target <=7s)",
            "Risk score 0.18 (LOW); automated rollback armed",
        ],
        "llm_iterations": 5,
        "total_latency_ms": 6480.902,
        "confidence": {
            "overall": 0.9,
            "components": {
                "tool_completion_rate": 1.0,
                "observation_quality": 0.92,
                "action_certainty": 0.89,
                "decision_confidence": 0.88,
                "preflight_safety": 0.95,
                "change_compliance": 0.93,
            },
            "hypothesis_match": None,
        },
        "justification": (
            "Generated the method of procedure, ran pre-flight validation and verified change "
            "authority (3/3 tools). A make-before-break reroute over a standby path was selected "
            "because checks confirmed sufficient headroom and a clean rollback path."
        ),
    },
    {
        "agent": "Remediation Agent",
        "agent_name": "auto-remediation-agent",
        "tools_executed": ["netconf_edit_config", "rsvp_resignal", "gnmi_kpi_validation"],
        "key_observations": [
            "Make-before-break switchover completed (<7s)",
            "All 7 KPIs validated via gNMI - EF queue drop rate back to 0 pps",
        ],
        "llm_iterations": 7,
        "total_latency_ms": 10233.561,
        "confidence": {
            "overall": 0.93,
            "components": {
                "tool_completion_rate": 1.0,
                "observation_quality": 0.96,
                "action_certainty": 0.9,
                "decision_confidence": 0.9,
                "rollback_readiness": 0.97,
                "post_change_verification": 0.95,
            },
            "hypothesis_match": "rsvp-bandwidth-exhaustion",
        },
        "justification": (
            "Applied the reroute using escalated privileges: pushed NETCONF edit-config, "
            "re-signalled the RSVP tunnel and validated KPIs via gNMI (3/3 tools). Post-change "
            "verification confirmed all KPIs recovered, so the execution was closed as resolved."
        ),
    },
]


def _build_explainability(execution_id: str) -> list[dict]:
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    records: list[dict] = []
    for seq, profile in enumerate(_XAI_PROFILES):
        records.append({
            "result_id": str(uuid.uuid4()),
            "execution_id": execution_id,
            "execution_name": XAI_SCENARIO_NAME,
            "seq": seq,
            "agent": profile["agent"],
            "agent_name": profile["agent_name"],
            "scenario": XAI_SCENARIO_NAME,
            "timestamp": timestamp,
            "evidence": {
                "tools_executed": profile["tools_executed"],
                "key_observations": profile["key_observations"],
                "llm_iterations": profile["llm_iterations"],
                "total_latency_ms": profile["total_latency_ms"],
            },
            "confidence": profile["confidence"],
            "justification": profile["justification"],
        })
    return records


@app.get("/api/executions/{execution_id}/explainability")
async def execution_explainability(execution_id: str):
    return _build_explainability(execution_id)


# --------------------------------------------------------------------------- #
# SSE pass-through
# --------------------------------------------------------------------------- #

@app.get("/api/executions/{execution_id}/logs/stream")
async def execution_logs_stream(execution_id: str, request: Request):
    """SSE passthrough: stream per-agent execution log rows from agent_proxy.

    Proxies GET /executions/{execution_id}/logs/stream on the upstream.
    Individual row entries always arrive at the UI with state=COMPLETE so the
    UI never shows a spinning 'in progress' indicator on historical entries —
    only the top-level execution badge reflects the live IN_PROGRESS/COMPLETED
    status from /api/approvals/pending.
    """
    s: Settings = request.app.state.settings
    client: httpx.AsyncClient = request.app.state.http
    token = await _get_token(request.app)

    upstream_url = (
        s.ALB_BASE.rstrip("/") + f"/executions/{execution_id}/logs/stream"
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "text/event-stream",
        "Accept-Encoding": "identity",
    }

    async def gen() -> AsyncIterator[bytes]:
        try:
            async with client.stream(
                "GET", upstream_url, headers=headers,
                timeout=httpx.Timeout(None, connect=10.0),
            ) as r:
                if r.status_code != 200:
                    body = await r.aread()
                    err = {"error": "upstream", "status": r.status_code,
                           "body": body.decode("utf-8", errors="replace")}
                    yield f"event: error\ndata: {json.dumps(err)}\n\n".encode()
                    return
                current_event: str | None = None
                async for line in r.aiter_lines():
                    if line.startswith("event:"):
                        current_event = line[len("event:"):].strip()
                        yield (line + "\n").encode()
                    elif line.startswith("data:"):
                        if current_event == "row":
                            data_str = line[len("data:"):].strip()
                            try:
                                payload = json.loads(data_str)
                                payload["state"] = "COMPLETE"
                                yield f"data: {json.dumps(payload)}\n".encode()
                            except Exception:
                                yield (line + "\n").encode()
                        else:
                            yield (line + "\n").encode()
                    elif line == "":
                        current_event = None
                        yield b"\n"
                    else:
                        yield (line + "\n").encode()
        except httpx.HTTPError as exc:
            err = {"error": "transport", "detail": str(exc)}
            yield f"event: error\ndata: {json.dumps(err)}\n\n".encode()

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@app.get("/api/conversations/stream")
async def conversations_stream(
    request: Request,
    context_id: str | None = Query(default=None),
):
    """Stream historical_conversations frames for a context to the UI.

    Holds an upstream connection to ALB /conversations/stream and relays
    each SSE event byte-for-byte to the browser. Adds a 15 s keep-alive
    comment to defeat idle-timeouts on intermediate proxies.
    """
    s: Settings = request.app.state.settings
    client: httpx.AsyncClient = request.app.state.http
    token = await _get_token(request.app)

    upstream_url = s.ALB_BASE.rstrip("/") + "/conversations/stream"
    params = {"context_id": context_id} if context_id else None
    # Accept-Encoding: identity prevents the upstream (or any proxy in
    # between) from gzip-compressing the SSE body, which would otherwise
    # buffer until the gzip flush boundary.
    headers = {"Authorization": f"Bearer {token}",
               "Accept": "text/event-stream",
               "Accept-Encoding": "identity"}

    async def gen() -> AsyncIterator[bytes]:
        try:
            async with client.stream("GET", upstream_url,
                                     params=params, headers=headers,
                                     timeout=httpx.Timeout(None, connect=10.0)) as r:
                if r.status_code != 200:
                    body = await r.aread()
                    err = {"error": "upstream", "status": r.status_code,
                           "body": body.decode("utf-8", errors="replace")}
                    yield f"event: error\ndata: {json.dumps(err)}\n\n".encode()
                    return

                # Concurrent keep-alive ping so the connection stays warm
                # even when the upstream is quiet between DB polls.
                queue: asyncio.Queue[bytes | None] = asyncio.Queue()

                async def pump():
                    # aiter_bytes() decodes Content-Encoding (gzip etc.)
                    # automatically, whereas aiter_raw() would return the
                    # still-compressed bytes that curl can't render.
                    try:
                        async for chunk in r.aiter_bytes():
                            await queue.put(chunk)
                    finally:
                        await queue.put(None)

                async def ping():
                    while True:
                        await asyncio.sleep(15)
                        await queue.put(b": ping\n\n")

                pump_task = asyncio.create_task(pump())
                ping_task = asyncio.create_task(ping())
                try:
                    while True:
                        item = await queue.get()
                        if item is None:
                            break
                        yield item
                finally:
                    ping_task.cancel()
                    pump_task.cancel()
        except httpx.HTTPError as exc:
            err = {"error": "transport", "detail": str(exc)}
            yield f"event: error\ndata: {json.dumps(err)}\n\n".encode()

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache",
                 "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


def main() -> None:
    import uvicorn
    s = get_settings()
    uvicorn.run("main:app", host=s.HOST, port=s.PORT,
                log_level=s.LOG_LEVEL.lower())


if __name__ == "__main__":
    main()
