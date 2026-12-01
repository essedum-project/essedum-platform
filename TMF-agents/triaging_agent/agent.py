"""Network Triaging Agent - A2A-T compatible supervisor.

Two HTTP surfaces are exposed by the same FastAPI app on port AGENT_PORT
(default 8086 - same as the dummy supervisor it replaces in proxy_flow):

  proxy_flow surface (matches proxy_flow/agent.py bytes-for-bytes):
    POST /register      idempotent (re-)register via Adapter
    POST /deregister    delete from Fabric + proxy DB
    GET  /status        diagnostic: kid / agent_id / proxy_db / fabric / in_sync
    POST /a2a           receive delegated task; SSE TaskStatusUpdateEvent stream
    GET  /openapi.yaml  agent worker OpenAPI 3.0 spec

  Standalone demo surface (kept from earlier versions, used by run_demo.py):
    GET  /healthz
    GET  /.well-known/agent.json
    POST /a2a/message   single-shot A2A-T Task-T NL request -> JSON response
    POST /orchestrate   plain-JSON convenience entrypoint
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

import httpx  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import Response, StreamingResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from shared.llm_runner import run_react_loop  # noqa: E402
from shared.mcp_client import call_tool, mcp_session  # noqa: E402
from shared.step_narration import narrate_tool_result  # noqa: E402
from triaging_agent.card import (  # noqa: E402
    build_a2a_agent_card,
    build_registration_payload,
)
from triaging_agent.projection import (  # noqa: E402
    build_parts_inventory,
    narrate_phase_c,
    narrate_phase_d_rca,
    narrate_phase_d_remed,
    narrate_phase_e,
    project_rca_result,
    project_remediation_result,
    project_resolution,
    project_triage_evidence,
)

# A2A-T plumbing (lives in TMF/A2A-T/src/python, imported via card.py side-effect)
from a2a_telecom.extension import (  # noqa: E402
    TASK_T_NL_URI,
    parse_extension_metadata,
    set_extension_metadata,
)
from a2a_telecom.task_t import (  # noqa: E402
    InteractionMode,
    TelecomTask,
    TelecomTaskType,
    deserialize_telecom_task,
    serialize_telecom_task,
    validate_telecom_task,
)


# ---------------------------------------------------------------------------
# Configuration (mirrors proxy_flow/agent.py:43-72)
# ---------------------------------------------------------------------------

ADAPTER_URL = os.environ.get(
    "ADAPTER_URL",
    "https://adapter-gcp-936770599855.us-central1.run.app",
)
FABRIC_REGISTRY_URI = (
    "https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1"
)

AGENT_HOST = "0.0.0.0"
AGENT_PORT = int(os.environ.get("AGENT_PORT", "8086"))
AGENT_URL = f"http://{AGENT_HOST}:{AGENT_PORT}"

AGENT_INTERNAL_URL = os.environ.get(
    "AGENT_INTERNAL_URL", f"http://100.88.40.49:{AGENT_PORT}/a2a"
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

MCP_URL = os.environ.get("MCP_SERVER_URL", "http://127.0.0.1:8800/mcp")
RCA_URL = os.environ.get("RCA_AGENT_URL", "http://127.0.0.1:8802")
REMEDIATION_URL = os.environ.get("REMEDIATION_AGENT_URL",
                                  "http://127.0.0.1:8803")

# Hardcoded explainability panel for the Network Triaging Agent. Values
# currently fixed; manager will share the derivation logic later.
EXPLAINABLE_METRICS = {
    "Topology Resolution":      "100%",
    "Telemetry Coverage":       "98%",
    "Alarm Correlation":        "100%",
    "Blast Radius Identified":  "10/10",
}


# Module-level registration state (lifted from proxy_flow/agent.py)
MY_KID: str | None = None
MY_AGENT_ID: str | None = None


# ---------------------------------------------------------------------------
# Helpers ported from proxy_flow/agent.py - keep wire output identical
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    """ISO-8601 UTC timestamp, second precision, with 'Z' suffix."""
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_status_update(
    task_id: str,
    context_id: str,
    state: str,
    text: str | None = None,
    metadata: dict | None = None,
) -> dict:
    """Construct a canonical A2A-T TaskStatusUpdateEvent (a2a.proto:296)."""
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
    print(f"[AGENT]   -> Adapter POST {ADAPTER_URL}/register  ({len(body)} bytes)")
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
        print(f"[AGENT]   Adapter rejected /register: HTTP {e.code} body={err_body}")
        raise RuntimeError(f"adapter HTTP {e.code}: {err_body}") from e
    print(f"[AGENT]   Registered via Adapter  kid={resp_body.get('kid')}  "
          f"agent_id={resp_body.get('agent_id')}")
    return resp_body


def register_with_proxy(kid: str, agent_id: str | None,
                        name: str = "Infosys Network Triaging Agent") -> None:
    payload = {
        "kid": kid,
        "name": name,
        "internal_url": AGENT_INTERNAL_URL,
        "agent_id": agent_id,
    }
    body = json.dumps(payload).encode("utf-8")
    print(f"[AGENT]   -> Proxy POST {PROXY_REGISTER_URL}  kid={kid}  "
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
        print(f"[AGENT]   Registered with Proxy  ({resp.status}) {resp_body}")
    except Exception as exc:
        print(f"[AGENT]   WARNING: proxy registration failed: {exc}")


def deregister_with_adapter(agent_id: str) -> dict:
    url = f"{ADAPTER_URL}/agents/{agent_id}"
    print(f"[AGENT]   -> Adapter DELETE {url}")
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
        print(f"[AGENT]   Adapter rejected DELETE: HTTP {e.code} body={err_body}")
        raise RuntimeError(f"adapter HTTP {e.code}: {err_body}") from e
    try:
        body = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        body = {"raw": raw.decode("utf-8", errors="replace")}
    print(f"[AGENT]   Deregistered via Adapter  agent_id={agent_id}")
    return body


def deregister_with_proxy(kid: str) -> None:
    url = f"{PROXY_AGENTS_URL}/{kid}"
    print(f"[AGENT]   -> Proxy DELETE {url}")
    try:
        req = request.Request(url, method="DELETE")
        with request.urlopen(req, timeout=5) as resp:
            resp_body = resp.read().decode("utf-8", errors="replace")
        print(f"[AGENT]   Proxy DB deregistered ({resp.status}) {resp_body}")
    except Exception as exc:
        print(f"[AGENT]   WARNING: proxy deregister failed: {exc}")


def check_fabric_status(agent_id: str) -> tuple[str, dict | None]:
    url = f"{ADAPTER_URL}/agents/{agent_id}/status"
    try:
        with request.urlopen(url, timeout=10) as resp:
            raw = resp.read()
        body = json.loads(raw) if raw else {}
    except error.HTTPError as e:
        if e.code == 404:
            return "missing", None
        print(f"[AGENT]   WARNING: Fabric status HTTP {e.code}")
        return "unreachable", None
    except Exception as exc:
        print(f"[AGENT]   WARNING: Fabric status check failed: {exc}")
        return "unreachable", None

    status_val = (body.get("status") or body.get("state") or "").lower()
    if status_val in {"active", "registered"}:
        return "active", body
    if status_val in {"inactive", "deactivated", "deleted"}:
        return "inactive", body
    print(f"[AGENT]   NOTE: Fabric returned unrecognised status payload: {body}")
    return "active", body


def _build_status_report() -> dict:
    """Compose the GET /status diagnostic body (matches proxy_flow:440-478)."""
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
    """Auto-register at startup with self-healing reconciliation (lifted from
    proxy_flow/agent.py:760-825). Never fatal - failures are logged and the
    server keeps starting so the operator can hit POST /register manually.
    """
    global MY_KID, MY_AGENT_ID

    lookup = f"{PROXY_LOOKUP_URL}?url={AGENT_INTERNAL_URL}"
    existing: dict | None = None
    try:
        print(f"[AGENT]   bootstrap: GET {lookup}")
        with request.urlopen(lookup, timeout=10) as resp:
            existing = json.loads(resp.read())
        print(f"[AGENT]   bootstrap: proxy returned status="
              f"{existing.get('status')} kid={existing.get('kid')}")
    except error.HTTPError as e:
        if e.code == 404:
            print("[AGENT]   bootstrap: no prior registration found")
        else:
            print(f"[AGENT]   WARNING: lookup failed HTTP {e.code}")
    except Exception as exc:
        print(f"[AGENT]   WARNING: lookup failed: {exc}")

    if existing and existing.get("status") == "ACTIVE":
        proxy_kid = existing.get("kid")
        proxy_agent_id = existing.get("agent_id")
        if proxy_agent_id:
            state, _ = check_fabric_status(proxy_agent_id)
            print(f"[AGENT]   bootstrap: Fabric status for "
                  f"agent_id={proxy_agent_id} -> {state}")
            if state in ("active", "unreachable"):
                MY_KID = proxy_kid
                MY_AGENT_ID = proxy_agent_id
                reason = ("Fabric agrees" if state == "active"
                          else "Fabric unreachable, trusting DB")
                print(f"[AGENT]   bootstrap: reusing kid={MY_KID} ({reason})")
                return
            print(f"[AGENT]   bootstrap: DB row stale (Fabric={state}); "
                  f"soft-deleting and re-registering")
            deregister_with_proxy(proxy_kid)
        else:
            MY_KID = proxy_kid
            print(f"[AGENT]   bootstrap: reusing kid={MY_KID} "
                  f"(no agent_id stored)")
            return

    print("[AGENT]   bootstrap: registering with Fabric via Adapter")
    try:
        body = register_with_adapter()
    except Exception as exc:
        print(f"[AGENT]   ERROR: Fabric registration failed: {exc}")
        return
    MY_KID = body.get("kid")
    MY_AGENT_ID = body.get("agent_id")
    if MY_KID:
        register_with_proxy(MY_KID, MY_AGENT_ID)


# ---------------------------------------------------------------------------
# Phase helpers - real MCP + sub-agent orchestration
# ---------------------------------------------------------------------------

# System prompt kept identical to the previous standalone version so the
# REASON / OBSERVE / DISPATCH narration is unchanged for the existing demo.
SYSTEM_PROMPT_TRIAGE = """You are the Network Triaging Agent (SUPERVISOR) inside the
Infosys Catalyst Agent Fabric. You diagnose IP/MPLS service degradation faults.

Workflow:
  1. Call resolveNetworkPath to map the affected service / segment hint to a
     concrete IP/MPLS topology path (interfaces + MPLS-TE tunnel + EF class).
  2. Call getInterfaceTelemetry on the suspect interface to pull live gNMI
     counters (Tx util, EF queue depth, drop rate, MPLS-TE load, CPU).
  3. Call getAlarms for the same node + interface to see how many CRITICAL
     alarms are already in the NMS queue and how long they have been
     unactioned.
  4. After ALL three tool calls return, produce a single final text message
     (no more tool calls) that follows this exact structure:

REASON: <one short sentence about what the evidence points at>
OBSERVE: <key telemetry + alarm correlation findings, bullet style ok>
DISPATCH: hand off to RCA Agent with this evidence package.

Use the exact node / interface / tunnel / alarm IDs returned by the tools. Do
not invent any values. Use only the metrics the tools returned."""


async def _phase_c_triage(
    attrs: dict[str, Any],
    env_ctx: dict[str, Any],
    *,
    backbone_hint: str,
    service_id: str,
) -> dict[str, Any]:
    """Run the MCP triage tool chain and return a projected triageEvidence
    payload matching the dummy's Phase C SSE schema."""
    print("\n" + "=" * 78)
    print("  Network Triaging Agent  (Phase C - triage)")
    print("=" * 78, flush=True)

    user_message = (
        f"Investigate A2A-T task `InvestigateServiceDegradation` "
        f"(priority P1_CRITICAL).\n"
        f"affectedServiceId={service_id}\n"
        f"backboneHint={backbone_hint}\n"
        f"kpiBreaches={json.dumps(attrs.get('kpiBreaches', {}))}\n"
        f"correlationId={env_ctx.get('correlationId', '')}\n\n"
        "Run the topology + telemetry + alarms tool chain, then output the "
        "REASON / OBSERVE / DISPATCH summary."
    )
    only = {"resolveNetworkPath", "getInterfaceTelemetry", "getAlarms"}

    async with mcp_session(MCP_URL) as session:
        # Let Claude drive the tool calls (existing standalone-demo behaviour).
        await run_react_loop(
            session,
            system=SYSTEM_PROMPT_TRIAGE,
            user_message=user_message,
            only_tools=only,
        )
        # Pull canonical structured tool outputs directly so the projection
        # layer has a stable schema (the Claude REASON/OBSERVE narration is
        # great for humans but doesn't give us a typed dict to project from).
        topology = await call_tool(
            session, "resolveNetworkPath",
            {"segment": backbone_hint, "service_id": service_id},
        )
        telemetry = await call_tool(
            session, "getInterfaceTelemetry",
            {"node": "PE-CORE-03", "interface": "TenGigE0/0/1"},
        )
        alarms = await call_tool(
            session, "getAlarms",
            {"node": "PE-CORE-03", "interface": "TenGigE0/0/1",
             "severity": "CRITICAL", "window": "last_30m"},
        )

    return project_triage_evidence(
        attrs=attrs, env_ctx=env_ctx,
        topology=topology or {},
        telemetry=telemetry or {},
        alarms_resp=alarms or {},
    )


async def _phase_d_rca(
    triage_evidence: dict[str, Any],
    *,
    correlation_id: str,
    kpi_breaches: dict[str, Any],
) -> dict[str, Any]:
    """Dispatch RCA to the sub-agent and project the response onto the
    dummy's `rcaResult` schema."""
    print("\n" + "-" * 78)
    print("  Network Triaging Agent  ->  RCA Agent")
    print("-" * 78, flush=True)

    rca_payload = {
        "correlationId": correlation_id,
        "node": triage_evidence.get("node", "PE-CORE-03"),
        "interface": triage_evidence.get("interface", "TenGigE0/0/1"),
        "tunnel": triage_evidence.get("mplsTeTunnel", "TUN-BACKBONE-07"),
        "symptom": "queue_congestion",
        "telemetrySummary": {
            "tx_util_pct": triage_evidence.get("txUtilisationPct"),
            "ef_queue_depth_ms": triage_evidence.get("efQueueDepthMs"),
            "drop_rate_pps": triage_evidence.get("outputDropsPps"),
            "mpls_te_load_pct": triage_evidence.get("mplsTeBwUtilisationPct"),
        },
        "kpiBreaches": kpi_breaches,
        "alarmIds": triage_evidence.get("alarms", []),
    }
    async with httpx.AsyncClient(timeout=180) as http:
        r = await http.post(f"{RCA_URL}/rca/analyse", json=rca_payload)
        r.raise_for_status()
        rca_response = r.json()

    projected = project_rca_result(real_rca=rca_response,
                                    triage_evidence=triage_evidence)
    # Carry the explainability panel through the projection so /orchestrate
    # and the SSE phase_summary frame both see it.
    if rca_response.get("explainableMetrics"):
        projected["explainableMetrics"] = rca_response["explainableMetrics"]
    return projected


async def _phase_d_remediation(
    rca_proj: dict[str, Any],
    *,
    correlation_id: str,
    service_id: str,
    sla_profile: str,
) -> dict[str, Any]:
    """Dispatch remediation to the sub-agent and project the response onto
    the dummy's `remediationResult` schema. Also returns the raw response so
    Phase E can build the resolution block from real KPI / capacity data."""
    print("\n" + "-" * 78)
    print("  Network Triaging Agent  ->  Remediation Agent")
    print("-" * 78, flush=True)

    plan = rca_proj.get("remediationPlan", {})
    remediation_payload = {
        "correlationId": correlation_id,
        "playbook": plan.get("playbook", "MPLS-TE-CONGEST-REROUTE v2.3"),
        "targetNode": "PE-CORE-03",
        "tunnel": plan.get("tunnel", "TUN-BACKBONE-07"),
        "alternatePath": plan.get("alternatePath", "BACKBONE-TRK-11 (TenGigE0/1/0)"),
        "authorityRef": plan.get("authorityRef", "CAB-2026-NET-007"),
        "riskScore": rca_proj.get("riskScore", 0.18),
        "serviceId": service_id,
        "slaProfile": sla_profile,
    }
    async with httpx.AsyncClient(timeout=240) as http:
        r = await http.post(f"{REMEDIATION_URL}/remediate/execute",
                            json=remediation_payload)
        r.raise_for_status()
        real_remed = r.json()

    projected = project_remediation_result(real_remed=real_remed,
                                            rca_proj=rca_proj)
    # Attach raw response so the caller can project Phase E resolution too.
    projected["_raw"] = real_remed
    return projected


def _supervisor_gate(rca_proj: dict[str, Any]) -> tuple[bool, str]:
    """Decision gate before dispatching remediation."""
    confidence = rca_proj.get("confidence", 1.0)
    risk = rca_proj.get("riskScore", 0.0)
    if confidence < 0.8 or risk > 0.4:
        return False, ("RCA confidence below threshold or risk too high "
                       f"(confidence={confidence}, risk={risk})")
    return True, ""


# ---------------------------------------------------------------------------
# SSE relay helpers - read sub-agent /stream output and forward events
# ---------------------------------------------------------------------------

async def _stream_sub_agent(
    url: str, payload: dict[str, Any], queue: asyncio.Queue,
) -> None:
    """POST to a sub-agent's /stream endpoint and push each `event: step` JSON
    payload into ``queue``. Pushes ``None`` when the stream closes."""
    try:
        async with httpx.AsyncClient(timeout=600) as client:
            async with client.stream(
                "POST", url, json=payload,
                headers={"Content-Type": "application/json"},
            ) as resp:
                resp.raise_for_status()
                buffer = ""
                async for chunk in resp.aiter_text():
                    buffer += chunk
                    while "\n\n" in buffer:
                        block, buffer = buffer.split("\n\n", 1)
                        event_type, data = _parse_sse_block(block)
                        if data is not None:
                            await queue.put((event_type, data))
    except Exception as exc:
        await queue.put(("error", {"error": str(exc)}))
    finally:
        await queue.put(None)


def _parse_sse_block(block: str) -> tuple[str, dict[str, Any] | None]:
    """Parse a single ``event: <type>\\ndata: <json>`` block."""
    event_type = "message"
    data_lines: list[str] = []
    for line in block.splitlines():
        if line.startswith("event:"):
            event_type = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
    if not data_lines:
        return event_type, None
    try:
        return event_type, json.loads("\n".join(data_lines))
    except json.JSONDecodeError:
        return event_type, None


# ---------------------------------------------------------------------------
# Inbound A2A `message` parsing helpers (shared by /a2a and /a2a/message)
# ---------------------------------------------------------------------------

def _extract_attrs_env(parts: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Pull Task-T attributes + environmental context out of message parts."""
    attrs: dict[str, Any] = {}
    env_ctx: dict[str, Any] = {}
    for part in parts:
        task_data = parse_extension_metadata(part, TASK_T_NL_URI)
        if not task_data:
            continue
        try:
            task = deserialize_telecom_task(task_data)
            validate_telecom_task(task)
        except Exception:
            continue
        if task.target_object and task.target_object.attributes:
            attrs.update(task.target_object.attributes)
        if task.environmental_info and task.environmental_info.additional_context:
            env_ctx.update(task.environmental_info.additional_context)
        break  # first Task-T part wins, matching the dummy
    return attrs, env_ctx


# ---------------------------------------------------------------------------
# FastAPI app + endpoints
# ---------------------------------------------------------------------------

app = FastAPI(title="Network Triaging Agent (A2A-T)")


# --- proxy_flow surface ---------------------------------------------------

@app.post("/register")
async def http_register() -> dict:
    """Idempotent self-registration. Matches proxy_flow/agent.py:483-507."""
    global MY_KID, MY_AGENT_ID
    if MY_KID and MY_AGENT_ID:
        state, _ = await asyncio.to_thread(check_fabric_status, MY_AGENT_ID)
        if state == "active":
            return {"status": "already_registered",
                    "kid": MY_KID, "agent_id": MY_AGENT_ID}
        print(f"[AGENT]   /register: in-memory kid present but Fabric "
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
    """Delete from Fabric + soft-delete proxy DB. Matches proxy_flow:509-523."""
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


@app.get("/openapi.yaml")
async def openapi_yaml() -> Response:
    spec_path = Path(__file__).parent / "openapi-agent.yaml"
    if not spec_path.exists():
        return Response(
            status_code=404,
            content=json.dumps({"error": "openapi spec not found"}),
            media_type="application/json",
        )
    return Response(
        content=spec_path.read_bytes(),
        media_type="application/yaml; charset=utf-8",
    )


@app.post("/a2a")
async def http_a2a(req: Request) -> StreamingResponse:
    """Receive delegated task, stream A2A-T TaskStatusUpdateEvent SSE frames.

    Wire format matches proxy_flow/agent.py:607-754 - 5 frames over a single
    open TCP connection, terminating with TASK_STATE_COMPLETED."""
    body = await req.json()
    # Adapter/proxy forwards body verbatim. JSON-RPC senders nest under params.
    msg = body.get("message") or body.get("params", {}).get("message", {})
    parts = msg.get("parts", [])
    original_msg_id = msg.get("messageId", "")

    attrs, env_ctx = _extract_attrs_env(parts)
    backbone_hint = (
        env_ctx.get("backboneHint")
        or attrs.get("backboneHint")
        or "BACKBONE-TRK-07-segment"
    )
    correlation_id = (
        env_ctx.get("correlationId")
        or attrs.get("correlationId")
        or "COMPL-2026-04871"
    )
    service_id = attrs.get("affectedServiceId", "BIP-VIDEO-001")
    sla_profile = attrs.get("slaProfile", "SLA-BIP-VIDEO-PLAT")
    kpi_breaches = attrs.get("kpiBreaches", {})

    task_id = f"task-{uuid.uuid4().hex[:8]}"
    context_id = (
        msg.get("context_id") or msg.get("contextId")
        or f"ctx-{uuid.uuid4().hex[:8]}"
    )

    def _frame(state: str, *, text: str, metadata: dict[str, Any]) -> bytes:
        return _sse_chunk("status-update", _build_status_update(
            task_id, context_id, state, text=text, metadata=metadata,
        ))

    async def event_stream():
        # Frame 1 - SUBMITTED -----------------------------------------------
        yield _frame("TASK_STATE_SUBMITTED",
                     text="Task acknowledged",
                     metadata={"in_reply_to": original_msg_id})
        print(f"[AGENT]   -> stream  SUBMITTED  task={task_id}")

        # ------- Phase C - per-tool frames from the supervisor's MCP run --
        c_queue: asyncio.Queue = asyncio.Queue()
        topology_tool_result: dict[str, Any] = {}
        telemetry_tool_result: dict[str, Any] = {}
        alarms_tool_result: dict[str, Any] = {}

        async def c_on_event(evt: dict[str, Any]) -> None:
            if evt["kind"] == "text":
                text = (evt.get("text") or "").strip()
                if len(text) < 10:
                    return
                await c_queue.put({"kind": "text", "text": text})
            elif evt["kind"] == "tool_result":
                await c_queue.put(evt)

        async def c_runner() -> None:
            nonlocal topology_tool_result, telemetry_tool_result, alarms_tool_result
            try:
                async with mcp_session(MCP_URL) as session:
                    await run_react_loop(
                        session,
                        system=SYSTEM_PROMPT_TRIAGE,
                        user_message=(
                            f"Investigate A2A-T task `InvestigateServiceDegradation` "
                            f"(priority P1_CRITICAL).\n"
                            f"affectedServiceId={service_id}\n"
                            f"backboneHint={backbone_hint}\n"
                            f"kpiBreaches={json.dumps(kpi_breaches)}\n"
                            f"correlationId={correlation_id}\n\n"
                            "Run the topology + telemetry + alarms tool chain, "
                            "then output the REASON / OBSERVE / DISPATCH summary."
                        ),
                        only_tools={"resolveNetworkPath", "getInterfaceTelemetry",
                                    "getAlarms"},
                        on_event=c_on_event,
                    )
                    # Pull canonical structured tool outputs so the projection
                    # layer has a stable schema regardless of what Claude did.
                    topology_tool_result = await call_tool(
                        session, "resolveNetworkPath",
                        {"segment": backbone_hint, "service_id": service_id},
                    ) or {}
                    telemetry_tool_result = await call_tool(
                        session, "getInterfaceTelemetry",
                        {"node": "PE-CORE-03", "interface": "TenGigE0/0/1"},
                    ) or {}
                    alarms_tool_result = await call_tool(
                        session, "getAlarms",
                        {"node": "PE-CORE-03", "interface": "TenGigE0/0/1",
                         "severity": "CRITICAL", "window": "last_30m"},
                    ) or {}
            except Exception as exc:
                await c_queue.put({"kind": "tool_result", "name": "__error__",
                                    "result": {"error": str(exc)}})
            finally:
                await c_queue.put(None)

        c_task = asyncio.create_task(c_runner())
        c_failed = False
        seen_steps: set[str] = set()
        while True:
            evt = await c_queue.get()
            if evt is None:
                break
            if evt.get("kind") == "text":
                # Claude REASON/OBSERVE/DISPATCH narration
                yield _frame("TASK_STATE_WORKING",
                             text=evt["text"],
                             metadata={"phase": "C_NETWORK_TRIAGING",
                                       "step": "agent_narration",
                                       "subAgent": "supervisor"})
                print("[AGENT]   -> stream  WORKING  C/agent_narration")
                continue
            if evt.get("name") == "__error__":
                c_failed = True
                yield _frame("TASK_STATE_FAILED",
                             text=f"Phase C triage failed: "
                                  f"{evt['result'].get('error','?')}",
                             metadata={"phase": "C_NETWORK_TRIAGING",
                                       "phaseStatus": "FAILED"})
                break
            step, narration = narrate_tool_result(evt["name"], evt["result"])
            if step in seen_steps:
                continue  # de-dup: Claude may call the same tool twice
            seen_steps.add(step)
            yield _frame("TASK_STATE_WORKING",
                         text=narration,
                         metadata={"phase": "C_NETWORK_TRIAGING",
                                   "step": step,
                                   "stepStatus": "COMPLETED",
                                   "stepResult": evt["result"],
                                   "subAgent": "supervisor",
                                   "toolName": evt["name"]})
            print(f"[AGENT]   -> stream  WORKING  C/{step}")
        await c_task
        if c_failed:
            return

        triage_evidence = project_triage_evidence(
            attrs=attrs, env_ctx=env_ctx,
            topology=topology_tool_result,
            telemetry=telemetry_tool_result,
            alarms_resp=alarms_tool_result,
        )
        yield _frame("TASK_STATE_WORKING",
                     text=narrate_phase_c(triage_evidence),
                     metadata={"phase": "C_NETWORK_TRIAGING",
                               "step": "phase_summary",
                               "phaseStatus": "COMPLETED",
                               "nextPhase": "D_RCA",
                               "triageEvidence": triage_evidence,
                               "explainableMetrics": EXPLAINABLE_METRICS,
                               "subAgent": "supervisor"})
        print("[AGENT]   -> stream  WORKING  C/phase_summary")

        # ------- Phase D RCA - relay each step from rca_agent /stream -----
        rca_proj: dict[str, Any] | None = None
        rca_payload = {
            "correlationId": correlation_id,
            "node": triage_evidence.get("node", "PE-CORE-03"),
            "interface": triage_evidence.get("interface", "TenGigE0/0/1"),
            "tunnel": triage_evidence.get("mplsTeTunnel", "TUN-BACKBONE-07"),
            "symptom": "queue_congestion",
            "telemetrySummary": {
                "tx_util_pct":       triage_evidence.get("txUtilisationPct"),
                "ef_queue_depth_ms": triage_evidence.get("efQueueDepthMs"),
                "drop_rate_pps":     triage_evidence.get("outputDropsPps"),
                "mpls_te_load_pct":  triage_evidence.get("mplsTeBwUtilisationPct"),
            },
            "kpiBreaches": kpi_breaches,
            "alarmIds": triage_evidence.get("alarms", []),
        }

        rca_queue: asyncio.Queue = asyncio.Queue()
        rca_task = asyncio.create_task(_stream_sub_agent(
            f"{RCA_URL}/rca/analyse/stream", rca_payload, rca_queue))

        while True:
            item = await rca_queue.get()
            if item is None:
                break
            event_type, data = item
            if event_type == "error":
                yield _frame("TASK_STATE_FAILED",
                             text=f"Phase D RCA failed: "
                                  f"{data.get('error','?')}",
                             metadata={"phase": "D_RCA",
                                       "phaseStatus": "FAILED"})
                await rca_task
                return
            if data.get("step") == "phase_summary":
                real_rca = data.get("rcaResult", {})
                rca_proj = project_rca_result(real_rca=real_rca,
                                               triage_evidence=triage_evidence)
                yield _frame("TASK_STATE_WORKING",
                             text=narrate_phase_d_rca(rca_proj),
                             metadata={"phase": "D_RCA",
                                       "step": "phase_summary",
                                       "phaseStatus": "COMPLETED",
                                       "nextPhase": "D_REMEDIATION",
                                       "rcaResult": rca_proj,
                                       "explainableMetrics":
                                           real_rca.get("explainableMetrics"),
                                       "subAgent": "rca"})
                print("[AGENT]   -> stream  WORKING  D_RCA/phase_summary")
            elif data.get("step") == "phase_failed":
                yield _frame("TASK_STATE_FAILED",
                             text=f"RCA agent failed: "
                                  f"{data.get('error','?')}",
                             metadata={"phase": "D_RCA",
                                       "phaseStatus": "FAILED"})
                await rca_task
                return
            else:
                yield _frame("TASK_STATE_WORKING",
                             text=data.get("narration", ""),
                             metadata={"phase": "D_RCA",
                                       "step": data.get("step", "?"),
                                       "stepStatus": "COMPLETED",
                                       "stepResult": data.get("stepResult"),
                                       "subAgent": "rca",
                                       "toolName": data.get("toolName")})
                print(f"[AGENT]   -> stream  WORKING  D_RCA/"
                      f"{data.get('step')}")
        await rca_task

        if rca_proj is None:
            yield _frame("TASK_STATE_FAILED",
                         text="RCA agent did not emit a phase_summary",
                         metadata={"phase": "D_RCA", "phaseStatus": "FAILED"})
            return

        # Supervisor decision gate ------------------------------------------
        proceed, reason = _supervisor_gate(rca_proj)
        if not proceed:
            yield _frame("TASK_STATE_FAILED",
                         text=f"Escalated for human review: {reason}",
                         metadata={"phase": "D_REMEDIATION",
                                   "phaseStatus": "ESCALATED",
                                   "reason": reason,
                                   "rcaResult": rca_proj})
            return

        # ------- Phase D Remediation - relay each step --------------------
        plan = rca_proj.get("remediationPlan", {})
        remediation_payload = {
            "correlationId": correlation_id,
            "playbook": plan.get("playbook", "MPLS-TE-CONGEST-REROUTE v2.3"),
            "targetNode": "PE-CORE-03",
            "tunnel": plan.get("tunnel", "TUN-BACKBONE-07"),
            "alternatePath": plan.get("alternatePath",
                                       "BACKBONE-TRK-11 (TenGigE0/1/0)"),
            "authorityRef": plan.get("authorityRef", "CAB-2026-NET-007"),
            "riskScore": rca_proj.get("riskScore", 0.18),
            "serviceId": service_id,
            "slaProfile": sla_profile,
        }
        rem_queue: asyncio.Queue = asyncio.Queue()
        rem_task = asyncio.create_task(_stream_sub_agent(
            f"{REMEDIATION_URL}/remediate/execute/stream",
            remediation_payload, rem_queue))

        remed_proj: dict[str, Any] | None = None
        raw_remed: dict[str, Any] = {}
        while True:
            item = await rem_queue.get()
            if item is None:
                break
            event_type, data = item
            if event_type == "error":
                yield _frame("TASK_STATE_FAILED",
                             text=f"Phase D remediation failed: "
                                  f"{data.get('error','?')}",
                             metadata={"phase": "D_REMEDIATION",
                                       "phaseStatus": "FAILED"})
                await rem_task
                return
            if data.get("step") == "phase_summary":
                raw_remed = data.get("remediationResult", {})
                remed_proj = project_remediation_result(
                    real_remed=raw_remed, rca_proj=rca_proj)
                yield _frame("TASK_STATE_WORKING",
                             text=narrate_phase_d_remed(remed_proj),
                             metadata={"phase": "D_REMEDIATION",
                                       "step": "phase_summary",
                                       "phaseStatus": "EXECUTED",
                                       "nextPhase": "E_KPI_VALIDATION",
                                       "remediationResult": remed_proj,
                                       "explainableMetrics":
                                           raw_remed.get("explainableMetrics"),
                                       "subAgent": "remediation"})
                print("[AGENT]   -> stream  WORKING  D_REM/phase_summary")
            elif data.get("step") == "phase_failed":
                yield _frame("TASK_STATE_FAILED",
                             text=f"Remediation agent failed: "
                                  f"{data.get('error','?')}",
                             metadata={"phase": "D_REMEDIATION",
                                       "phaseStatus": "FAILED"})
                await rem_task
                return
            else:
                yield _frame("TASK_STATE_WORKING",
                             text=data.get("narration", ""),
                             metadata={"phase": "D_REMEDIATION",
                                       "step": data.get("step", "?"),
                                       "stepStatus": "COMPLETED",
                                       "stepResult": data.get("stepResult"),
                                       "subAgent": "remediation",
                                       "toolName": data.get("toolName")})
                print(f"[AGENT]   -> stream  WORKING  D_REM/"
                      f"{data.get('step')}")
        await rem_task

        if remed_proj is None:
            yield _frame("TASK_STATE_FAILED",
                         text="Remediation agent did not emit a phase_summary",
                         metadata={"phase": "D_REMEDIATION",
                                   "phaseStatus": "FAILED"})
            return

        # ------- Phase E - terminal frame ----------------------------------
        resolution = project_resolution(real_remed=raw_remed, rca_proj=rca_proj)
        yield _frame("TASK_STATE_COMPLETED",
                     text=narrate_phase_e(resolution),
                     metadata={"phase": "E_CLOSURE",
                               "phaseStatus": "COMPLETED",
                               "correlationId": correlation_id,
                               "resolution": resolution,
                               "evidence": build_parts_inventory(parts)})
        print(f"[AGENT]   -> stream  COMPLETED  task={task_id}")

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "close",
            "X-Accel-Buffering": "no",
        },
    )


# --- Standalone-demo surface (kept for run_demo.py) -----------------------

@app.get("/healthz")
def health() -> dict:
    return {"status": "ok"}


@app.get("/.well-known/agent.json")
def agent_card() -> dict:
    return build_a2a_agent_card()


class A2ARequest(BaseModel):
    message: dict[str, Any]


async def _orchestrate(task_payload: dict[str, Any]) -> dict[str, Any]:
    """One-shot orchestration used by /a2a/message and /orchestrate."""
    correlation_id = task_payload.get("correlationId", "COMPL-2026-04871")
    service_id = task_payload.get("affectedServiceId", "BIP-VIDEO-001")
    backbone_hint = task_payload.get("backboneHint", "BACKBONE-TRK-07-segment")
    sla_profile = task_payload.get("slaProfile", "SLA-BIP-VIDEO-PLAT")
    kpi_breaches = task_payload.get("kpiBreaches", {})

    triage_evidence = await _phase_c_triage(
        task_payload, {"correlationId": correlation_id,
                       "backboneHint": backbone_hint},
        backbone_hint=backbone_hint, service_id=service_id,
    )
    rca_proj = await _phase_d_rca(
        triage_evidence,
        correlation_id=correlation_id, kpi_breaches=kpi_breaches,
    )
    proceed, reason = _supervisor_gate(rca_proj)
    if not proceed:
        return {
            "status": "ESCALATED_FOR_HUMAN_REVIEW",
            "reason": reason,
            "triageEvidence": triage_evidence,
            "rcaResult": rca_proj,
            "correlationId": correlation_id,
        }
    remed_proj = await _phase_d_remediation(
        rca_proj,
        correlation_id=correlation_id,
        service_id=service_id, sla_profile=sla_profile,
    )
    raw_remed = remed_proj.pop("_raw", {})
    resolution = project_resolution(real_remed=raw_remed, rca_proj=rca_proj)
    return {
        "status": resolution.get("status", "RESOLVED"),
        "correlationId": correlation_id,
        "triageEvidence": triage_evidence,
        "rcaResult": rca_proj,
        "remediationResult": remed_proj,
        "resolution": resolution,
        "explainableMetrics": {
            "triaging":    EXPLAINABLE_METRICS,
            "rca":         (rca_proj or {}).get("explainableMetrics"),
            "remediation": raw_remed.get("explainableMetrics"),
        },
    }


@app.post("/a2a/message")
async def a2a_message(req: A2ARequest) -> dict:
    parts = req.message.get("parts", [])
    if not parts:
        return {"error": "no parts in message"}

    attrs, env_ctx = _extract_attrs_env(parts)
    payload: dict[str, Any] = dict(attrs)
    payload.setdefault("correlationId", env_ctx.get("correlationId"))
    payload.setdefault("backboneHint", env_ctx.get("backboneHint"))

    summary = await _orchestrate(payload)

    response_task = TelecomTask(
        task_description=(
            f"Service degradation investigation complete. "
            f"status={summary['status']}. "
            f"rootCauseCode={summary.get('rcaResult', {}).get('rootCauseCode', 'unknown')}. "
            f"remediationApplied={summary.get('resolution', {}).get('remediationApplied', 'none')}."
        ),
        target_type=TelecomTaskType.FAULT_MANAGEMENT,
        interaction_mode=InteractionMode.NATURAL_LANGUAGE,
    )
    part: dict[str, Any] = {"text": "Investigation complete - see metadata."}
    set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(response_task))
    part.setdefault("metadata", {})["x-investigation-summary"] = summary
    return {"message": {"role": "agent", "parts": [part]}}


@app.post("/orchestrate")
async def orchestrate_plain(payload: dict[str, Any]) -> dict:
    return await _orchestrate(payload)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    import uvicorn
    print(f"[triaging_agent] MCP={MCP_URL}  RCA={RCA_URL}  "
          f"REMEDIATION={REMEDIATION_URL}", flush=True)
    print(f"[triaging_agent] ADAPTER={ADAPTER_URL}", flush=True)
    print(f"[triaging_agent] AGENT_INTERNAL_URL={AGENT_INTERNAL_URL}", flush=True)
    try:
        bootstrap_registration()
    except Exception as exc:
        print(f"[triaging_agent] bootstrap_registration FAILED (non-fatal): "
              f"{exc}", flush=True)
    uvicorn.run(app, host=AGENT_HOST, port=AGENT_PORT)


if __name__ == "__main__":
    main()
