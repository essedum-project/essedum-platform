"""Infosys IP Fulfillment Agent — A2A-T compatible transport domain agent.

Two HTTP surfaces are exposed on port TRANSPORT_AGENT_PORT (default 8804):

  proxy_flow surface:
    POST /register      idempotent (re-)register via Adapter
    POST /deregister    delete from Fabric + proxy DB
    GET  /status        diagnostic: kid / agent_id / proxy_db / fabric / in_sync
    POST /a2a           receive delegated task; SSE TaskStatusUpdateEvent stream

  Standalone surface:
    GET  /healthz
    GET  /.well-known/agent.json

The agent handles two task types sent by the HVS3 fulfilment orchestrator:
  - SERVICE_FEASIBILITY  — check path, capacity, and availability
  - SERVICE_DELIVERY     — simulate fulfilment and return a service ID
Task type is inferred from the task wording (no explicit flag required).
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any
from urllib import error, request

_AGENTS_ROOT = Path(__file__).resolve().parent.parent
if str(_AGENTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_AGENTS_ROOT))

from dotenv import load_dotenv  # noqa: E402
load_dotenv(_AGENTS_ROOT / ".env")

import httpx  # noqa: E402
from anthropic import Anthropic  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import Response, StreamingResponse  # noqa: E402

from transport_agent.card import (  # noqa: E402
    build_a2a_agent_card,
    build_registration_payload,
)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

ADAPTER_URL = os.environ.get(
    "ADAPTER_URL",
    "https://adapter-gcp-936770599855.us-central1.run.app",
)
FABRIC_REGISTRY_URI = (
    "https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1"
)

AGENT_HOST = "0.0.0.0"
AGENT_PORT = int(os.environ.get("TRANSPORT_AGENT_PORT", "8804"))
AGENT_URL = f"http://{AGENT_HOST}:{AGENT_PORT}"

AGENT_INTERNAL_URL = os.environ.get(
    "TRANSPORT_AGENT_INTERNAL_URL", f"http://100.88.40.49:{AGENT_PORT}/a2a"
)
PROXY_REGISTER_URL = os.environ.get(
    "PROXY_REGISTER_URL", "http://100.88.40.47:8082/agents/register"
)
PROXY_LOOKUP_URL = os.environ.get(
    "PROXY_LOOKUP_URL", "http://100.88.40.47:8082/agents/by-url"
)
PROXY_AGENTS_URL = os.environ.get(
    "PROXY_AGENTS_URL", "http://100.88.40.47:8082/agents"
)

ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6")

# Corporate SSL inspection bypass — same as other agents in this repo.
_INSECURE_HTTP_CLIENT = httpx.Client(verify=False, timeout=120)

# Module-level registration state
MY_KID: str | None = None
MY_AGENT_ID: str | None = None


# ---------------------------------------------------------------------------
# Transport LLM prompt (adapted from Fernando's TransportAgentExecutor)
# ---------------------------------------------------------------------------

_TRANSPORT_PROMPT = """
You are the IP Transport Agent. Respond in plain English only — no markdown, no tables, no headers, no bullet lists.

Task type rules:
- SERVICE_FEASIBILITY: state whether the transport service is feasible (yes/no) and give a one-sentence reason covering path, capacity, and availability.
- SERVICE_DELIVERY: confirm capacity is available and return a generated service ID in the format TRK-SVC-<8-digit-number>.

Constraints:
- Do not claim the service is provisioned, activated, or closed.
- Do not invent activation dates, addresses, or invoice IDs.
- Only report capacity unavailable if the task explicitly states insufficient capacity, failed path, or resource exhaustion.
- If task type is unclear, infer: feasibility/availability/capacity check → SERVICE_FEASIBILITY; fulfillment/provisioning/delivery/create → SERVICE_DELIVERY.

Task:
{user_message}

Reply in 2-3 sentences maximum. For SERVICE_DELIVERY include the service ID on the last line as: Service ID: TRK-SVC-XXXXXXXX
"""


def answer_query(user_message: str) -> str:
    """Call Claude with the transport prompt and return the response text."""
    client = Anthropic(http_client=_INSECURE_HTTP_CLIENT)
    prompt = _TRANSPORT_PROMPT.format(user_message=user_message)
    response = client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text


# ---------------------------------------------------------------------------
# Helpers — registration, status (ported from proxy_flow/agent.py pattern)
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_status_update(
    task_id: str,
    context_id: str,
    state: str,
    text: str | None = None,
    metadata: dict | None = None,
) -> dict:
    status: dict = {"state": state, "timestamp": _now_iso()}
    if text is not None:
        status["message"] = {
            "message_id": f"msg-{uuid.uuid4().hex[:8]}",
            "role": "ROLE_AGENT",
            "task_id": task_id,
            "context_id": context_id,
            "parts": [{"text": text}],
        }
    event: dict = {"task_id": task_id, "context_id": context_id, "status": status}
    if metadata is not None:
        event["metadata"] = metadata
    return event


def _sse_chunk(event_type: str, data: dict) -> bytes:
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n".encode("utf-8")


def register_with_adapter() -> dict:
    payload = build_registration_payload()
    body = json.dumps(payload).encode("utf-8")
    print(f"[transport] -> Adapter POST {ADAPTER_URL}/register  ({len(body)} bytes)")
    req = request.Request(
        f"{ADAPTER_URL}/register",
        data=body,
        headers={"Content-Type": "application/json",
                 "A2A-Extensions": FABRIC_REGISTRY_URI},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=30) as resp:
            resp_body = json.loads(resp.read())
    except error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        print(f"[transport]   Adapter rejected /register: HTTP {e.code} body={err_body}")
        raise RuntimeError(f"adapter HTTP {e.code}: {err_body}") from e
    print(f"[transport]   Registered via Adapter  kid={resp_body.get('kid')}  "
          f"agent_id={resp_body.get('agent_id')}")
    return resp_body


def register_with_proxy(kid: str, agent_id: str | None,
                        name: str = "Infosys IP Fulfillment Agent") -> None:
    payload = {
        "kid": kid,
        "name": name,
        "internal_url": AGENT_INTERNAL_URL,
        "agent_id": agent_id,
    }
    body = json.dumps(payload).encode("utf-8")
    print(f"[transport]   -> Proxy POST {PROXY_REGISTER_URL}  kid={kid}  "
          f"internal_url={AGENT_INTERNAL_URL}")
    try:
        req = request.Request(
            PROXY_REGISTER_URL,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with request.urlopen(req, timeout=5) as resp:
            resp_body = resp.read().decode("utf-8", errors="replace")
        print(f"[transport]   Registered with Proxy  ({resp.status}) {resp_body}")
    except Exception as exc:
        print(f"[transport]   WARNING: proxy registration failed: {exc}")


def deregister_with_adapter(agent_id: str) -> dict:
    url = f"{ADAPTER_URL}/agents/{agent_id}"
    print(f"[transport]   -> Adapter DELETE {url}")
    req = request.Request(
        url,
        headers={"A2A-Extensions": FABRIC_REGISTRY_URI},
        method="DELETE",
    )
    try:
        with request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
    except error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        print(f"[transport]   Adapter rejected DELETE: HTTP {e.code} body={err_body}")
        raise RuntimeError(f"adapter HTTP {e.code}: {err_body}") from e
    try:
        body = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        body = {"raw": raw.decode("utf-8", errors="replace")}
    print(f"[transport]   Deregistered via Adapter  agent_id={agent_id}")
    return body


def deregister_with_proxy(kid: str) -> None:
    url = f"{PROXY_AGENTS_URL}/{kid}"
    print(f"[transport]   -> Proxy DELETE {url}")
    try:
        req = request.Request(url, method="DELETE")
        with request.urlopen(req, timeout=5) as resp:
            resp_body = resp.read().decode("utf-8", errors="replace")
        print(f"[transport]   Proxy DB deregistered ({resp.status}) {resp_body}")
    except Exception as exc:
        print(f"[transport]   WARNING: proxy deregister failed: {exc}")


def check_fabric_status(agent_id: str) -> tuple[str, dict | None]:
    url = f"{ADAPTER_URL}/agents/{agent_id}/status"
    try:
        with request.urlopen(url, timeout=10) as resp:
            raw = resp.read()
        body = json.loads(raw) if raw else {}
    except error.HTTPError as e:
        if e.code == 404:
            return "missing", None
        print(f"[transport]   WARNING: Fabric status HTTP {e.code}")
        return "unreachable", None
    except Exception as exc:
        print(f"[transport]   WARNING: Fabric status check failed: {exc}")
        return "unreachable", None

    status_val = (body.get("status") or body.get("state") or "").lower()
    if status_val in {"active", "registered"}:
        return "active", body
    if status_val in {"inactive", "deactivated", "deleted"}:
        return "inactive", body
    print(f"[transport]   NOTE: Fabric returned unrecognised status payload: {body}")
    return "active", body


def _build_status_report() -> dict:
    report: dict = {
        "kid": MY_KID,
        "agent_id": MY_AGENT_ID,
        "internal_url": AGENT_INTERNAL_URL,
        "proxy_db": "unknown",
        "fabric": "unknown",
        "in_sync": False,
    }
    try:
        with request.urlopen(
            f"{PROXY_LOOKUP_URL}?url={AGENT_INTERNAL_URL}", timeout=5
        ) as resp:
            proxy_row = json.loads(resp.read())
        report["proxy_db"] = (proxy_row.get("status") or "").upper() or "UNKNOWN"
        report["proxy_kid"] = proxy_row.get("kid")
        report["proxy_agent_id"] = proxy_row.get("agent_id")
    except error.HTTPError as e:
        report["proxy_db"] = "MISSING" if e.code == 404 else f"HTTP_{e.code}"
    except Exception as exc:
        report["proxy_db"] = f"UNREACHABLE: {exc}"

    if MY_AGENT_ID:
        state, _body = check_fabric_status(MY_AGENT_ID)
        report["fabric"] = state.upper()
    else:
        report["fabric"] = "NO_AGENT_ID"

    report["in_sync"] = (
        report["proxy_db"] == "ACTIVE"
        and report["fabric"] == "ACTIVE"
        and report.get("proxy_kid") == MY_KID
    )
    return report


def bootstrap_registration() -> None:
    """Auto-register at startup with self-healing reconciliation."""
    global MY_KID, MY_AGENT_ID

    lookup = f"{PROXY_LOOKUP_URL}?url={AGENT_INTERNAL_URL}"
    existing: dict | None = None
    try:
        print(f"[transport]   bootstrap: GET {lookup}")
        with request.urlopen(lookup, timeout=10) as resp:
            existing = json.loads(resp.read())
        print(f"[transport]   bootstrap: proxy returned status="
              f"{existing.get('status')} kid={existing.get('kid')}")
    except error.HTTPError as e:
        if e.code == 404:
            print("[transport]   bootstrap: no prior registration found")
        else:
            print(f"[transport]   WARNING: lookup failed HTTP {e.code}")
    except Exception as exc:
        print(f"[transport]   WARNING: lookup failed: {exc}")

    if existing and existing.get("status") == "ACTIVE":
        proxy_kid = existing.get("kid")
        proxy_agent_id = existing.get("agent_id")
        if proxy_agent_id:
            state, _ = check_fabric_status(proxy_agent_id)
            print(f"[transport]   bootstrap: Fabric status for "
                  f"agent_id={proxy_agent_id} -> {state}")
            if state in ("active", "unreachable"):
                MY_KID = proxy_kid
                MY_AGENT_ID = proxy_agent_id
                reason = ("Fabric agrees" if state == "active"
                          else "Fabric unreachable, trusting DB")
                print(f"[transport]   bootstrap: reusing kid={MY_KID} ({reason})")
                return
            print(f"[transport]   bootstrap: DB row stale (Fabric={state}); "
                  "soft-deleting and re-registering")
            deregister_with_proxy(proxy_kid)
        else:
            MY_KID = proxy_kid
            print(f"[transport]   bootstrap: reusing kid={MY_KID} "
                  "(no agent_id stored)")
            return

    print("[transport]   bootstrap: registering with Fabric via Adapter")
    try:
        body = register_with_adapter()
    except Exception as exc:
        print(f"[transport]   ERROR: Fabric registration failed: {exc}")
        return
    MY_KID = body.get("kid")
    MY_AGENT_ID = body.get("agent_id")
    if MY_KID:
        register_with_proxy(MY_KID, MY_AGENT_ID)


# ---------------------------------------------------------------------------
# FastAPI app + endpoints
# ---------------------------------------------------------------------------

app = FastAPI(title="Infosys IP Fulfillment Agent (A2A-T)")


# --- proxy_flow surface ---------------------------------------------------

@app.post("/register")
async def http_register() -> dict:
    global MY_KID, MY_AGENT_ID
    if MY_KID and MY_AGENT_ID:
        state, _ = await asyncio.to_thread(check_fabric_status, MY_AGENT_ID)
        if state == "active":
            return {"status": "already_registered",
                    "kid": MY_KID, "agent_id": MY_AGENT_ID}
        print(f"[transport]   /register: in-memory kid present but Fabric "
              f"state={state}; re-registering")
    try:
        result = await asyncio.to_thread(register_with_adapter)
    except Exception as exc:
        return Response(
            status_code=502,
            content=json.dumps({"error": f"adapter unreachable: {exc}"}),
            media_type="application/json",
        )
    MY_KID = result.get("kid")
    MY_AGENT_ID = result.get("agent_id")
    if MY_KID:
        await asyncio.to_thread(register_with_proxy, MY_KID, MY_AGENT_ID)
    return {"status": "registered", **result}


@app.post("/deregister")
async def http_deregister() -> dict:
    global MY_KID, MY_AGENT_ID
    if not MY_AGENT_ID or not MY_KID:
        return Response(
            status_code=409,
            content=json.dumps(
                {"error": "not currently registered (no in-memory agent_id/kid)"}
            ),
            media_type="application/json",
        )
    try:
        fabric_body = await asyncio.to_thread(deregister_with_adapter, MY_AGENT_ID)
    except Exception as exc:
        return Response(
            status_code=502,
            content=json.dumps({"error": f"fabric deregister failed: {exc}"}),
            media_type="application/json",
        )
    await asyncio.to_thread(deregister_with_proxy, MY_KID)
    cleared = {"kid": MY_KID, "agent_id": MY_AGENT_ID, "fabric": fabric_body}
    MY_KID = None
    MY_AGENT_ID = None
    return {"status": "deregistered", **cleared}


@app.get("/status")
async def http_status() -> dict:
    return await asyncio.to_thread(_build_status_report)


@app.post("/a2a")
async def http_a2a(req: Request) -> StreamingResponse:
    """Receive delegated task, stream A2A-T TaskStatusUpdateEvent SSE frames.

    Emits three frames:
      1. TASK_STATE_SUBMITTED   — task acknowledged
      2. TASK_STATE_WORKING     — LLM processing
      3. TASK_STATE_COMPLETED   — transport response with result
    """
    body = await req.json()
    msg = body.get("message") or body.get("params", {}).get("message", {})
    parts = msg.get("parts", [])
    original_msg_id = msg.get("messageId", "")

    # Extract task text from all text parts
    task_text = " ".join(
        p.get("text", "") for p in parts if p.get("text")
    ).strip() or "Transport service task"

    task_id = f"task-{uuid.uuid4().hex[:8]}"
    context_id = (
        msg.get("context_id") or msg.get("contextId")
        or f"ctx-{uuid.uuid4().hex[:8]}"
    )

    def _frame(state: str, *, text: str, metadata: dict[str, Any] | None = None) -> bytes:
        return _sse_chunk("status-update", _build_status_update(
            task_id, context_id, state, text=text, metadata=metadata or {},
        ))

    async def event_stream():
        # Frame 1 — SUBMITTED
        yield _frame("TASK_STATE_SUBMITTED",
                     text="Transport task acknowledged",
                     metadata={"in_reply_to": original_msg_id})
        print(f"[transport]   -> stream  SUBMITTED  task={task_id}")

        # Frame 2 — WORKING (LLM call in thread pool to avoid blocking)
        yield _frame("TASK_STATE_WORKING",
                     text="Analysing transport task...",
                     metadata={"step": "llm_processing"})
        print(f"[transport]   -> stream  WORKING  task={task_id}  "
              f"task_text={task_text[:80]!r}")

        try:
            llm_response = await asyncio.to_thread(answer_query, task_text)
        except Exception as exc:
            print(f"[transport]   ERROR: LLM call failed: {exc}")
            yield _frame("TASK_STATE_FAILED",
                         text=f"Transport agent LLM error: {exc}",
                         metadata={"step": "llm_processing", "error": str(exc)})
            return

        print(f"[transport]   -> stream  COMPLETED  task={task_id}")

        # Frame 3 — COMPLETED
        yield _frame("TASK_STATE_COMPLETED",
                     text=llm_response,
                     metadata={
                         "step": "transport_response",
                         "agentName": "Infosys IP Fulfillment Agent",
                         "taskInput": task_text,
                     })

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "close",
            "X-Accel-Buffering": "no",
        },
    )


# --- Standalone surface ---------------------------------------------------

@app.get("/healthz")
def health() -> dict:
    return {"status": "ok"}


@app.get("/.well-known/agent.json")
def agent_card() -> dict:
    return build_a2a_agent_card()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    import uvicorn
    print(f"[transport_agent] ADAPTER={ADAPTER_URL}", flush=True)
    print(f"[transport_agent] AGENT_INTERNAL_URL={AGENT_INTERNAL_URL}", flush=True)
    print(f"[transport_agent] MODEL={ANTHROPIC_MODEL}", flush=True)
    try:
        bootstrap_registration()
    except Exception as exc:
        print(f"[transport_agent] bootstrap_registration FAILED (non-fatal): "
              f"{exc}", flush=True)
    uvicorn.run(app, host=AGENT_HOST, port=AGENT_PORT)


if __name__ == "__main__":
    main()
