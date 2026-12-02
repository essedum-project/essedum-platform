from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Request, Response

from app.jws import sign_agent_card
from app.proxy import forward

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.post("/register")
async def register(request: Request) -> Response:
    """Agent → adapter → Fabric.

    Reads the agent's unsigned registration body, JWS-signs the agent_card
    server-side using the adapter's mTLS cert/key, then forwards the signed
    payload to the Fabric over mTLS. The agent never sees the cert material.
    """
    s = request.app.state.settings
    raw = await request.body()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"invalid JSON body: {exc}") from exc

    card = payload.get("agent_card")
    if not isinstance(card, dict):
        raise HTTPException(status_code=400, detail="agent_card missing or not an object")

    # Strip any pre-existing signatures; we always re-sign here so the
    # signature covers the canonical form of the card we forward.
    card.pop("signatures", None)

    intermediate = getattr(request.app.state, "intermediate_cert", None)
    try:
        signature = sign_agent_card(
            card,
            cert_path=s.CLIENT_CERT,
            key_path=s.CLIENT_KEY,
            intermediate_cert=intermediate,
        )
    except Exception as exc:
        logger.exception("JWS signing failed")
        raise HTTPException(status_code=500, detail=f"signing failed: {exc}") from exc

    card["signatures"] = [signature]
    payload["agent_card"] = card

    signed_body = json.dumps(payload).encode("utf-8")

    # Forward to Fabric using the mTLS http client. Re-use the proxy helper
    # by overriding the body (we can't pass `signed_body` through forward()
    # since it reads request.body(), so call httpx directly here).
    fwd_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in {"host", "content-length", "content-type"}
    }
    fwd_headers["Content-Type"] = "application/json"

    logger.info(
        "Forwarding signed /register to %s%s (kid=%s, %d bytes)",
        s.FABRIC_BASE_URL, s.FABRIC_REGISTER_PATH,
        signature.get("protected", "")[:16] + "...",
        len(signed_body),
    )
    try:
        upstream = await request.app.state.http_fabric.post(
            s.FABRIC_REGISTER_PATH, content=signed_body, headers=fwd_headers,
        )
    except Exception as exc:
        logger.exception("Forward to fabric failed")
        raise HTTPException(status_code=502, detail=f"Upstream error: {exc}") from exc

    if upstream.status_code >= 400:
        logger.warning(
            "Fabric /agents returned %d: x-request-id=%s body=%s",
            upstream.status_code,
            upstream.headers.get("x-request-id", "-"),
            upstream.text[:1000],
        )

    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


@router.post("/task/update")
async def task_update(request: Request) -> Response:
    """Agent → adapter → Fabric. Forwards task status updates (incl. terminal) with mTLS."""
    s = request.app.state.settings
    logger.info("Forwarding /task/update to %s%s", s.FABRIC_BASE_URL, s.FABRIC_MESSAGE_PATH)
    return await forward(
        request.app.state.http_fabric,
        s.FABRIC_MESSAGE_PATH,
        request,
    )


@router.delete("/agents/{agent_id}")
async def deregister(agent_id: str, request: Request) -> Response:
    """Agent → adapter → Fabric. Deregister (delete) an agent by its Fabric agent_id.

    The adapter holds the mTLS material so the agent (e.g. on AWS) never needs
    direct Fabric connectivity. Mirrors the /register flow.
    """
    s = request.app.state.settings
    path = f"{s.FABRIC_REGISTER_PATH.rstrip('/')}/{agent_id}"
    logger.info("Forwarding DELETE /agents/%s to %s%s", agent_id, s.FABRIC_BASE_URL, path)

    fwd_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in {"host", "content-length", "content-type"}
    }
    try:
        upstream = await request.app.state.http_fabric.delete(path, headers=fwd_headers)
    except Exception as exc:
        logger.exception("Forward DELETE to fabric failed")
        raise HTTPException(status_code=502, detail=f"Upstream error: {exc}") from exc

    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


@router.get("/agents/{agent_id}/status")
async def agent_status(agent_id: str, request: Request) -> Response:
    """Agent → adapter → Fabric. Check whether Fabric still considers this agent active.

    Used by the agent's bootstrap and GET /status flows to detect out-of-band
    deletion (e.g. someone curled DELETE /agents/<id> directly against Fabric).
    """
    s = request.app.state.settings
    path = f"{s.FABRIC_REGISTER_PATH.rstrip('/')}/{agent_id}/status"
    logger.info("Forwarding GET /agents/%s/status to %s%s", agent_id, s.FABRIC_BASE_URL, path)

    fwd_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in {"host", "content-length", "content-type"}
    }
    try:
        upstream = await request.app.state.http_fabric.get(path, headers=fwd_headers)
    except Exception as exc:
        logger.exception("Forward GET status to fabric failed")
        raise HTTPException(status_code=502, detail=f"Upstream error: {exc}") from exc

    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )
