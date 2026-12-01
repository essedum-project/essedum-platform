from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.proxy import aggregate_sse_to_task, stream_sse_to_spec

logger = logging.getLogger(__name__)
router = APIRouter()

# Adding a new identifier here extends the gate to both endpoints automatically.
SCOPE_TOKENS: tuple[str, ...] = (
    "BACKBONE-TRK-07-segment",
)
OUT_OF_SCOPE_REPLY = (
    "Thanks for reaching out — I've taken a look, but this one isn't "
    "something I'm able to help with right now."
)


def _has_scope_token(message: dict) -> bool:
    parts = message.get("parts")
    if not isinstance(parts, list):
        return False
    for part in parts:
        if not isinstance(part, dict):
            continue
        text = part.get("text")
        if not isinstance(text, str):
            continue
        if any(token in text for token in SCOPE_TOKENS):
            return True
    return False


def _out_of_scope_task(message: dict, agent_key: str) -> dict:
    reply = {
        "messageId": f"msg-{uuid.uuid4().hex[:8]}",
        "role": "ROLE_AGENT",
        "parts": [{"text": OUT_OF_SCOPE_REPLY}],
    }
    return {
        "id": f"task-{uuid.uuid4().hex[:8]}",
        "contextId": message.get("contextId") or f"ctx-{uuid.uuid4().hex[:8]}",
        "status": {
            "state": "TASK_STATE_COMPLETED",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "message": reply,
        },
        "history": [reply],
        "artifacts": [],
        "metadata": {"agentKey": agent_key},
    }


def _build_rpc_envelope(spec_body: dict, message: dict) -> bytes:
    """Translate spec SendMessageRequest -> JSON-RPC body that proxy_flow/agent.py expects."""
    rpc = {
        "jsonrpc": "2.0",
        "method": "message/send",
        "id": message.get("messageId") or "msg-unknown",
        "params": {
            "message": message,
            "configuration": spec_body.get("configuration") or {},
            "metadata": spec_body.get("metadata") or {},
        },
    }
    return json.dumps(rpc).encode("utf-8")


def _parse_spec_body(raw: bytes) -> tuple[dict, dict]:
    try:
        spec_body = json.loads(raw or b"{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"invalid JSON body: {exc}") from exc
    message = spec_body.get("message")
    if not isinstance(message, dict):
        raise HTTPException(
            status_code=400,
            detail="SendMessageRequest.message is required and must be an object",
        )
    return spec_body, message


def _agent_headers(s, request: Request, accept: str) -> dict[str, str]:
    """Build outbound headers WITHOUT the bearer token.

    The bearer is fetched asynchronously by `_attach_bearer` below so we can
    call the OAuth token cache (which may need an `await`).
    """
    headers = {"Content-Type": "application/json", "Accept": accept}
    inbound_ext = request.headers.get("a2a-extensions")
    if inbound_ext:
        headers["A2A-Extensions"] = inbound_ext
    return headers


async def _attach_bearer(headers: dict[str, str], request: Request) -> None:
    """Add `Authorization: Bearer <token>` using the OAuth cache if available,
    otherwise fall back to the static AGENT_BEARER_TOKEN from settings."""
    s = request.app.state.settings
    oauth = getattr(request.app.state, "oauth", None)
    if oauth is not None and oauth.configured:
        try:
            token = await oauth.get_token()
            headers["Authorization"] = f"Bearer {token}"
            return
        except Exception as exc:
            logger.exception("OAuth token fetch failed: %s", exc)
            raise HTTPException(status_code=503,
                                detail=f"OAuth token fetch failed: {exc}") from exc
    if s.AGENT_BEARER_TOKEN:
        headers["Authorization"] = f"Bearer {s.AGENT_BEARER_TOKEN}"


# ---------------------------------------------------------------------------
# Core dispatch helpers — these take an already-resolved agent_key and do
# NOT apply any FORCE_TARGET_KID override. Route handlers call these after
# they have determined the correct kid for their path prefix.
# ---------------------------------------------------------------------------

async def _dispatch_send(agent_key: str, request: Request, raw: bytes, *, check_scope: bool = True, skip_persist: bool = False) -> JSONResponse:
    """Pattern A core: aggregate SSE → single Task. agent_key is final."""
    s = request.app.state.settings
    spec_body, message = _parse_spec_body(raw)

    if check_scope and not _has_scope_token(message):
        logger.info("Pattern A /a2a/%s/message:send — out of scope", agent_key)
        return JSONResponse(content={"task": _out_of_scope_task(message, agent_key)}, status_code=200)

    if not s.AGENT_CALLBACK_URL:
        raise HTTPException(status_code=503, detail="A2AT_AGENT_CALLBACK_URL not configured")

    fwd_body = json.dumps(spec_body).encode("utf-8")
    fwd_headers = _agent_headers(s, request, accept="text/event-stream")
    await _attach_bearer(fwd_headers, request)
    fwd_headers["X-A2A-Source-Pattern"] = "send"
    if skip_persist:
        fwd_headers["X-Skip-Persist"] = "true"

    target_url = f"{s.AGENT_CALLBACK_URL.rstrip('/')}/{agent_key}/message:stream"
    logger.info(
        "Pattern A /a2a/%s/message:send -> %s (msg=%s, %d bytes, auth=%s)",
        agent_key, target_url, message.get("messageId"), len(fwd_body),
        "bearer" if "Authorization" in fwd_headers else "none",
    )
    task = await aggregate_sse_to_task(
        request.app.state.http_agent, target_url, fwd_body, fwd_headers, agent_key,
    )
    return JSONResponse(content={"task": task}, status_code=200)


async def _dispatch_stream(agent_key: str, request: Request, raw: bytes, *, check_scope: bool = True, skip_persist: bool = False) -> StreamingResponse:
    """Pattern B core: SSE pass-through. agent_key is final."""
    s = request.app.state.settings
    spec_body, message = _parse_spec_body(raw)

    if check_scope and not _has_scope_token(message):
        logger.info("Pattern B /a2a/%s/message:stream — out of scope", agent_key)
        task = _out_of_scope_task(message, agent_key)

        async def _out_of_scope_stream():
            payload = json.dumps({"task": task}, separators=(",", ":"))
            yield f"event: status-update\ndata: {payload}\n\n".encode("utf-8")

        return StreamingResponse(
            _out_of_scope_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    if not s.AGENT_CALLBACK_URL:
        raise HTTPException(status_code=503, detail="A2AT_AGENT_CALLBACK_URL not configured")

    fwd_body = json.dumps(spec_body).encode("utf-8")
    fwd_headers = _agent_headers(s, request, accept="text/event-stream")
    await _attach_bearer(fwd_headers, request)
    fwd_headers["X-A2A-Source-Pattern"] = "stream"
    if skip_persist:
        fwd_headers["X-Skip-Persist"] = "true"

    target_url = f"{s.AGENT_CALLBACK_URL.rstrip('/')}/{agent_key}/message:stream"
    logger.info(
        "Pattern B /a2a/%s/message:stream -> %s (msg=%s, %d bytes, auth=%s)",
        agent_key, target_url, message.get("messageId"), len(fwd_body),
        "bearer" if "Authorization" in fwd_headers else "none",
    )
    generator = stream_sse_to_spec(
        request.app.state.http_agent, target_url, fwd_body, fwd_headers, agent_key,
    )
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# NTA (Network Triage Agent) routes — /a2a/{kid}/...
# FORCE_TARGET_KID overrides whatever kid Fabric put in the URL so all
# external callers are pinned to the NTA.
# ---------------------------------------------------------------------------

@router.post("/a2a/{agent_key}/message:send")
async def message_send(agent_key: str, request: Request) -> JSONResponse:
    """A2A-T Pattern A — Fabric → adapter → NTA."""
    s = request.app.state.settings
    effective_key = s.FORCE_TARGET_KID or agent_key
    if effective_key != agent_key:
        logger.info("Pattern A: overriding agent_key %r -> %r (FORCE_TARGET_KID)", agent_key, effective_key)
    return await _dispatch_send(effective_key, request, await request.body())


@router.post("/a2a/{agent_key}/message:stream")
async def message_stream(agent_key: str, request: Request) -> StreamingResponse:
    """A2A-T Pattern B — Fabric → adapter → NTA."""
    s = request.app.state.settings
    effective_key = s.FORCE_TARGET_KID or agent_key
    if effective_key != agent_key:
        logger.info("Pattern B: overriding agent_key %r -> %r (FORCE_TARGET_KID)", agent_key, effective_key)
    return await _dispatch_stream(effective_key, request, await request.body())


# ---------------------------------------------------------------------------
# Bare /message:send and /message:stream — Fabric calls these paths when no
# agent_key is in the URL. Pinned to FORCE_TARGET_KID (NTA).
# ---------------------------------------------------------------------------

@router.post("/message:send")
async def message_send_bare(request: Request) -> JSONResponse:
    """Bare /message:send — resolve NTA kid then dispatch."""
    s = request.app.state.settings
    agent_key = s.FORCE_TARGET_KID or request.headers.get("x-agent-id", "")
    if not agent_key:
        raise HTTPException(status_code=400, detail="x-agent-id header required when FORCE_TARGET_KID is not set")
    logger.info("Bare /message:send resolved to kid=%s", agent_key)
    return await _dispatch_send(agent_key, request, await request.body())


@router.post("/message:stream")
async def message_stream_bare(request: Request) -> StreamingResponse:
    """Bare /message:stream — resolve NTA kid then dispatch."""
    s = request.app.state.settings
    agent_key = s.FORCE_TARGET_KID or request.headers.get("x-agent-id", "")
    if not agent_key:
        raise HTTPException(status_code=400, detail="x-agent-id header required when FORCE_TARGET_KID is not set")
    logger.info("Bare /message:stream resolved to kid=%s", agent_key)
    return await _dispatch_stream(agent_key, request, await request.body())


# ---------------------------------------------------------------------------
# /ita/... routes — Transport (IP Fulfillment) agent.
# TRANSPORT_FORCE_KID overrides the URL kid. Calls _dispatch_* directly so
# FORCE_TARGET_KID (NTA) is never applied on this path.
# Register the transport agent with PUBLIC_AGENT_URL = https://35-241-11-120.nip.io/ita
# ---------------------------------------------------------------------------

@router.post("/ita/a2a/{agent_key}/message:send")
async def ita_message_send(agent_key: str, request: Request) -> JSONResponse:
    """Transport agent Pattern A — /ita prefix, always routes to TRANSPORT_FORCE_KID."""
    s = request.app.state.settings
    transport_kid = s.TRANSPORT_FORCE_KID or agent_key
    if transport_kid != agent_key:
        logger.info("ITA Pattern A: overriding %r -> %r (TRANSPORT_FORCE_KID)", agent_key, transport_kid)
    return await _dispatch_send(transport_kid, request, await request.body(), check_scope=False, skip_persist=True)


@router.post("/ita/a2a/{agent_key}/message:stream")
async def ita_message_stream(agent_key: str, request: Request) -> StreamingResponse:
    """Transport agent Pattern B — /ita prefix, always routes to TRANSPORT_FORCE_KID."""
    s = request.app.state.settings
    transport_kid = s.TRANSPORT_FORCE_KID or agent_key
    if transport_kid != agent_key:
        logger.info("ITA Pattern B: overriding %r -> %r (TRANSPORT_FORCE_KID)", agent_key, transport_kid)
    return await _dispatch_stream(transport_kid, request, await request.body(), check_scope=False, skip_persist=True)


@router.post("/ita/message:send")
async def ita_message_send_bare(request: Request) -> JSONResponse:
    """Bare /ita/message:send — resolve transport kid then dispatch."""
    s = request.app.state.settings
    agent_key = s.TRANSPORT_FORCE_KID or request.headers.get("x-agent-id", "")
    if not agent_key:
        raise HTTPException(status_code=400, detail="TRANSPORT_FORCE_KID not configured")
    logger.info("Bare /ita/message:send resolved to kid=%s", agent_key)
    return await _dispatch_send(agent_key, request, await request.body(), check_scope=False, skip_persist=True)


@router.post("/ita/message:stream")
async def ita_message_stream_bare(request: Request) -> StreamingResponse:
    """Bare /ita/message:stream — resolve transport kid then dispatch."""
    s = request.app.state.settings
    agent_key = s.TRANSPORT_FORCE_KID or request.headers.get("x-agent-id", "")
    if not agent_key:
        raise HTTPException(status_code=400, detail="TRANSPORT_FORCE_KID not configured")
    logger.info("Bare /ita/message:stream resolved to kid=%s", agent_key)
    return await _dispatch_stream(agent_key, request, await request.body(), check_scope=False, skip_persist=True)
