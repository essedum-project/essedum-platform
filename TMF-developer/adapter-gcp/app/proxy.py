from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import HTTPException, Request, Response

logger = logging.getLogger(__name__)

# Headers we don't propagate when proxying.
_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}


# Map snake_case keys (proto-style, what proxy_flow/agent.py emits) to the
# camelCase keys required by a2a_fabric_rest.yaml. Applied recursively to any
# Message/Task/Artifact dict before it goes back to the caller.
_SNAKE_TO_CAMEL = {
    "message_id": "messageId",
    "task_id": "taskId",
    "context_id": "contextId",
    "reference_task_ids": "referenceTaskIds",
    "media_type": "mediaType",
    "artifact_id": "artifactId",
    "input_modes": "inputModes",
    "output_modes": "outputModes",
    "accepted_output_modes": "acceptedOutputModes",
    "history_length": "historyLength",
    "return_immediately": "returnImmediately",
}


def _to_camel(obj: Any) -> Any:
    """Recursively rename snake_case keys to camelCase per A2A-T REST spec."""
    if isinstance(obj, dict):
        return {
            _SNAKE_TO_CAMEL.get(k, k): _to_camel(v) for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_to_camel(v) for v in obj]
    return obj


async def forward(
    http: httpx.AsyncClient,
    target_url: str,
    request: Request,
    extra_headers: dict[str, str] | None = None,
) -> Response:
    """Read the inbound request body+headers and POST verbatim to target_url.

    Returns the upstream response verbatim (status, headers, body). The two
    Fabric-bound routes call without extra_headers; the agent-bound route
    passes ``{"Authorization": "Bearer ..."}``.
    """
    body = await request.body()

    fwd_headers = {
        k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP
    }
    if extra_headers:
        fwd_headers.update(extra_headers)

    try:
        upstream = await http.post(target_url, content=body, headers=fwd_headers)
    except httpx.HTTPError as e:
        logger.exception("Forward to %s failed", target_url)
        raise HTTPException(status_code=502, detail=f"Upstream error: {e}") from e

    resp_headers = {
        k: v for k, v in upstream.headers.items() if k.lower() not in _HOP_BY_HOP
    }
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=resp_headers,
        media_type=upstream.headers.get("content-type"),
    )


async def aggregate_sse_to_task(
    http: httpx.AsyncClient,
    target_url: str,
    body: bytes,
    headers: dict[str, str],
    agent_key: str,
) -> dict[str, Any]:
    """Stream-call the agent, consume its SSE events, return a spec A2ATask dict.

    Agent is expected to emit `event: status-update` lines whose `data:` payload
    is a JSON object shaped like `{task_id, context_id, status:{state, message,
    timestamp}, metadata?}` (matches what proxy_flow/agent.py produces today).
    Optionally `event: artifact-update` events are collected into `artifacts`.

    The final Task uses:
      - id        : last seen task_id, or a newly generated UUID
      - contextId : last seen context_id, or a newly generated UUID
      - status    : the LAST status event (terminal if any was seen)
      - history   : every status.message in order seen (role=ROLE_AGENT)
      - artifacts : aggregated from artifact-update events
      - metadata  : { "agentKey": <kid> }
    """
    task_id: str | None = None
    context_id: str | None = None
    last_status: dict[str, Any] | None = None
    history: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []

    current_event = "message"
    try:
        async with http.stream("POST", target_url, content=body, headers=headers) as resp:
            if resp.status_code >= 400:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")
                logger.warning("Agent returned %d: %s", resp.status_code, err_body[:500])
                return _failed_task(
                    agent_key,
                    f"agent HTTP {resp.status_code}: {err_body[:200]}",
                    task_id,
                    context_id,
                )

            async for raw in resp.aiter_lines():
                line = raw.rstrip("\r")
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
                    if "task_id" in payload:
                        task_id = payload["task_id"]
                    if "context_id" in payload:
                        context_id = payload["context_id"]
                    status = payload.get("status")
                    if isinstance(status, dict):
                        last_status = _to_camel(status)
                        msg = last_status.get("message")
                        if isinstance(msg, dict):
                            history.append(msg)
                elif current_event == "artifact-update":
                    art = payload.get("artifact")
                    if isinstance(art, dict):
                        artifacts.append(_to_camel(art))
    except httpx.HTTPError as e:
        logger.exception("Stream from %s failed", target_url)
        return _failed_task(agent_key, f"upstream error: {e}", task_id, context_id)

    if last_status is None:
        return _failed_task(
            agent_key, "agent produced no status events", task_id, context_id,
        )

    return {
        "id": task_id or f"task-{uuid.uuid4().hex[:8]}",
        "contextId": context_id or f"ctx-{uuid.uuid4().hex[:8]}",
        "status": last_status,
        "history": history,
        "artifacts": artifacts,
        "metadata": {"agentKey": agent_key},
    }


def _failed_task(
    agent_key: str,
    reason: str,
    task_id: str | None,
    context_id: str | None,
) -> dict[str, Any]:
    return {
        "id": task_id or f"task-{uuid.uuid4().hex[:8]}",
        "contextId": context_id or f"ctx-{uuid.uuid4().hex[:8]}",
        "status": {
            "state": "TASK_STATE_FAILED",
            "message": {
                "messageId": f"msg-{uuid.uuid4().hex[:8]}",
                "role": "ROLE_AGENT",
                "parts": [{"text": reason}],
            },
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "history": [],
        "artifacts": [],
        "metadata": {"agentKey": agent_key},
    }


def _sse_event(event: str, data: dict[str, Any]) -> bytes:
    """Format an SSE frame. Two newlines terminate the event per spec."""
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode("utf-8")


async def stream_sse_to_spec(
    http: httpx.AsyncClient,
    target_url: str,
    body: bytes,
    headers: dict[str, str],
    agent_key: str,
):
    """A2A-T Pattern B — yield spec-shaped SSE frames as the agent produces them.

    Translates each agent SSE event into a `StreamResponse` envelope per
    a2a_fabric_rest.yaml `/a2a/{agentKey}/message:stream`:

      - First status seen           ->  data: {"task": {id, contextId, status, metadata}}
      - Subsequent status updates   ->  data: {"statusUpdate": {taskId, contextId, status}}
      - Artifact updates            ->  data: {"artifactUpdate": {taskId, contextId, artifact}}

    Errors are surfaced as a final synthetic statusUpdate with TASK_STATE_FAILED.
    """
    task_id: str | None = None
    context_id: str | None = None
    sent_initial_task = False
    current_event = "message"

    try:
        async with http.stream("POST", target_url, content=body, headers=headers) as resp:
            if resp.status_code >= 400:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")
                logger.warning("Agent returned %d: %s", resp.status_code, err_body[:500])
                yield _sse_event("status-update", {
                    "statusUpdate": {
                        "taskId": f"task-{uuid.uuid4().hex[:8]}",
                        "contextId": f"ctx-{uuid.uuid4().hex[:8]}",
                        "status": {
                            "state": "TASK_STATE_FAILED",
                            "message": {
                                "messageId": f"msg-{uuid.uuid4().hex[:8]}",
                                "role": "ROLE_AGENT",
                                "parts": [{"text": f"agent HTTP {resp.status_code}: {err_body[:200]}"}],
                            },
                            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                        "metadata": {"agentKey": agent_key},
                    },
                })
                return

            # Keepalive ping pattern: a background task injects SSE comment
            # frames every 20 s so that idle-timeout proxies between the GCP
            # adapter and Fabric (Cloud Run, ALB, CDN) don't drop the connection
            # during quiet periods (e.g. Phase C tool calls in the triaging agent).
            queue: asyncio.Queue[str | bytes | None] = asyncio.Queue()

            async def _pump() -> None:
                try:
                    async for raw in resp.aiter_lines():
                        await queue.put(raw)
                finally:
                    await queue.put(None)

            async def _ping() -> None:
                while True:
                    await asyncio.sleep(20)
                    await queue.put(b": ping\n\n")

            pump_task = asyncio.create_task(_pump())
            ping_task = asyncio.create_task(_ping())
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    # Pre-formed keepalive frame — yield directly to Fabric.
                    if isinstance(item, bytes):
                        yield item
                        continue
                    # Normal SSE line — process as before.
                    line = item.rstrip("\r")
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
                        if "task_id" in payload:
                            task_id = payload["task_id"]
                        if "context_id" in payload:
                            context_id = payload["context_id"]
                        status = payload.get("status")
                        if not isinstance(status, dict):
                            continue
                        status_camel = _to_camel(status)

                        if not sent_initial_task:
                            # First event becomes the Task creation envelope.
                            yield _sse_event("status-update", {
                                "task": {
                                    "id": task_id or f"task-{uuid.uuid4().hex[:8]}",
                                    "contextId": context_id or f"ctx-{uuid.uuid4().hex[:8]}",
                                    "status": status_camel,
                                    "metadata": {"agentKey": agent_key},
                                },
                            })
                            sent_initial_task = True
                        else:
                            yield _sse_event("status-update", {
                                "statusUpdate": {
                                    "taskId": task_id,
                                    "contextId": context_id,
                                    "status": status_camel,
                                },
                            })

                    elif current_event == "artifact-update":
                        art = payload.get("artifact")
                        if isinstance(art, dict):
                            yield _sse_event("artifact-update", {
                                "artifactUpdate": {
                                    "taskId": task_id,
                                    "contextId": context_id,
                                    "artifact": _to_camel(art),
                                },
                            })
            finally:
                ping_task.cancel()
                pump_task.cancel()

    except httpx.HTTPError as e:
        logger.exception("Stream from %s failed", target_url)
        yield _sse_event("status-update", {
            "statusUpdate": {
                "taskId": task_id or f"task-{uuid.uuid4().hex[:8]}",
                "contextId": context_id or f"ctx-{uuid.uuid4().hex[:8]}",
                "status": {
                    "state": "TASK_STATE_FAILED",
                    "message": {
                        "messageId": f"msg-{uuid.uuid4().hex[:8]}",
                        "role": "ROLE_AGENT",
                        "parts": [{"text": f"upstream error: {e}"}],
                    },
                    "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                "metadata": {"agentKey": agent_key},
            },
        })