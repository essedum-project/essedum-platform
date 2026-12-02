"""agent_proxy — front-door HTTP service on :8082.

Responsibilities:
  1. Sit behind the AWS ALB default rule (ALB forwards /a2a*, /agent/*, /isna/*
     and anything else here).
  2. Validate the inbound `Authorization: Bearer <JWT>` against the auth_service
     JWKs (fetched once at startup, refreshed periodically).
  3. Dispatch to the correct downstream agent based on the `agent_key` (kid)
     in the URL path  /a2a/{agent_key}/message:send | message:stream.
  4. Stream SSE responses back to the caller (Pattern B compatible).

Today only one agent is registered. Multi-agent fan-out is a config change in
AGENT_REGISTRY -- map kid โ†’ local URL (e.g. http://localhost:8086/a2a).

NOT yet implemented (per user direction):
  * UI / DB / execution-history endpoints. Scaffold left as TODO.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from functools import lru_cache
import os
import httpx
from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from jose import jwt
from jose.exceptions import JWTError
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from db import (
    create_pool, init_schema, upsert_agent, get_agent_url as db_get_agent_url,
    list_agents as db_list_agents, deactivate_agent as db_deactivate_agent,
    insert_conversation as db_insert_conversation,
    get_agent_by_url as db_get_agent_by_url,
    list_conversations as db_list_conversations,
    upsert_execution_history as db_upsert_execution_history,
    get_active_context_id as db_get_active_context_id,
    list_conversations_since as db_list_conversations_since,
    get_latest_execution_status_by_kid as db_get_latest_execution_status_by_kid,
    list_all_execution_history as db_list_all_execution_history,
    get_recent_executions as db_get_recent_executions,
    get_pending_approvals as db_get_pending_approvals,
    get_context_id_for_execution as db_get_context_id_for_execution,
    upsert_execution_approval as db_upsert_execution_approval,
)

logger = logging.getLogger("agent_proxy")


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PROXY_", env_file=".env", extra="ignore")

    HOST: str = "0.0.0.0"
    PORT: int = 8082

    # Where to verify JWTs. Use http://localhost:8084 if auth_service runs on
    # the same host; otherwise the public issuer (matches token `iss` claim).
    AUTH_JWKS_URL: str = "http://localhost:8084/oauth2/jwks"
    AUTH_ISSUER: str = "http://100.88.40.47:8084"
    # Accept tokens with any of these audiences (comma-separated). The auth
    # service uses the client_id as `aud`, so set this to the expected client.
    AUTH_AUDIENCES: str = "isna-catalyst-client"

    # Comma-separated paths that DO NOT require a token (healthz, etc.)
    PUBLIC_PATHS: str = "/healthz,/.well-known/agent-card.json"

    # kid -> downstream URL map. JSON object via env var, or edit DEFAULT below.
    # Used as a FALLBACK when the kid is not found in the Postgres registry.
    # Example:
    #   PROXY_AGENT_REGISTRY='{"infosys--demo-agent-63cd08a3":"http://localhost:8086/a2a"}'
    AGENT_REGISTRY: str = '{"default": "http://100.88.40.49:8086/a2a"}'

    # Postgres connection string for the kid registry. Format:
    #   postgresql://USER:PASS@HOST:PORT/DBNAME
    # When set, /agents/register, /agents and DELETE /agents/{kid} are enabled
    # and incoming /a2a/{kid}/... calls look up the kid in this DB first.
    DB_DSN: str = "postgresql://agentproxy:agentproxy@100.88.40.49:5432/agentproxy"

    # Base URL of status_service (red/green site registry).
    # Used by:
    #   1. /api/site/* proxy routes below (UI -> ui_gateway -> ALB -> here -> status_service)
    #   2. REMEDIATION_CALLBACK_URL (auto-reset to green on remediation EXECUTED)
    STATUS_SERVICE_BASE: str = "http://100.88.40.49:8085"

    # Base URL of the agent-studio-gateway (execution invoke/resume API).
    # Used by POST /executions/{execution_id}/resume below to forward the
    # resume request to {AGENT_GATEWAY_BASE}/executions/{execution_id}/resume.
    AGENT_GATEWAY_BASE: str = "http://100.88.3.70:4000"

    # STUB: fire-and-forget callback invoked when the remediation sub-agent
    # finishes (SSE frame metadata subAgent=remediation, phaseStatus=EXECUTED).
    # Leave empty to disable. Set the real endpoint here or via
    #   PROXY_REMEDIATION_CALLBACK_URL=http://host:port/path
    DEFAULT_SITE: str = "SITE-101"
    SITE_ID: str = os.getenv("SITE_ID", DEFAULT_SITE)
    REMEDIATION_CALLBACK_URL: str = f"http://100.88.40.49:8085/api/site/{SITE_ID}/reset"

    LOG_LEVEL: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()


# --------------------------------------------------------------------------- #
# JWKs cache
# --------------------------------------------------------------------------- #

class _JwksCache:
    keys: list[dict] = []
    fetched_at: float = 0.0
    ttl: float = 300.0  # re-fetch every 5 minutes

    async def get(self, http: httpx.AsyncClient, url: str) -> list[dict]:
        now = time.time()
        if not self.keys or (now - self.fetched_at) > self.ttl:
            resp = await http.get(url, timeout=10.0)
            resp.raise_for_status()
            self.keys = resp.json().get("keys", [])
            self.fetched_at = now
            logger.info("Refreshed JWKs from %s (%d keys)", url, len(self.keys))
        return self.keys


_JWKS = _JwksCache()


async def _verify_token(token: str, s: Settings, http: httpx.AsyncClient) -> dict:
    """Verify the JWT against the auth_service JWKs. Returns the claims."""
    keys = await _JWKS.get(http, s.AUTH_JWKS_URL)
    if not keys:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "no signing keys available from auth service")

    audiences = [a.strip() for a in s.AUTH_AUDIENCES.split(",") if a.strip()]

    last_err: Exception | None = None
    for key in keys:
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=[key.get("alg", "RS256")],
                audience=audiences[0] if len(audiences) == 1 else audiences,
                issuer=s.AUTH_ISSUER,
                options={"verify_aud": True, "verify_iss": True},
            )
            return claims
        except JWTError as exc:
            last_err = exc
            continue

    raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                        f"token verification failed: {last_err}",
                        headers={"WWW-Authenticate": "Bearer"})


def _require_token(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "missing or malformed Authorization header",
                            headers={"WWW-Authenticate": "Bearer"})
    return authorization.split(" ", 1)[1].strip()


# --------------------------------------------------------------------------- #
# kid โ†’ URL routing (strict: Postgres only, no env-var fallback)
# --------------------------------------------------------------------------- #

async def _agent_url(app, kid: str) -> str:
    """Resolve kid -> internal URL from the Postgres `agents` registry.

    Errors:
      503 if the DB pool isn't available
      404 if no ACTIVE agent has this kid
    """
    pool = getattr(app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "agent registry DB not configured/reachable")
    try:
        url = await db_get_agent_url(pool, kid)
    except Exception as exc:
        logger.exception("DB lookup failed for kid=%s", kid)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            f"agent registry DB error: {exc}") from exc
    if not url:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"no agent registered with kid={kid}")
    return url


# --------------------------------------------------------------------------- #
# Lifespan + app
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
        # read=None: SSE streams (message:stream) can run for many minutes while
        # the agent polls internal services (e.g. Observability API audit-log).
        # A finite read timeout kills the stream mid-flight on quiet intervals.
        timeout=httpx.Timeout(None, connect=10.0),
    )

    # Pre-warm JWKs so first request is fast (best-effort).
    try:
        await _JWKS.get(app.state.http, s.AUTH_JWKS_URL)
    except Exception:
        logger.warning("Could not pre-fetch JWKs from %s; will retry on first request",
                       s.AUTH_JWKS_URL)

    # Postgres pool is MANDATORY โ€” the proxy will refuse to start without it.
    app.state.db_pool = await create_pool(s.DB_DSN)
    await init_schema(app.state.db_pool)
    logger.info("Postgres registry connected (%s)", s.DB_DSN.split("@")[-1])

    logger.info("agent_proxy ready on :%d (auth=%s, db=on)",
                s.PORT, s.AUTH_JWKS_URL)
    try:
        yield
    finally:
        await app.state.http.aclose()
        if app.state.db_pool is not None:
            await app.state.db_pool.close()


app = FastAPI(title="ISNA Agent Proxy", version="0.1.0", lifespan=lifespan)


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


# --------------------------------------------------------------------------- #
# Site status (red / green) proxy --> status_service
#
# Chain:  UI -> ui_gateway -> ALB (default rule) -> here -> status_service:8085
#
# Inbound requires a valid Bearer JWT (same auth_service used by /a2a/*).
# We forward verbatim to STATUS_SERVICE_BASE and return the response as-is.
# --------------------------------------------------------------------------- #

async def _proxy_to_status_service(
    request: Request,
    method: str,
    site_id: str,
    action: str,
    authorization: str | None,
) -> JSONResponse:
    s: Settings = request.app.state.settings
    http: httpx.AsyncClient = request.app.state.http

    token = _require_token(authorization)
    claims = await _verify_token(token, s, http)
    logger.info("auth OK sub=%s -> /api/site/%s/%s",
                claims.get("sub"), site_id, action)

    url = f"{s.STATUS_SERVICE_BASE.rstrip('/')}/api/site/{site_id}/{action}"
    try:
        r = await http.request(method, url, timeout=10.0)
    except httpx.HTTPError as exc:
        logger.exception("status_service call failed: %s", url)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                            f"status_service unreachable: {exc}") from exc

    try:
        body = r.json()
    except ValueError:
        body = {"raw": r.text}
    return JSONResponse(content=body, status_code=r.status_code)


@app.post("/api/site/{site_id}/set")
async def site_set(site_id: str, request: Request,
                   authorization: str | None = Header(default=None)):
    return await _proxy_to_status_service(request, "POST", site_id, "set",
                                          authorization)


@app.post("/api/site/{site_id}/reset")
async def site_reset(site_id: str, request: Request,
                     authorization: str | None = Header(default=None)):
    return await _proxy_to_status_service(request, "POST", site_id, "reset",
                                          authorization)


@app.get("/api/site/{site_id}/status")
async def site_status(site_id: str, request: Request,
                      authorization: str | None = Header(default=None)):
    return await _proxy_to_status_service(request, "GET", site_id, "status",
                                          authorization)


def _build_rpc(message_dict: dict, msg_id: str) -> bytes:
    """Wrap the spec body into the JSON-RPC envelope agent.py expects."""
    return json.dumps({
        "jsonrpc": "2.0",
        "method": "message/send",
        "id": msg_id,
        "params": {"message": message_dict},
    }).encode("utf-8")


def _extract_query_text(message: dict) -> str:
    """Concatenate all text parts of the inbound message for the `query` column."""
    parts = message.get("parts") or []
    texts = [p.get("text", "") for p in parts
             if isinstance(p, dict) and p.get("text")]
    return "\n".join(texts)


def _parse_sse_chunk(chunk: bytes) -> dict | None:
    """Pull the JSON payload out of a single SSE frame chunk.

    Frame shape: `event: status-update\\ndata: {...}\\n\\n`.
    Returns the parsed dict, or None if no valid `data:` line is found.
    """
    for line in chunk.decode("utf-8", errors="replace").split("\n"):
        if line.startswith("data:"):
            try:
                return json.loads(line[5:].strip())
            except json.JSONDecodeError:
                return None
    return None


async def _post_remediation_callback(http: httpx.AsyncClient, url: str,
                                     payload: dict) -> None:
    """Best-effort HTTP POST for the remediation completion callback.

    Never raises; failures are logged. Runs as a detached task so it does not
    delay the SSE pass-through.
    """
    try:
        resp = await http.post(url, json=payload, timeout=10.0)
        logger.info("remediation callback -> %s status=%s", url, resp.status_code)
    except Exception:
        logger.exception("remediation callback to %s failed", url)


def _maybe_fire_remediation_callback(app, frame: dict) -> None:
    """Fire-and-forget the site-reset callback when this SSE frame marks the
    incident as resolved.

    Two triggers (either fires the reset-to-green callback):
      1. Legacy remediation flow: metadata subAgent == 'remediation' and
         phaseStatus == 'EXECUTED' (the remediation phase_summary frame).
      2. New triaging flow: the terminal frame state == 'TASK_STATE_COMPLETED'
         AND metadata.status == 'completed' (the followed investigation actually
         finished). NOTE: a TASK_STATE_COMPLETED frame with status
         'awaiting_approval' (the follow-loop wait window elapsed) is NOT a
         resolution and must not reset the site.

    No-op when the callback URL is not configured. Best-effort; never blocks or
    raises into the stream.
    """
    s: Settings = app.state.settings
    url = (s.REMEDIATION_CALLBACK_URL or "").strip()
    if not url:
        return  # STUB not configured; nothing to do
    meta = frame.get("metadata") or {}
    state = (frame.get("status") or {}).get("state")

    remediation_executed = (
        meta.get("subAgent") == "remediation"
        and meta.get("phaseStatus") == "EXECUTED"
    )
    task_completed = (
        state == "TASK_STATE_COMPLETED"
        and meta.get("status") == "completed"
    )
    if not (remediation_executed or task_completed):
        return

    payload = {
        "task_id": frame.get("task_id"),
        "context_id": frame.get("context_id"),
        "state": state,
        "phase": meta.get("phase"),
        "phaseStatus": meta.get("phaseStatus"),
        "status": meta.get("status"),
        "remediationResult": meta.get("remediationResult"),
    }
    trigger = "remediation_executed" if remediation_executed else "task_completed"
    logger.info("incident resolved (%s, context_id=%s); firing reset callback to %s",
                trigger, frame.get("context_id"), url)
    task = asyncio.create_task(
        _post_remediation_callback(app.state.http, url, payload))
    # Keep a reference so the detached task isn't garbage-collected mid-flight.
    tasks = getattr(app.state, "_bg_tasks", None)
    if tasks is None:
        tasks = set()
        app.state._bg_tasks = tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)


# Map agent task states to the simpler execution_status values the user wants
# in execution_history. Unknown states pass through lowercased.
_EXEC_STATUS_MAP = {
    "TASK_STATE_SUBMITTED": "submitted",
    "TASK_STATE_WORKING":   "running",
    "TASK_STATE_COMPLETED": "completed",
}


async def _persist_execution_history(
    app,
    *,
    context_id: str | None,
    task_id: str | None,
    kid: str | None,
    state: str | None,
) -> None:
    """Best-effort upsert into execution_history. Never raises.

    One row per context_id. Each stream frame updates the row's
    execution_status (submitted -> running -> completed).
    """
    if not context_id:
        return  # context_id is the PK; can't upsert without it
    pool = getattr(app.state, "db_pool", None)
    if pool is None:
        logger.warning("DB pool unavailable; skipping execution_history upsert")
        return
    execution_status = _EXEC_STATUS_MAP.get(
        state or "", (state or "").lower() or None
    )
    agent_id: str | None = None
    if kid:
        try:
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT agent_id FROM agents WHERE kid = $1", kid,
                )
            if row:
                agent_id = row["agent_id"]
        except Exception:
            logger.exception("Failed to snapshot agent_id for kid=%s", kid)
    try:
        await db_upsert_execution_history(
            pool,
            context_id=context_id,
            task_id=task_id,
            kid=kid,
            agent_id=agent_id,
            execution_status=execution_status,
        )
    except Exception:
        logger.exception("Failed to upsert execution_history for context_id=%s",
                         context_id)


async def _persist_conversation(
    app,
    *,
    task_id: str | None,
    context_id: str | None,
    message_id: str | None,
    state: str | None,
    query: str | None,
    response: dict | list | None,
    req_type: str,
    kid: str | None = None,
) -> None:
    """Best-effort insert into historical_conversations. Never raises.

    Looks up the current agent row by `kid` so the historical row captures
    a snapshot of `agent_id` and `agent_status` at the time of the request.
    These snapshots survive even after the agent is deregistered (deleted).
    """
    pool = getattr(app.state, "db_pool", None)
    if pool is None:
        logger.warning("DB pool unavailable; skipping conversation persist")
        return
    agent_id: str | None = None
    agent_status: str | None = None
    if kid:
        try:
            from db import get_agent_by_url  # noqa: F401  (ensure module loaded)
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT agent_id, status FROM agents WHERE kid = $1", kid,
                )
            if row:
                agent_id = row["agent_id"]
                agent_status = row["status"]
        except Exception:
            logger.exception("Failed to snapshot agent_id/status for kid=%s", kid)
    try:
        await db_insert_conversation(
            pool,
            task_id=task_id,
            context_id=context_id,
            message_id=message_id,
            state=state,
            query=query,
            response=response,
            req_type=req_type,
            kid=kid,
            agent_id=agent_id,
            agent_status=agent_status,
        )
    except Exception:
        logger.exception("Failed to persist historical_conversation row")


@app.post("/a2a/{agent_key}/message:send")
async def message_send(agent_key: str, request: Request,
                       authorization: str | None = Header(default=None)):
    """Pattern A โ€” aggregate the agent's SSE stream into a single Task."""
    s: Settings = request.app.state.settings
    http: httpx.AsyncClient = request.app.state.http

    token = _require_token(authorization)
    claims = await _verify_token(token, s, http)
    logger.info("auth OK sub=%s โ†’ /a2a/%s/message:send", claims.get("sub"), agent_key)

    raw = await request.body()
    spec = json.loads(raw or b"{}")
    message = spec.get("message")
    if not isinstance(message, dict):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "SendMessageRequest.message is required")

    target_url = await _agent_url(request.app, agent_key)
    rpc = _build_rpc(message, message.get("messageId", "msg-unknown"))

    # Aggregate SSE -> single Task envelope.
    task_id = None
    context_id = None
    last_status = None
    history: list[dict] = []
    current_event = "message"

    async with http.stream("POST", target_url, content=rpc,
                           headers={"Content-Type": "application/json",
                                    "Accept": "text/event-stream"}) as resp:
        if resp.status_code >= 400:
            body = (await resp.aread()).decode("utf-8", errors="replace")
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                f"agent {resp.status_code}: {body[:200]}")
        async for raw_line in resp.aiter_lines():
            line = raw_line.rstrip("\r")
            if not line:
                current_event = "message"
                continue
            if line.startswith("event:"):
                current_event = line[6:].strip()
                continue
            if not line.startswith("data:"):
                continue
            try:
                payload = json.loads(line[5:].strip())
            except json.JSONDecodeError:
                continue
            if current_event in ("status-update", "message"):
                task_id = payload.get("task_id", task_id)
                context_id = payload.get("context_id", context_id)
                if isinstance(payload.get("status"), dict):
                    last_status = payload["status"]
                    msg = last_status.get("message")
                    if isinstance(msg, dict):
                        history.append(msg)

    response_body = {
        "task": {
            "id": task_id or "task-unknown",
            "contextId": context_id or "ctx-unknown",
            "status": last_status or {"state": "TASK_STATE_FAILED"},
            "history": history,
            "metadata": {"agentKey": agent_key, "authSub": claims.get("sub")},
        }
    }

    # Mirror the per-frame shape that /message:stream persists: top-level
    # task_id / context_id / status with the COMPLETED frame's message inside.
    saved_response = {
        "task_id": task_id,
        "context_id": context_id,
        "status": last_status or {"state": "TASK_STATE_FAILED"},
    }

    await _persist_conversation(
        request.app,
        task_id=task_id,
        context_id=context_id,
        message_id=((last_status or {}).get("message") or {}).get("message_id"),
        state=(last_status or {}).get("state"),
        query=_extract_query_text(message),
        response=saved_response,
        req_type="message:send",
        kid=agent_key,
    )

    return JSONResponse(response_body)


@app.post("/a2a/{agent_key}/message:stream")
async def message_stream(agent_key: str, request: Request,
                         authorization: str | None = Header(default=None)):
    """Pattern B โ€” pass-through SSE from the downstream agent."""
    s: Settings = request.app.state.settings
    http: httpx.AsyncClient = request.app.state.http

    token = _require_token(authorization)
    claims = await _verify_token(token, s, http)
    logger.info("auth OK sub=%s โ†’ /a2a/%s/message:stream", claims.get("sub"), agent_key)

    raw = await request.body()
    spec = json.loads(raw or b"{}")
    message = spec.get("message")
    if not isinstance(message, dict):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "SendMessageRequest.message is required")

    # Fabric's original verb is declared by the GCP adapter via this header.
    # 'stream' (default) -> persist one historical_conversations row per SSE frame.
    # 'send'             -> persist exactly ONE row at end (req_type='message:send'),
    #                       because adapter Pattern A aggregates the SSE into a single Task.
    source_pattern = (request.headers.get("X-A2A-Source-Pattern") or "stream").lower()
    if source_pattern not in ("send", "stream"):
        source_pattern = "stream"
    logger.info("X-A2A-Source-Pattern=%s for /a2a/%s/message:stream",
                source_pattern, agent_key)

    skip_persist = request.headers.get("X-Skip-Persist", "").lower() == "true"
    if skip_persist:
        logger.info("X-Skip-Persist=true for /a2a/%s/message:stream — DB writes suppressed", agent_key)

    target_url = await _agent_url(request.app, agent_key)
    rpc = _build_rpc(message, message.get("messageId", "msg-unknown"))
    query_text = _extract_query_text(message)

    async def gen():
        collected_frames: list[dict] = []
        last_frame: dict | None = None
        async with http.stream("POST", target_url, content=rpc,
                               headers={"Content-Type": "application/json",
                                        "Accept": "text/event-stream"}) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                yield f"event: error\ndata: {json.dumps({'status': resp.status_code, 'body': body[:200]})}\n\n".encode()
                return
            async for chunk in resp.aiter_raw():
                if chunk:
                    yield chunk
                    # Persist the chunk. Each chunk is one SSE frame:
                    #   event: status-update\ndata: {...}\n\n
                    # Pull task_id / state / message_id out of the data line.
                    frame = _parse_sse_chunk(chunk)
                    if frame is None:
                        continue
                    status_obj = frame.get("status") or {}
                    # One row per context_id, updated as state progresses
                    # (submitted -> running -> completed). Runs for both A and B.
                    if not skip_persist:
                        await _persist_execution_history(
                            request.app,
                            context_id=frame.get("context_id"),
                            task_id=frame.get("task_id"),
                            kid=agent_key,
                            state=status_obj.get("state"),
                        )
                    if source_pattern == "stream" and not skip_persist:
                        # Pattern B -- persist per-frame (existing behaviour).
                        frame_msg = status_obj.get("message") or {}
                        await _persist_conversation(
                            request.app,
                            task_id=frame.get("task_id"),
                            context_id=frame.get("context_id"),
                            message_id=frame_msg.get("message_id"),
                            state=status_obj.get("state"),
                            query=query_text,
                            response=frame,
                            req_type="message:stream",
                            kid=agent_key,
                        )
                    else:
                        # Pattern A -- collect; persist once after stream ends.
                        collected_frames.append(frame)
                        last_frame = frame
                    # Fire-and-forget callback once this frame has been
                    # persisted, when it marks the remediation sub-agent as
                    # EXECUTED (mid-stream, before closure).
                    _maybe_fire_remediation_callback(request.app, frame)
                    # Track HITL approval requests in execution_approvals table.
                    # This gives us reliable pending-approval state even when
                    # the SSE stream is disconnected/timed-out before approval.
                    meta = frame.get("metadata") or {}
                    if meta.get("status") == "awaiting_approval" and not skip_persist:
                        exec_id = meta.get("executionId")
                        if exec_id:
                            _pool = getattr(request.app.state, "db_pool", None)
                            if _pool:
                                try:
                                    await db_upsert_execution_approval(
                                        _pool,
                                        execution_id=exec_id,
                                        context_id=frame.get("context_id"),
                                        kid=agent_key,
                                        task_id=frame.get("task_id"),
                                        interrupt_reason=meta.get("interruptReason"),
                                        approval_status="pending",
                                    )
                                except Exception:
                                    logger.exception(
                                        "Failed to upsert execution_approval pending "
                                        "for exec_id=%s", exec_id
                                    )

        # Pattern A: write a single row summarising the whole task.
        if source_pattern == "send" and last_frame is not None and not skip_persist:
            status_obj = last_frame.get("status") or {}
            frame_msg = status_obj.get("message") or {}
            await _persist_conversation(
                request.app,
                task_id=last_frame.get("task_id"),
                context_id=last_frame.get("context_id"),
                message_id=frame_msg.get("message_id"),
                state=status_obj.get("state"),
                query=query_text,
                response={"frames": collected_frames,
                          "frame_count": len(collected_frames),
                          "final": last_frame},
                req_type="message:send",
                kid=agent_key,
            )

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


# --------------------------------------------------------------------------- #
# Registration passthrough (agent.py โ†’ this proxy โ†’ GCP adapter โ†’ Fabric)
# Registration does NOT require auth (the cert/JWS chain handles trust).
# --------------------------------------------------------------------------- #

@app.post("/register")
async def register(request: Request):
    """Forward agent registration to the GCP adapter. Currently a stub โ€”
    today agent.py calls the GCP adapter directly. Kept here so that future
    routing can pass through the proxy."""
    raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED,
                        "register passthrough not wired; agent.py calls GCP adapter directly")


# --------------------------------------------------------------------------- #
# Agent registry endpoints (kid โ†’ internal URL mapping in Postgres)
# --------------------------------------------------------------------------- #

class AgentRegistration(BaseModel):
    kid: str = Field(..., description="Boyle-Fabric-assigned key id")
    name: str
    internal_url: str = Field(..., description="Where agent_proxy should forward calls, e.g. http://100.88.40.49:8086/a2a")
    agent_id: str | None = None
    metadata: dict | None = None


def _require_db(app):
    pool = getattr(app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "agent registry DB not configured/reachable")
    return pool


@app.post("/agents/register", status_code=status.HTTP_201_CREATED)
async def register_agent(reg: AgentRegistration, request: Request):
    """Upsert an agent's kid -> internal URL mapping.

    Called by agent.py right after it gets its kid from boyle Fabric (via
    the GCP adapter). After this returns 201, inbound /a2a/{kid}/... calls
    will route to `internal_url`.
    """
    pool = _require_db(request.app)
    await upsert_agent(
        pool,
        kid=reg.kid,
        name=reg.name,
        internal_url=reg.internal_url,
        agent_id=reg.agent_id,
        metadata=reg.metadata,
    )
    logger.info("Registered agent kid=%s name=%s -> %s",
                reg.kid, reg.name, reg.internal_url)
    return {"status": "registered", "kid": reg.kid, "internal_url": reg.internal_url}


@app.get("/agents")
async def list_registered_agents(request: Request):
    pool = _require_db(request.app)
    agents = await db_list_agents(pool)
    # asyncpg gives datetime objects; jsonify them as ISO strings.
    for a in agents:
        for k in ("registered_at", "updated_at"):
            if a.get(k) is not None:
                a[k] = a[k].isoformat()
    return {"agents": agents, "count": len(agents)}


@app.get("/agents/by-url")
async def get_agent_by_url(url: str, request: Request):
    """Look up an agent registration by its internal_url.

    Used by agent.py at startup so it can decide whether to skip Fabric
    registration. Returns 404 if no row exists for this URL.
    """
    pool = _require_db(request.app)
    row = await db_get_agent_by_url(pool, url)
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"no agent with internal_url={url}")
    for k in ("registered_at", "updated_at"):
        if row.get(k) is not None:
            row[k] = row[k].isoformat()
    return row


@app.delete("/agents/{kid}")
async def deregister_agent(kid: str, request: Request):
    """Hard-delete the agent row. Use ?soft=true to mark INACTIVE instead.

    Default is hard delete so the (kid, internal_url) pair is fully removed,
    avoiding duplicate ACTIVE/INACTIVE rows for the same URL when an agent
    re-registers after deregistration (each re-registration gets a fresh kid).
    Historical traceability is preserved on `historical_conversations` which
    snapshots kid / agent_id / agent_status per row.

    Also bulk-updates `historical_conversations.agent_status` for all rows
    matching this kid so the audit trail reflects the agent's lifecycle end
    state ('DEREGISTERED' for hard delete, 'INACTIVE' for soft).
    """
    pool = _require_db(request.app)
    soft = request.query_params.get("soft", "").lower() in {"1", "true", "yes"}
    from db import mark_history_agent_status as db_mark_history_agent_status
    if soft:
        deactivated = await db_deactivate_agent(pool, kid)
        if not deactivated:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no agent with kid={kid}")
        history_updated = await db_mark_history_agent_status(pool, kid, "INACTIVE")
        return {"status": "deactivated", "kid": kid,
                "history_rows_updated": history_updated}
    from db import delete_agent as db_delete_agent
    removed = await db_delete_agent(pool, kid)
    if not removed:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no agent with kid={kid}")
    history_updated = await db_mark_history_agent_status(pool, kid, "DEREGISTERED")
    return {"status": "deleted", "kid": kid,
            "history_rows_updated": history_updated}


# --------------------------------------------------------------------------- #
# Conversation history (read-only). No auth required (matches /agents).
# --------------------------------------------------------------------------- #

@app.get("/conversations")
async def list_conversations_endpoint(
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
    """Fetch rows from historical_conversations, newest first.

    Optional filters (all combinable):
      task_id        exact match on a single task
      req_type       message:send  or  message:stream
      state          e.g. TASK_STATE_COMPLETED / TASK_STATE_WORKING / ...
      kid            agent kid snapshotted on the row
      agent_id       agent_id snapshotted on the row
      agent_status   e.g. ACTIVE / INACTIVE / DEREGISTERED
      limit          default 100, max 1000
      offset         default 0
    """
    pool = _require_db(request.app)
    limit = max(1, min(limit, 1000))
    offset = max(0, offset)
    rows = await db_list_conversations(
        pool,
        task_id=task_id,
        req_type=req_type,
        state=state,
        kid=kid,
        agent_id=agent_id,
        agent_status=agent_status,
        limit=limit,
        offset=offset,
    )
    return {"conversations": rows, "count": len(rows),
            "limit": limit, "offset": offset}


@app.get("/get-execution-status")
async def get_execution_status(request: Request, kid: str):
    """Fetch the latest context_id + execution_status for the given `kid`.

    Returns the most recently updated execution_history row for this kid.
    404 if no row exists.

    Query params:
      kid   (required) agent kid to look up
    """
    pool = _require_db(request.app)
    row = await db_get_latest_execution_status_by_kid(pool, kid=kid)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"no execution_history row for kid={kid}")
    return {"kid": kid, **row}


@app.get("/execution-history")
async def list_execution_history_endpoint(
    request: Request,
    context_id: str | None = None,
    task_id: str | None = None,
    kid: str | None = None,
    agent_id: str | None = None,
    execution_status: str | None = None,
    limit: int = 100,
    offset: int = 0,
):
    """Fetch rows from execution_history, newest first.

    Optional filters (all combinable):
      context_id        single context
      task_id           single task
      kid               agent kid
      agent_id          agent_id snapshotted on the row
      execution_status  submitted / running / completed / ...
      limit             default 100, max 1000
      offset            default 0
    """
    pool = _require_db(request.app)
    limit = max(1, min(limit, 1000))
    offset = max(0, offset)
    rows = await db_list_all_execution_history(
        pool,
        context_id=context_id,
        task_id=task_id,
        kid=kid,
        agent_id=agent_id,
        execution_status=execution_status,
        limit=limit,
        offset=offset,
    )
    return {"executions": rows, "count": len(rows),
            "limit": limit, "offset": offset}


def _row_to_sse(row: dict, event: str = "row") -> bytes:
    """Format one historical_conversations row as an SSE event."""
    payload = dict(row)
    ts = payload.get("timestamp")
    if ts is not None and hasattr(ts, "isoformat"):
        payload["timestamp"] = ts.isoformat()
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n".encode("utf-8")


@app.get("/conversations/stream")
async def stream_active_conversation(
    request: Request,
    context_id: str | None = None,
):
    """Streaming endpoint that tails a conversation.

      1. If `context_id` query param is provided, tail that specific context.
         Otherwise pick the most recently updated context_id from
         execution_history where execution_status is 'submitted' / 'running'.
      2. Yields every historical_conversations row already present for that
         context_id in chronological order.
      3. Polls every 500 ms for new rows and yields them as they appear.
      4. Closes the stream once a row with state TASK_STATE_COMPLETED or
         TASK_STATE_FAILED arrives.

    Returns a `no active conversation` info event if nothing is in-flight
    (auto-pick mode only).
    """
    pool = _require_db(request.app)
    if not context_id:
        context_id = await db_get_active_context_id(pool)

    async def gen():
        if not context_id:
            yield (
                "event: info\n"
                f"data: {json.dumps({'message': 'no active conversation'})}\n\n"
            ).encode("utf-8")
            return

        yield (
            "event: meta\n"
            f"data: {json.dumps({'context_id': context_id})}\n\n"
        ).encode("utf-8")

        terminal_states = {"TASK_STATE_COMPLETED", "TASK_STATE_FAILED"}

        # 2) Backfill any rows already in the table for this context.
        last_ts = None
        rows = await db_list_conversations_since(
            pool, context_id=context_id, since_ts=None,
        )
        for r in rows:
            last_ts = r["timestamp"]
            yield _row_to_sse(r)
            if r.get("state") in terminal_states:
                return  # already finished; nothing to tail

        # 3) Live tail: poll until a terminal state arrives.
        while True:
            await asyncio.sleep(0.5)
            new_rows = await db_list_conversations_since(
                pool, context_id=context_id, since_ts=last_ts,
            )
            for r in new_rows:
                last_ts = r["timestamp"]
                yield _row_to_sse(r)
                if r.get("state") in terminal_states:
                    return

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


# --------------------------------------------------------------------------- #
# Recent executions — notification bell
# --------------------------------------------------------------------------- #

def _derive_execution_status(execution_status: str | None) -> str:
    """Map DB execution_status to the UI ExecutionStatus enum.

    UI expects: 'IN_PROGRESS' | 'COMPLETED' | 'PENDING_APPROVAL'
    """
    if execution_status == "completed":
        return "COMPLETED"
    return "IN_PROGRESS"


@app.get("/api/approvals/pending")
async def list_pending_approvals(request: Request):
    """Return recent executions for the notification bell panel.

    This endpoint name is retained for tmf-ui compatibility, but it now returns
    all user-facing executions from the last 30 minutes rather than only HITL
    approval records.

    Response shape matches the PendingApproval interface in the UI:
      execution_id, kid, context_id, timestamp, summary, status, trigger
    """
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        return JSONResponse(status_code=503, content={"error": "DB unavailable"})
    rows = await db_get_recent_executions(pool, minutes=30, limit=100)
    return [
        {
            "execution_id": r.get("execution_id"),
            "kid":          r.get("kid"),
            "context_id":   r.get("context_id"),
            "timestamp":    r.get("timestamp"),
            "summary":      None,
            "status":       _derive_execution_status(r.get("execution_status")),
            "trigger":      "EXECUTION",
        }
        for r in rows
        if r.get("execution_id")
    ]


async def _required_approvals_response(request: Request):
    """Return only true pending HITL approvals for automation.

    This is intentionally separate from /api/approvals/pending, which is kept as
    the tmf-ui recent-executions compatibility endpoint.
    """
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        return JSONResponse(status_code=503, content={"error": "DB unavailable"})
    rows = await db_get_pending_approvals(pool)
    return [
        {
            "execution_id":    r.get("execution_id"),
            "kid":             r.get("kid"),
            "task_id":         r.get("task_id"),
            "context_id":      r.get("context_id"),
            "timestamp":       r.get("timestamp"),
            "summary":         r.get("interrupt_reason"),
            "approval_status": r.get("approval_status"),
            "status":          "PENDING_APPROVAL",
            "trigger":         "HITL",
            "plan":            None,
        }
        for r in rows
        if r.get("execution_id") and r.get("approval_status") == "pending"
    ]


@app.get("/approvals/required")
async def approvals_required(request: Request):
    return await _required_approvals_response(request)


@app.get("/api/approvals/required")
async def api_approvals_required(request: Request):
    return await _required_approvals_response(request)


# --------------------------------------------------------------------------- #
# Execution log stream — per-execution agent log entries for the UI panel
#
#   GET /executions/{execution_id}/logs/stream
#
# Streams historical_conversations rows (keyed by original A2A context_id, with
# resume rows keyed by execution_id appended when present)
# as SSE 'row' events in ExecutionLogRow shape:
#   { agent, text, state, timestamp }
# Followed by a single 'done' event when all rows are sent.
# No auth required (read-only, behind ALB).
# --------------------------------------------------------------------------- #

_LOG_STATE_MAP = {
    "TASK_STATE_SUBMITTED": "IN_PROGRESS",
    "TASK_STATE_WORKING":   "IN_PROGRESS",
    "TASK_STATE_COMPLETED": "COMPLETED",
    "TASK_STATE_FAILED":    "FAILED",
}


@app.get("/executions/{execution_id}/logs/stream")
async def stream_execution_logs(execution_id: str, request: Request):
    """Stream per-agent log entries for an execution as SSE 'row' events.

    Resolves execution_id -> original A2A context_id when possible, extracts the
    narration text from each persisted frame, and emits one SSE 'row' event per
    displayable entry. Ends with a 'done' event.
    """
    pool = _require_db(request.app)

    async def gen():
        try:
            context_id = await db_get_context_id_for_execution(
                pool, execution_id=execution_id,
            )
            context_ids = [context_id or execution_id]
            if context_id and context_id != execution_id:
                context_ids.append(execution_id)

            rows: list[dict] = []
            for cid in context_ids:
                rows.extend(await db_list_conversations_since(
                    pool, context_id=cid, since_ts=None,
                ))
            rows.sort(key=lambda row: row.get("timestamp"))

            for r in rows:
                response = r.get("response") or {}
                if not isinstance(response, dict):
                    response = {}

                status_obj = response.get("status") or {}
                if not isinstance(status_obj, dict):
                    status_obj = {}
                msg = status_obj.get("message") or {}
                if not isinstance(msg, dict):
                    msg = {}
                parts = msg.get("parts") or []
                if not isinstance(parts, list):
                    parts = []
                text = " ".join(
                    p.get("text", "") for p in parts
                    if isinstance(p, dict) and p.get("text")
                ).strip()
                if not text:
                    meta = response.get("metadata") or {}
                    if not isinstance(meta, dict):
                        meta = {}
                    text = (
                        meta.get("narration") or meta.get("description") or ""
                    ).strip()
                if not text:
                    event_name = response.get("event")
                    if event_name == "resume_complete":
                        text = "Resume complete"
                if not text:
                    continue

                raw_state = r.get("state") or ""
                ui_state = _LOG_STATE_MAP.get(raw_state, "IN_PROGRESS")

                ts = r.get("timestamp")
                ts_str = ts.isoformat() if hasattr(ts, "isoformat") else str(ts or "")

                meta = response.get("metadata") or {}
                if not isinstance(meta, dict):
                    meta = {}
                sub_agent = meta.get("subAgent")
                if not sub_agent and meta.get("status") == "awaiting_approval":
                    sub_agent = "tmf_planning_agent"

                row_data = {
                    "agent":     sub_agent or r.get("kid") or r.get("agent_id") or "agent",
                    "text":      text,
                    "state":     ui_state,
                    "timestamp": ts_str,
                }
                yield f"event: row\ndata: {json.dumps(row_data)}\n\n".encode()
        except Exception as exc:
            logger.exception("Failed to stream execution logs for %s", execution_id)
            err = {"error": "stream", "detail": str(exc)}
            yield f"event: error\ndata: {json.dumps(err)}\n\n".encode()
        finally:
            yield b"event: done\ndata: {}\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------- #
# Resume agent invocation (HITL approval) -> agent-studio-gateway
#
# Chain:  UI -> ui_gateway -> ALB -> here -> {AGENT_GATEWAY_BASE}/executions/{id}/resume
#
# Forwards the inbound payload verbatim, streams the SSE response back to the
# caller, and persists each streamed frame to Postgres (keyed by execution_id).
# --------------------------------------------------------------------------- #

async def _persist_resume_frame(
    app,
    *,
    execution_id: str,
    frame: dict | None,
    query: str | None,
    execution_status: str | None,
) -> None:
    """Best-effort persistence of one resume SSE frame. Never raises.

    Writes one row to historical_conversations (req_type='resume') and upserts
    the execution_history row for this execution_id. `execution_id` is used as
    the context_id key (the gateway's execution id is the natural correlation id
    on the resume path; kid/agent_id are unknown here).
    """
    pool = getattr(app.state, "db_pool", None)
    if pool is None:
        logger.warning("DB pool unavailable; skipping resume persist for %s", execution_id)
        return
    frame = frame or {}
    try:
        await db_insert_conversation(
            pool,
            task_id=frame.get("task_id"),
            context_id=execution_id,
            message_id=frame.get("message_id"),
            state=frame.get("event"),
            query=query,
            response=frame,
            req_type="resume",
            kid=None,
            agent_id=None,
            agent_status=None,
        )
    except Exception:
        logger.exception("Failed to persist resume frame for execution_id=%s", execution_id)
    try:
        await db_upsert_execution_history(
            pool,
            context_id=execution_id,
            task_id=frame.get("task_id"),
            kid=None,
            agent_id=None,
            execution_status=execution_status,
        )
    except Exception:
        logger.exception("Failed to upsert execution_history for execution_id=%s", execution_id)


@app.post("/executions/{execution_id}/resume")
async def resume_execution(execution_id: str, request: Request,
                           authorization: str | None = Header(default=None)):
    """Resume a paused (HITL) agent execution via the agent-studio-gateway.

    Forwards the request body verbatim to
    ``{AGENT_GATEWAY_BASE}/executions/{execution_id}/resume``, streams the SSE
    response back to the caller (pass-through), and persists each frame to
    Postgres keyed by ``execution_id``.
    """
    s: Settings = request.app.state.settings
    http: httpx.AsyncClient = request.app.state.http

    raw = await request.body()
    # Keep the payload for the audit `query` column; forward the raw bytes as-is.
    try:
        query_text = raw.decode("utf-8") if raw else ""
    except Exception:
        query_text = ""

    url = f"{s.AGENT_GATEWAY_BASE.rstrip('/')}/executions/{execution_id}/resume"
    fwd_headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if authorization:
        fwd_headers["Authorization"] = authorization

    logger.info("Resume -> %s (payload %d bytes)", url, len(raw or b""))

    async def gen():
        # No read timeout: the resume stream stays open while the agent runs
        # (it can be long-lived); connect/write/pool still bounded at 10s.
        stream_timeout = httpx.Timeout(None, connect=10.0, write=10.0, pool=10.0)
        produced_frame = False
        try:
            async with http.stream("POST", url, content=raw, headers=fwd_headers,
                                   timeout=stream_timeout) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="replace")
                    logger.warning("Resume gateway error %s for %s: %s",
                                   resp.status_code, execution_id, body[:200])
                    err = {"event": "error", "execution_id": execution_id,
                           "status": resp.status_code, "body": body[:500]}
                    yield f"event: error\ndata: {json.dumps(err)}\n\n".encode()
                    await _persist_resume_frame(request.app, execution_id=execution_id,
                                                frame=err, query=query_text,
                                                execution_status="failed")
                    return
                # 2xx — approval accepted by the agent gateway. Update the
                # execution_approvals table immediately so the notification bell
                # clears even if the downstream SSE stream is never fully read.
                _pool = getattr(request.app.state, "db_pool", None)
                if _pool:
                    try:
                        await db_upsert_execution_approval(
                            _pool,
                            execution_id=execution_id,
                            approval_status="approved",
                        )
                        logger.info("Marked execution_approval approved for exec_id=%s",
                                    execution_id)
                    except Exception:
                        logger.exception(
                            "Failed to mark execution_approval approved for exec_id=%s",
                            execution_id,
                        )
                async for chunk in resp.aiter_raw():
                    if not chunk:
                        continue
                    yield chunk
                    frame = _parse_sse_chunk(chunk)
                    if frame is not None:
                        produced_frame = True
                        await _persist_resume_frame(
                            request.app, execution_id=execution_id, frame=frame,
                            query=query_text, execution_status="running",
                        )
        except httpx.HTTPError as exc:
            logger.exception("Resume stream to %s failed", url)
            err = {"event": "error", "execution_id": execution_id, "error": str(exc)}
            yield f"event: error\ndata: {json.dumps(err)}\n\n".encode()
            await _persist_resume_frame(request.app, execution_id=execution_id,
                                        frame=err, query=query_text,
                                        execution_status="failed")
            return
        # Mark the execution row complete once the stream ends cleanly.
        if produced_frame:
            await _persist_resume_frame(
                request.app, execution_id=execution_id,
                frame={"event": "resume_complete"}, query=query_text,
                execution_status="completed",
            )

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


# --------------------------------------------------------------------------- #
# Catch-all for ALB default rule: log unmapped paths.
# --------------------------------------------------------------------------- #

@app.api_route("/{full_path:path}",
               methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
async def catchall(full_path: str, request: Request):
    logger.warning("unmapped %s %s", request.method, request.url.path)
    raise HTTPException(status.HTTP_404_NOT_FOUND,
                        f"no route for {request.method} /{full_path}")


def main() -> None:
    import uvicorn
    s = get_settings()
    uvicorn.run("main:app", host=s.HOST, port=s.PORT, log_level=s.LOG_LEVEL.lower())


if __name__ == "__main__":
    main()
