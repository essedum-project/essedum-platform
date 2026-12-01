"""Network Triaging Agent - A2A-T compatible supervisor.

Two HTTP surfaces are exposed by the same FastAPI app on port AGENT_PORT
(default 8086 - same as the dummy supervisor it replaces in proxy_flow):

  Registration / lifecycle surface (matches proxy_flow/agent.py):
    POST /register      idempotent (re-)register via Adapter
    POST /deregister    delete from Fabric + proxy DB
    GET  /status        diagnostic: kid / agent_id / proxy_db / fabric / in_sync
    GET  /openapi.yaml  agent worker OpenAPI 3.0 spec

  A2A surface (both stream SSE TaskStatusUpdateEvent frames via the same flow:
  Phase C triage -> Phase F existing-execution relay / supervisor trigger):
    POST /a2a           receive a delegated task; SSE stream
    POST /a2a/message   A2A message entry point; SSE stream

  Diagnostic surface:
    GET  /healthz
    GET  /.well-known/agent.json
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

from shared.llm_runner import run_react_loop, summarize  # noqa: E402
from shared.mcp_client import call_tool, mcp_session  # noqa: E402
from shared.step_narration import narrate_tool_result  # noqa: E402
from triaging_agent.card import (  # noqa: E402
    build_a2a_agent_card,
    build_registration_payload,
)
from triaging_agent.projection import (  # noqa: E402
    build_parts_inventory,
    build_summary_source,
    narrate_conversation_item,
    narrate_existing_execution,
    narrate_phase_c,
    project_triage_evidence,
)

# A2A-T plumbing (lives in TMF/A2A-T/src/python, imported via card.py side-effect)
from a2a_telecom.extension import (  # noqa: E402
    TASK_T_NL_URI,
    parse_extension_metadata,
)
from a2a_telecom.task_t import (  # noqa: E402
    deserialize_telecom_task,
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
AGENT_PORT = int(os.environ.get("AGENT_PORT", "8076"))
AGENT_URL = f"http://{AGENT_HOST}:{AGENT_PORT}"

AGENT_INTERNAL_URL = os.environ.get(
    "AGENT_INTERNAL_URL", f"http://100.88.40.47:{AGENT_PORT}/a2a"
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

# Existing-execution lookup: when a complaint arrives we check whether our own
# autonomous system (the TMF supervisor) has already detected this issue, and if
# so relay that execution's conversation log instead of re-running RCA/remediation.
# If nothing is running, we instead trigger the TMF supervisor to troubleshoot.
SUPERVISOR_AGENT_NAME = os.environ.get("SUPERVISOR_AGENT_NAME",
                                       "tmf-supervisor-agent")
OBSERVABILITY_API_URL = os.environ.get("OBSERVABILITY_API_URL",
                                       "http://127.0.0.1:8000")

# Master switch: when true, the agent auto-invokes the TMF supervisor if no
# active investigation is found (or its status is not as expected). When false,
# it just reports "no active investigation" and stops without triggering.
TRIGGER_SUPERVISOR = os.environ.get("TRIGGER_SUPERVISOR", "false").strip().lower() \
    in ("1", "true", "yes", "on")

# Gateway invoke endpoint used to trigger the TMF supervisor (mirrors the
# fire-and-forget call status_service makes when a site goes red).
GATEWAY_INVOKE_URL = os.environ.get(
    "GATEWAY_INVOKE_URL", "http://100.88.3.70:4000/agents/invoke/stream")
INVOKE_LLM_PROVIDER = os.environ.get("INVOKE_LLM_PROVIDER", "azure_openai")
INVOKE_LLM_MODEL = os.environ.get("INVOKE_LLM_MODEL", "gpt-4")
# Initial existing-execution lookup is retried a few times before concluding
# "none found", so a transient empty/error result doesn't trigger a duplicate.
LOOKUP_RETRY_ATTEMPTS = int(os.environ.get("LOOKUP_RETRY_ATTEMPTS", "3"))
LOOKUP_RETRY_INTERVAL_S = float(os.environ.get("LOOKUP_RETRY_INTERVAL_S", "2"))
# After triggering, poll the observability lookup until the new execution appears.
TRIGGER_POLL_INTERVAL_S = float(os.environ.get("TRIGGER_POLL_INTERVAL_S", "5"))
TRIGGER_POLL_MAX_ATTEMPTS = int(os.environ.get("TRIGGER_POLL_MAX_ATTEMPTS", "24"))
# Follow loop: poll the conversation log, streaming new messages, until the
# supervisor execution completes (e.g. through operator approval + remediation).
FOLLOW_POLL_INTERVAL_S = float(os.environ.get("FOLLOW_POLL_INTERVAL_S", "5"))
FOLLOW_MAX_ATTEMPTS = int(os.environ.get("FOLLOW_MAX_ATTEMPTS", "360"))  # ~30 min

# Static incident payload sent to the supervisor (matches status_service's
# _INCIDENT_PAYLOAD - the IP backbone congestion / MPLS-TE reroute scenario).
_SUPERVISOR_INCIDENT_PAYLOAD: dict = {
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
        {"alarmId": "ALM-88412", "severity": "CRITICAL",
         "message": "Tx exceeded 90%"}
    ],
    "kpi_breaches": {
        "latency_ms": 145,
        "jitter_ms": 18,
        "loss_pct": 0.42,
        "mos": 2.1,
        "throughput_mbps": 31,
    },
}

# Strong refs to detached supervisor-trigger tasks so they aren't GC'd mid-run.
_BACKGROUND_TASKS: set[asyncio.Task] = set()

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
# Phase C triage system prompt
# ---------------------------------------------------------------------------

# Drives the REASON / OBSERVE / DISPATCH narration emitted during Phase C.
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


# Drives the LLM summary attached to the terminal completion frame.
SUMMARY_SYSTEM_PROMPT = """You are a network operations assistant. You are given
the conversation log of an automated fault investigation (root-cause analysis and
remediation) for an IP/MPLS service-degradation incident.

Write a concise, operator-facing summary of WHAT WAS FOUND and WHAT WAS DONE.
Use short labelled sections / bullets, for example:
  - Incident: service / node / interface / tunnel affected
  - Root cause: the verdict and confidence
  - Action taken: playbook / reroute / change reference applied
  - KPI recovery: key before -> after values (latency, jitter, loss, MOS, throughput)
  - Outcome: final status (resolved / rolled back / pending operator approval)

Be factual and use ONLY information present in the log - do not invent values. If
remediation has not completed (e.g. the plan is still awaiting operator approval),
say so explicitly and summarise progress up to that point."""


# ---------------------------------------------------------------------------
# Existing-execution lookup + conversation relay helpers
# ---------------------------------------------------------------------------

async def _lookup_latest_execution() -> dict[str, Any]:
    """Ask the MCP server for the latest TMF-supervisor execution + its status."""
    async with mcp_session(MCP_URL) as session:
        info = await call_tool(
            session, "get_latest_execution_id",
            {"agent_name": SUPERVISOR_AGENT_NAME},
        )
    return info or {}


async def _fetch_execution_conversations(execution_id: str) -> list[dict[str, Any]]:
    """Fetch ALL audit-log messages for ``execution_id`` (ascending by time).

    Pages through the Observability API audit-log endpoint (page_size is capped
    at 500 server-side) so we always have the full log - including the trailing
    execution_complete/failed event needed to detect completion."""
    page_size = 500
    items: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=60, verify=False) as http:
        page = 1
        while page <= 50:  # safety cap: 50 * 500 = 25k messages
            params = {
                "execution_id": execution_id,
                "sort_by": "timestamp",
                "sort_order": "asc",
                "page": page,
                "page_size": page_size,
            }
            r = await http.get(f"{OBSERVABILITY_API_URL}/api/v1/audit-log",
                               params=params)
            r.raise_for_status()
            body = r.json()
            # PaginatedResponse exposes rows under "items"; fall back to others.
            batch = (body.get("items") or body.get("data")
                     or body.get("hits") or [])
            items.extend(batch)
            if len(batch) < page_size:
                break
            page += 1
    return items


# Audit message_types worth relaying to the caller (mirrors the observability
# UI default); everything else - llm_interaction accounting, internal audit_log
# bookkeeping like "LLM Call"/"Operation"/"Executing" - is dropped as noise.
_DISPLAY_MESSAGE_TYPES = {"conversation_message", "intermediate_message"}


def _msg_key(item: dict[str, Any]) -> str:
    """Stable de-dup key for an audit item across repeated polls."""
    return item.get("event_id") or f"{item.get('timestamp')}|{item.get('description')}"


def _is_displayable(item: dict[str, Any]) -> bool:
    """Keep meaningful conversation / intermediate messages, drop bookkeeping."""
    return item.get("message_type") in _DISPLAY_MESSAGE_TYPES


def _supervisor_status_from_items(items: list[dict[str, Any]]) -> str:
    """Derive the SUPERVISOR execution's status from its audit items.

    Sub-agent (RCA / planning) executions share the orchestrator's execution_id,
    so only count execution_complete / execution_failed that belong to the
    supervisor itself (matched by agent_id or by the description text). This is
    why a finished RCA sub-agent must NOT make the whole execution look done.

    Fallback: the gateway logs the overall execution completion as
    event_type="completed" (not as an audit action from the supervisor agent).
    We also treat the remediation agent completing as a strong signal that the
    full workflow is done (remediation is always the final step)."""
    completed = failed = approval = remediation_done = False
    for it in items:
        action = it.get("action_type")
        event_type = it.get("event_type") or ""
        desc = it.get("description") or ""
        agent = it.get("agent_id") or it.get("agent_name") or ""
        is_self = agent == SUPERVISOR_AGENT_NAME or SUPERVISOR_AGENT_NAME in desc
        if action == "execution_failed" and is_self:
            failed = True
        elif action == "execution_complete" and is_self:
            completed = True
        elif action == "plan_approval_required":
            approval = True
        # Gateway-level completion marker (event_type="completed" with no specific agent)
        elif event_type == "completed" and not agent:
            completed = True
        # Remediation agent completing = the full workflow is done
        # (it is always the last sub-agent in the TMF supervisor workflow)
        elif action == "execution_complete" and "remediation" in agent.lower():
            remediation_done = True
    if failed:
        return "failed"
    if completed or remediation_done:
        return "completed"
    if approval:
        return "awaiting_approval"
    return "running"


async def _trigger_supervisor() -> None:
    """Trigger the TMF supervisor via the gateway invoke/stream endpoint.

    Mirrors status_service's fire-and-forget trigger: hold the SSE stream open
    (no read timeout) and drain it so the gateway runs the workflow until it
    reaches its first pause (HITL approval). Errors are swallowed - this runs
    detached as a background task."""
    payload = {
        "agent_id": SUPERVISOR_AGENT_NAME,
        "message": json.dumps(_SUPERVISOR_INCIDENT_PAYLOAD),
        "streaming": True,
        "llm_provider": INVOKE_LLM_PROVIDER,
        "llm_model": INVOKE_LLM_MODEL,
    }
    timeout = httpx.Timeout(connect=10.0, read=None, write=10.0, pool=10.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, verify=False) as client:
            async with client.stream("POST", GATEWAY_INVOKE_URL,
                                     json=payload) as resp:
                print(f"[AGENT]   triggered supervisor via {GATEWAY_INVOKE_URL} "
                      f"(HTTP {resp.status_code})")
                async for _line in resp.aiter_lines():
                    pass
    except Exception as exc:  # noqa: BLE001 - detached; never surface
        print(f"[AGENT]   supervisor trigger stream ended: {exc}")


def _spawn_supervisor_trigger() -> None:
    """Schedule the supervisor trigger as a detached background task."""
    task = asyncio.create_task(_trigger_supervisor())
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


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


def _run_a2a_stream(body: dict[str, Any]) -> StreamingResponse:
    """Build the A2A-T TaskStatusUpdateEvent SSE stream for an inbound message.

    Shared by POST /a2a and POST /a2a/message - both stream the Phase C triage
    plus Phase F (existing-execution relay / supervisor trigger) flow over a
    single open TCP connection, terminating with TASK_STATE_COMPLETED."""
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

        # ------- Phase F - existing-execution lookup ----------------------
        # Check whether the autonomous TMF supervisor has already detected and
        # is handling this issue. Retry a few times before concluding "none
        # found": a single transient empty/error result must not cause a
        # wasteful duplicate trigger when an execution actually exists.
        exec_info = {"found": False}
        for _attempt in range(LOOKUP_RETRY_ATTEMPTS):
            try:
                exec_info = await _lookup_latest_execution()
            except Exception as exc:  # noqa: BLE001 - never fatal
                exec_info = {"found": False, "error": str(exc)}
                print(f"[AGENT]   existing-execution lookup failed: {exc}")
            if exec_info.get("found") and exec_info.get("execution_id"):
                break
            if _attempt < LOOKUP_RETRY_ATTEMPTS - 1:
                await asyncio.sleep(LOOKUP_RETRY_INTERVAL_S)

        exec_id = exec_info.get("execution_id")
        status = exec_info.get("status")
        # Trigger a fresh investigation ONLY when there is nothing to follow:
        # either no execution exists, or the latest one is already CLOSED
        # (completed / failed). If an execution is found and is not closed -
        # running, awaiting approval, OR status-unknown (e.g. the status query
        # failed) - follow it rather than spawning a duplicate run.
        is_closed = status in ("completed", "failed")
        relay_existing = bool(exec_info.get("found") and exec_id and not is_closed)
        if relay_existing:
            lookup_text = (f"Found an in-flight investigation "
                           f"(execution_id={exec_id}, status={status or 'unknown'}).")
        elif exec_id:
            lookup_text = (f"Latest execution {exec_id} is '{status}' (closed) - "
                           "treating as no active investigation.")
        else:
            lookup_text = "No existing investigation found."
        yield _frame("TASK_STATE_WORKING",
                     text=f"Checked our system for an active investigation: {lookup_text}",
                     metadata={"phase": "F_EXISTING_EXECUTION",
                               "step": "execution_lookup",
                               "stepStatus": "COMPLETED",
                               "relayExisting": relay_existing,
                               "stepResult": exec_info,
                               "subAgent": "supervisor"})
        print(f"[AGENT]   -> stream  WORKING  F/execution_lookup "
              f"found={exec_info.get('found')} status={status} "
              f"relay_existing={relay_existing}")

        triggered = False
        if not relay_existing:
            if not TRIGGER_SUPERVISOR:
                # Auto-trigger disabled - report and stop without invoking.
                yield _frame("TASK_STATE_COMPLETED",
                             text=("No active investigation found and supervisor "
                                   "auto-trigger is disabled "
                                   "(TRIGGER_SUPERVISOR=false); not invoking the "
                                   "TMF supervisor."),
                             metadata={"phase": "F_EXISTING_EXECUTION",
                                       "step": "supervisor_trigger_skipped",
                                       "phaseStatus": "NO_ACTION",
                                       "triggerSupervisor": False,
                                       "executionId": exec_id,
                                       "status": status,
                                       "evidence": build_parts_inventory(parts)})
                print("[AGENT]   -> stream  COMPLETED  F/supervisor_trigger_skipped "
                      "(TRIGGER_SUPERVISOR=false)")
                return

            # No active investigation - trigger the TMF supervisor and wait for a
            # genuinely NEW execution to appear (distinct from any stale/completed
            # run the lookup returned), then follow it.
            stale_exec_id = exec_id
            yield _frame("TASK_STATE_WORKING",
                         text=("No active investigation found. Triggering the "
                               "TMF supervisor to troubleshoot this issue."),
                         metadata={"phase": "F_EXISTING_EXECUTION",
                                   "step": "supervisor_triggered",
                                   "stepStatus": "COMPLETED",
                                   "staleExecutionId": stale_exec_id,
                                   "subAgent": "supervisor"})
            print("[AGENT]   -> stream  WORKING  F/supervisor_triggered "
                  f"(stale={stale_exec_id})")
            _spawn_supervisor_trigger()
            triggered = True

            exec_info = {}
            exec_id = None
            for _attempt in range(TRIGGER_POLL_MAX_ATTEMPTS):
                await asyncio.sleep(TRIGGER_POLL_INTERVAL_S)
                try:
                    exec_info = await _lookup_latest_execution()
                except Exception as exc:  # noqa: BLE001
                    print(f"[AGENT]   poll lookup failed: {exc}")
                    continue
                exec_id = exec_info.get("execution_id")
                # Wait for a genuinely new execution (id differs from the stale one).
                if (exec_info.get("found") and exec_id
                        and exec_id != stale_exec_id):
                    break

            if not (exec_info.get("found") and exec_id
                    and exec_id != stale_exec_id):
                yield _frame("TASK_STATE_FAILED",
                             text=("Triggered the TMF supervisor but no new "
                                   "execution appeared within the wait window."),
                             metadata={"phase": "F_EXISTING_EXECUTION",
                                       "phaseStatus": "FAILED",
                                       "staleExecutionId": stale_exec_id})
                return

        # Report what we found / triggered (e.g. awaiting operator approval).
        yield _frame("TASK_STATE_WORKING",
                     text=narrate_existing_execution(exec_info,
                                                     triggered=triggered),
                     metadata={"phase": "F_EXISTING_EXECUTION",
                               "step": ("supervisor_triggered" if triggered
                                        else "already_detected"),
                               "stepStatus": "COMPLETED",
                               "executionId": exec_id,
                               "status": exec_info.get("status"),
                               "interruptReason": exec_info.get("interrupt_reason"),
                               "triggered": triggered,
                               "subAgent": "supervisor"})
        print(f"[AGENT]   -> stream  WORKING  F/"
              f"{'supervisor_triggered' if triggered else 'already_detected'}")

        # Follow the execution: stream new messages as they appear and keep
        # polling until the SUPERVISOR completes (e.g. operator approves the plan
        # and remediation finishes), so the final messages are streamed too.
        seen: set[str] = set()
        final_status = exec_info.get("status") or "running"
        # Status already conveyed by the report frame above; used to emit a fresh
        # status frame only when the execution transitions to a new state.
        last_emitted_status = exec_info.get("status")
        relayed = 0
        for _attempt in range(FOLLOW_MAX_ATTEMPTS):
            try:
                items = await _fetch_execution_conversations(exec_id)
            except Exception as exc:  # noqa: BLE001
                yield _frame("TASK_STATE_FAILED",
                             text=f"Failed to fetch conversation log for "
                                  f"{exec_id}: {exc}",
                             metadata={"phase": "F_EXISTING_EXECUTION",
                                       "phaseStatus": "FAILED",
                                       "executionId": exec_id})
                return
            new_this_poll = 0
            for item in items:
                key = _msg_key(item)
                if key in seen:
                    continue
                seen.add(key)
                if not _is_displayable(item):
                    continue  # drop bookkeeping noise; keep meaningful messages
                relayed += 1
                new_this_poll += 1
                yield _frame("TASK_STATE_WORKING",
                             text=narrate_conversation_item(item),
                             metadata={"phase": "F_EXISTING_EXECUTION",
                                       "step": "conversation_message",
                                       "stepStatus": "COMPLETED",
                                       "stepResult": item,
                                       "executionId": exec_id,
                                       "subAgent": SUPERVISOR_AGENT_NAME})
            final_status = _supervisor_status_from_items(items)
            # Emit a status frame whenever the execution transitions to a new
            # non-terminal state (e.g. running -> awaiting_approval) so the stored
            # status is updated promptly - not only when first detected or at the
            # terminal frame. Fire once per change to avoid per-poll duplicates.
            if (final_status != last_emitted_status
                    and final_status not in ("completed", "failed")):
                last_emitted_status = final_status
                if final_status == "awaiting_approval":
                    status_text = ("The remediation plan is now awaiting operator "
                                   f"approval (execution_id={exec_id}).")
                else:
                    status_text = (f"Investigation status: {final_status} "
                                   f"(execution_id={exec_id}).")
                yield _frame("TASK_STATE_WORKING",
                             text=status_text,
                             metadata={"phase": "F_EXISTING_EXECUTION",
                                       "step": "status_update",
                                       "stepStatus": "COMPLETED",
                                       "executionId": exec_id,
                                       "status": final_status,
                                       "subAgent": "supervisor"})
                print(f"[AGENT]   -> stream  WORKING  F/status_update "
                      f"status={final_status}")
            if final_status in ("completed", "failed"):
                break
            await asyncio.sleep(FOLLOW_POLL_INTERVAL_S)
            # Keepalive on idle polls.
            # During awaiting_approval the GCP adapter drops bare ": ping\n\n"
            # SSE comments (only forwards event:/data: lines), so Boyle never
            # sees them and times out after ~140s.  Emit a real _frame() instead
            # so the adapter forwards it and Boyle's idle timer resets every poll.
            # For other states a bare ping is fine (gaps are short).
            if new_this_poll == 0:
                if final_status == "awaiting_approval":
                    yield _frame("TASK_STATE_WORKING",
                                 text="Processing, please wait…",
                                 metadata={"phase": "F_EXISTING_EXECUTION",
                                           "step": "keepalive",
                                           "status": "awaiting_approval",
                                           "executionId": exec_id})
                else:
                    yield _frame("TASK_STATE_WORKING",
                                 text="Processing, please wait\u2026",
                                 metadata={"phase": "F_EXISTING_EXECUTION",
                                           "step": "keepalive",
                                           "status": final_status,
                                           "executionId": exec_id})

        terminal_state = ("TASK_STATE_FAILED" if final_status == "failed"
                          else "TASK_STATE_COMPLETED")
        note = ("" if final_status in ("completed", "failed")
                else " (still in progress when the wait window elapsed)")

        # LLM-generated operator summary of what was found + done (root cause,
        # remediation report, KPI recovery). Never let it break the stream - fall
        # back to the plain "Relayed N message(s)" line on any failure.
        # Emit keepalive pings while the LLM call runs so intermediate proxies
        # (ALB, CloudFront) don't drop the idle connection before we yield the
        # final TASK_STATE_COMPLETED frame.
        summary_text = ""
        try:
            source = build_summary_source(items)
            if source:
                summary_task = asyncio.create_task(summarize(
                    system=SUMMARY_SYSTEM_PROMPT,
                    user_message=(
                        f"Incident execution {exec_id} (final status: "
                        f"{final_status}).\n\nConversation log:\n{source}\n\n"
                        "Write the operator summary."),
                ))
                while not summary_task.done():
                    await asyncio.sleep(5)
                    # GCP adapter drops bare ": ping" comments; use a real frame
                    # so Boyle's idle timer resets during the LLM call.
                    yield _frame("TASK_STATE_WORKING",
                                 text="Processing, please wait\u2026",
                                 metadata={"phase": "F_EXISTING_EXECUTION",
                                           "step": "summary_keepalive",
                                           "executionId": exec_id})
                summary_text = summary_task.result()
        except Exception as exc:  # noqa: BLE001
            print(f"[AGENT]   summary generation failed: {exc}")

        fallback_text = (f"Relayed {relayed} message(s) from the "
                         f"{'newly triggered' if triggered else 'existing'} "
                         f"investigation (execution_id={exec_id}, "
                         f"status={final_status}){note}.")
        yield _frame(terminal_state,
                     text=summary_text or fallback_text,
                     metadata={"phase": "F_EXISTING_EXECUTION",
                               "phaseStatus": ("FAILED" if final_status == "failed"
                                               else "COMPLETED"),
                               "executionId": exec_id,
                               "status": final_status,
                               "triggered": triggered,
                               "messagesRelayed": relayed,
                               "summary": summary_text or None,
                               "evidence": build_parts_inventory(parts)})
        print(f"[AGENT]   -> stream  {terminal_state}  task={task_id} "
              f"(relayed {relayed}, status={final_status})")
        return

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "close",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/a2a")
async def http_a2a(req: Request) -> StreamingResponse:
    """Receive a delegated task and stream A2A-T TaskStatusUpdateEvent frames."""
    body = await req.json()
    return _run_a2a_stream(body)


@app.post("/a2a/message")
async def a2a_message(req: Request) -> StreamingResponse:
    """A2A message entry point - streams the same flow as /a2a."""
    body = await req.json()
    return _run_a2a_stream(body)


# --- Diagnostic surface ---------------------------------------------------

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
    print(f"[triaging_agent] MCP={MCP_URL}  "
          f"OBSERVABILITY_API={OBSERVABILITY_API_URL}", flush=True)
    print(f"[triaging_agent] GATEWAY_INVOKE={GATEWAY_INVOKE_URL}  "
          f"SUPERVISOR_AGENT_NAME={SUPERVISOR_AGENT_NAME}", flush=True)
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
