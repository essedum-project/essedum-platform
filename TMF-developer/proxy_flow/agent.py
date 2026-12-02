"""Network Triaging Agent — proxy-flow worker for the HVS2 IP-Backbone-Congestion scenario.

Streams progress as canonical A2A-T TaskStatusUpdateEvents while walking the
HVS2 phases (C network triage -> D RCA -> D remediation -> E closure).

Endpoints:
  POST /register     idempotent self-registration via the Adapter (returns kid).
                     Skips Fabric if proxy DB already has an ACTIVE row and
                     Fabric still agrees.
  POST /deregister   delete from Fabric (via Adapter) and soft-delete from
                     proxy DB. Clears in-memory kid/agent_id.
  GET  /status       diagnostic: returns kid, agent_id, proxy DB status,
                     Fabric status, and in_sync flag.
  POST /a2a          receive delegated task; respond with an SSE stream of
                   TaskStatusUpdateEvent frames (a2a.proto:296) carrying
                   states SUBMITTED -> WORKING (Phase C) -> WORKING (Phase D RCA)
                   -> WORKING (Phase D Remediation) -> COMPLETED (Phase E).

Each SSE frame is shaped as:
  event: status-update
  data:  { task_id, context_id, status: { state, timestamp, message: { ... } }, metadata }

per the spec — state enum is TASK_STATE_* and the terminal frame uses
TASK_STATE_COMPLETED (no separate `final` boolean — terminal-ness lives
in the state value).
"""

import datetime as _dt
import json
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import request, error

sys.path.insert(0, str(Path(r"/home/ubuntu/TMF/A2A-T/src/python")))

from a2a_telecom.task_t import deserialize_telecom_task, validate_telecom_task
from a2a_telecom.extension import TASK_T_NL_URI, parse_extension_metadata


#ADAPTER_URL = "http://100.88.40.47:8500"
ADAPTER_URL = "https://adapter-gcp-936770599855.us-central1.run.app"
FABRIC_REGISTRY_URI = "https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1"

import os as _os

AGENT_HOST = "0.0.0.0"
# NOTE: moved from 8082 -> 8086 because :8082 is now the agent_proxy.
# Override at runtime via env if needed.
AGENT_PORT = int(_os.environ.get("AGENT_PORT", "8086"))
AGENT_URL = f"http://{AGENT_HOST}:{AGENT_PORT}"

# agent_proxy in the AWS VPC. After we register with boyle Fabric and learn
# our kid, we also POST to agent_proxy so it can route /a2a/{kid}/... to us.
# The URL agent_proxy should call back to reach us. Defaults to this host's
# routable address as seen from the proxy. Override with AGENT_INTERNAL_URL
# when the host's own NIC address differs (Docker, NAT, etc.).
AGENT_INTERNAL_URL = _os.environ.get(
    "AGENT_INTERNAL_URL", "http://100.88.40.49:8086/a2a"
)
PROXY_REGISTER_URL = _os.environ.get(
    "PROXY_REGISTER_URL", "http://100.88.40.47:8082/agents/register"
)
PROXY_LOOKUP_URL = _os.environ.get(
    "PROXY_LOOKUP_URL", "http://100.88.40.47:8082/agents/by-url"
)
# DELETE <PROXY_AGENTS_URL>/<kid>  -> soft-delete the proxy DB row
PROXY_AGENTS_URL = _os.environ.get(
    "PROXY_AGENTS_URL", "http://100.88.40.47:8082/agents"
)

MY_KID: str | None = None
MY_AGENT_ID: str | None = None


def _now_iso() -> str:
    """ISO-8601 UTC timestamp, second precision, with 'Z' suffix per spec example."""
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_status_update(
    task_id: str,
    context_id: str,
    state: str,
    text: str | None = None,
    metadata: dict | None = None,
) -> dict:
    """Construct a canonical A2A-T TaskStatusUpdateEvent (a2a.proto:296)."""
    status = {"state": state, "timestamp": _now_iso()}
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


def register_with_adapter() -> dict:
    agent_card = {
        "name": "Infosys Network Triaging Agent",
        "description": (
            "Supervisor agent for IP/MPLS network triaging, root-cause "
            "analysis, and remediation. Receives A2A-T investigation "
            "requests, orchestrates internal RCA and Remediation sub-agents, "
            "and returns resolution responses with KPI recovery evidence."
        ),
        "version": "1.0.0",
        "provider": {
            "organization": "infosys",
            "url": "https://www.infosys.com",
        },
        "skills": [
            {
                "id": "ip-network-triage",
                "name": "IP Network Triage",
                "description": (
                    "Topology traversal, telemetry interrogation, and "
                    "anomaly localisation across IP/MPLS backbone"
                ),
                "tags": ["ip", "mpls", "triage", "fault-management"],
            },
            {
                "id": "rca-remediation",
                "name": "RCA and Remediation",
                "description": (
                    "Multi-stream evidence fusion (KPI anomaly + syslog + "
                    "alarms) with automated MPLS-TE reroute remediation "
                    "under pre-approved playbooks"
                ),
                "tags": ["rca", "remediation", "mpls-te", "netconf"],
            },
        ],
        "supported_interfaces": [{
            "url": "https://35-241-11-120.nip.io/",
            "protocol_binding": "HTTP+JSON",
            "protocol_version": "1.0",
        }],
        "capabilities": {
            "streaming": True,
            "push_notifications": False,
            "extended_agent_card": False,
        },
        "default_input_modes": ["application/json", "text/plain"],
        "default_output_modes": ["application/json", "text/event-stream"],
    }
    payload = {
        "agent_card": agent_card,
        "fabric_profile": {
            "agentKind": "AGENT_KIND_UTILITY_BASED",
            "operationalState": "AGENT_OPERATIONAL_STATE_ACTIVE",
            "functionalScenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
            "deployment": {
                "domain": "NETWORK_DOMAIN_IP",
                "layer": "NETWORK_LAYER_NETWORK",
                "region": "us-central1",
                "scope": "fabric",
                "url": "https://35-241-11-120.nip.io/",
            },
            "goals": [
                {
                    "goalId": "goal-mttr",
                    "description": (
                        "Reduce mean time to repair on IP backbone fault "
                        "scenarios"
                    ),
                    "targetState": (
                        "MTTR <= 30 minutes for IP-congestion class faults"
                    ),
                    "state": "GOAL_STATE_ACTIVE",
                    "priority": 1,
                }
            ],
        },
    }
    _body = json.dumps(payload).encode("utf-8")
    print(f"[AGENT]   -> Adapter POST {ADAPTER_URL}/register  ({len(_body)} bytes) payload:")
    print(json.dumps(payload, indent=2))
    req = request.Request(
        f"{ADAPTER_URL}/register",
        data=_body,
        headers={"Content-Type": "application/json",
                 "A2A-Extensions": FABRIC_REGISTRY_URI},
        method="POST",
    )

    try:
        with request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read())
    except error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        print(f"[AGENT]   Adapter rejected /register: HTTP {e.code} body={err_body}")
        raise RuntimeError(f"adapter HTTP {e.code}: {err_body}") from e
    print(f"[AGENT]   Registered via Adapter  kid={body.get('kid')}  agent_id={body.get('agent_id')}")
    return body


def register_with_proxy(kid: str, agent_id: str | None, name: str = "Infosys Network Triaging Agent") -> None:
    """Tell agent_proxy how to reach us. After this, /a2a/{kid}/... calls
    arriving at agent_proxy will be forwarded to AGENT_INTERNAL_URL.

    Best-effort: if agent_proxy is down we log a warning and continue. The
    static AGENT_REGISTRY fallback in agent_proxy still routes us if our
    kid is in there."""
    payload = {
        "kid": kid,
        "name": name,
        "internal_url": AGENT_INTERNAL_URL,
        "agent_id": agent_id,
    }
    body = json.dumps(payload).encode("utf-8")
    print(f"[AGENT]   -> Proxy POST {PROXY_REGISTER_URL}  kid={kid}  internal_url={AGENT_INTERNAL_URL}")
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
    """Ask the Adapter to forward a DELETE /agents/<id> to Fabric.

    Raises RuntimeError if the Adapter (or upstream Fabric) returns >=400.
    Returns the parsed JSON response body when available, else {}.
    """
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
    print(f"[AGENT]   Deregistered via Adapter  agent_id={agent_id}  body={body}")
    return body


def deregister_with_proxy(kid: str) -> None:
    """Soft-delete the proxy DB row for this kid (best-effort).

    Soft delete -> status='INACTIVE'. The next agent startup will see that
    and re-register cleanly via bootstrap_registration().
    """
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
    """Ask the Adapter (which forwards to Fabric) for this agent's status.

    Returns a tuple (state, body):
      state in {"active", "inactive", "missing", "unreachable"}
      body  = parsed JSON from Fabric, or None on unreachable

    Used by bootstrap and GET /status to detect out-of-band Fabric deletes.
    On any HTTP/network failure we treat it as 'unreachable' (fail-open).
    """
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
    # Fabric responded but we don't recognise the shape; treat as active so
    # we don't trigger spurious re-registration.
    print(f"[AGENT]   NOTE: Fabric returned unrecognised status payload: {body}")
    return "active", body


# ---------------------------------------------------------------------------
# Phase computation (mirrors A2A-T/examples/network_triaging_agent/agent.py)
# ---------------------------------------------------------------------------

def _run_triage(backbone_hint: str, kpi_breaches: dict, correlation_id: str) -> dict:
    """Phase C: NT traverses topology and pulls telemetry."""
    return {
        "backboneHint":          backbone_hint,
        "correlationId":         correlation_id,
        "kpiBreaches":           kpi_breaches,
        "congestedTrunk":        "BACKBONE-TRK-07",
        "interface":             "TenGigE0/0/1",
        "txUtilisationPct":      97.3,
        "rxUtilisationPct":      61,
        "efQueueDepthMs":        62,
        "outputDropsPps":        12400,
        "mplsTeTunnel":          "TUN-BACKBONE-07",
        "mplsTeBwUtilisationPct": 98,
        "alarms": [
            "ALM-2026-88412",
            "ALM-2026-88415",
            "ALM-2026-88421",
            "ALM-2026-88428",
        ],
        "faultHypothesis":       "IP_BACKBONE_TRUNK_CONGESTION",
        "confidence":            0.97,
        "topologyPath": [
            "ACCESS-14", "PE-CORE-03", "BACKBONE-TRK-07", "CORE-01"
        ],
    }


def _run_rca(triage_evidence: dict) -> dict:
    """Phase D RCA: fuse KPI anomaly + syslog + alarms and select playbook."""
    return {
        "congestedTrunk":    triage_evidence["congestedTrunk"],
        "correlationId":     triage_evidence["correlationId"],
        "rootCauseCode":     "TMF-NET-IP-CONGESTION-001",
        "causalChain": [
            {"time": "2026-05-06T08:20:00Z", "event": "Tx utilisation 63%",                                   "type": "BASELINE"},
            {"time": "2026-05-06T08:31:00Z", "event": "Tx crossed 75% threshold (77%)",                       "type": "WARNING"},
            {"time": "2026-05-06T08:52:00Z", "event": "Tx crossed 90% threshold (93%)",                       "type": "CRITICAL"},
            {"time": "2026-05-06T08:53:00Z", "event": "EF queue drops 4,200 pps — video class impacted", "type": "CRITICAL"},
            {"time": "2026-05-06T08:58:00Z", "event": "MPLS-TE tunnel BW reservation exceeded",               "type": "CRITICAL"},
            {"time": "2026-05-06T09:03:00Z", "event": "RSVP-TE auto re-optimisation suppressed — no alternate path", "type": "INFO"},
            {"time": "2026-05-06T09:00:00Z", "event": "Complaint raised by Contoso (latency)",                "type": "COMPLAINT"},
        ],
        "remediationPlan": {
            "playbook":                  "MPLS-TE-CONGEST-REROUTE",
            "operation":                 "applyMPLSTE_Reroute",
            "tunnel":                    "TUN-BACKBONE-07",
            "alternatePath":             "BACKBONE-TRK-11",
            "alternatePathHeadroomPct":  38,
            "preApproved":               True,
        },
    }


def _run_remediation(rca_result: dict) -> dict:
    """Phase D Remediation: stub NETCONF applyMPLSTE_Reroute call."""
    plan = rca_result["remediationPlan"]
    return {
        "correlationId":    rca_result["correlationId"],
        "rootCauseCode":    rca_result["rootCauseCode"],
        "playbook":         plan["playbook"],
        "tunnel":           plan["tunnel"],
        "alternatePath":    plan["alternatePath"],
        "operationId":          "TRK07-REROUTE-20260506-001",
        "previousPath":         rca_result["congestedTrunk"],
        "newPath":              plan["alternatePath"],
        "convergenceSeconds":   90,
        "trk07TxBeforePct":     97.3,
        "trk07TxAfterPct":      31,
        "rollbackGuard":        "automatic_revert_on_kpi_regression",
    }


def _kpi_recovery() -> dict:
    """Phase E: post-remediation KPI snapshot — all 5 SLA metrics PASS."""
    return {
        "latencyMs":      {"value": 12,    "threshold": 80,   "status": "PASS"},
        "jitterMs":       {"value": 1.8,   "threshold": 5,    "status": "PASS"},
        "packetLossPct":  {"value": 0.004, "threshold": 0.05, "status": "PASS"},
        "mos":            {"value": 4.2,   "threshold": 3.5,  "status": "PASS"},
        "throughputMbps": {"value": 47,    "threshold": 40,   "status": "PASS"},
    }


class AgentHandler(BaseHTTPRequestHandler):
    def _read(self) -> dict:
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _reply_json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_sse(self, event_type: str, data: dict) -> None:
        chunk = f"event: {event_type}\ndata: {json.dumps(data)}\n\n".encode("utf-8")
        state = (data.get("status") or {}).get("state", event_type)
        print(f"[AGENT]   -> stream  event: {event_type}  state={state}  ({len(chunk)} bytes) payload:")
        print(json.dumps(data, indent=2))
        self.wfile.write(chunk)
        self.wfile.flush()

    def do_GET(self):
        if self.path == "/openapi.yaml":
            spec_path = Path(__file__).parent / "openapi-agent.yaml"
            try:
                data = spec_path.read_bytes()
            except FileNotFoundError:
                return self._reply_json(404, {"error": "openapi spec not found"})
            self.send_response(200)
            self.send_header("Content-Type", "application/yaml; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/status":
            return self._reply_json(200, self._build_status_report())
        self.send_response(404); self.end_headers()

    def _build_status_report(self) -> dict:
        """Compose a diagnostic snapshot: in-memory state + proxy DB +
        Fabric (best-effort). `in_sync` is True only when all three agree
        that we're ACTIVE (or unanimously absent)."""
        report: dict = {
            "kid": MY_KID,
            "agent_id": MY_AGENT_ID,
            "internal_url": AGENT_INTERNAL_URL,
            "proxy_db": "unknown",
            "fabric": "unknown",
            "in_sync": False,
        }
        # Proxy DB lookup by internal_url.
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

        # Fabric status (only if we have an agent_id to ask about).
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

    def do_POST(self):
        global MY_KID, MY_AGENT_ID

        if self.path == "/register":
            # Idempotent: if we're already registered AND Fabric agrees, skip.
            if MY_KID and MY_AGENT_ID:
                state, _ = check_fabric_status(MY_AGENT_ID)
                if state == "active":
                    return self._reply_json(200, {
                        "status": "already_registered",
                        "kid": MY_KID,
                        "agent_id": MY_AGENT_ID,
                    })
                # Fabric forgot us (missing/inactive) or is unreachable; for
                # 'missing' / 'inactive' we proceed to re-register. For
                # 'unreachable' we still proceed (operator asked us to).
                print(f"[AGENT]   /register: in-memory kid present but Fabric state={state}; re-registering")
            try:
                result = register_with_adapter()
            except Exception as exc:
                return self._reply_json(502, {"error": f"adapter unreachable: {exc}"})
            MY_KID = result.get("kid")
            MY_AGENT_ID = result.get("agent_id")
            # Best-effort: tell agent_proxy how to reach us so /a2a/{kid}/...
            # routes here without any manual config on the proxy side.
            if MY_KID:
                register_with_proxy(MY_KID, MY_AGENT_ID)
            return self._reply_json(200, {"status": "registered", **result})

        if self.path == "/deregister":
            if not MY_AGENT_ID or not MY_KID:
                return self._reply_json(409, {
                    "error": "not currently registered (no in-memory agent_id/kid)",
                })
            try:
                fabric_body = deregister_with_adapter(MY_AGENT_ID)
            except Exception as exc:
                return self._reply_json(502, {"error": f"fabric deregister failed: {exc}"})
            # Soft-delete in proxy DB so the next restart triggers re-registration.
            deregister_with_proxy(MY_KID)
            cleared = {"kid": MY_KID, "agent_id": MY_AGENT_ID, "fabric": fabric_body}
            MY_KID = None
            MY_AGENT_ID = None
            return self._reply_json(200, {"status": "deregistered", **cleared})

        if self.path != "/a2a":
            self.send_response(404); self.end_headers(); return

        body = self._read()
        # Server -> Adapter -> Agent forwards the body verbatim, so a curl
        # to /a2a/{kid}/message:send arrives here as {"message": {...}}.
        # Fall back to params.message for JSON-RPC-style senders.
        msg = body.get("message") or body.get("params", {}).get("message", {})
        parts = msg.get("parts", [])
        original_msg_id = msg.get("messageId", "")

        task = None
        text_parts: list[str] = []
        data_parts: list[object] = []
        raw_parts: list[dict] = []
        url_parts: list[dict] = []

        for idx, part in enumerate(parts):
            task_data = parse_extension_metadata(part, TASK_T_NL_URI)
            if task_data and task is None:
                task = deserialize_telecom_task(task_data)
                validate_telecom_task(task)

            media = part.get("media_type", "")
            if "text" in part:
                text_parts.append(part["text"])
                print(
                    f"[AGENT]            part[{idx}] type=text   "
                    f"media={media or 'text/plain':20s}  value={part['text']!r}"
                )
            elif "data" in part:
                data_parts.append(part["data"])
                preview = json.dumps(part["data"])
                if len(preview) > 120:
                    preview = preview[:117] + "..."
                print(
                    f"[AGENT]            part[{idx}] type=data   "
                    f"media={media or 'application/json':20s}  value={preview}"
                )
            elif "raw" in part:
                raw_parts.append({"filename": part.get("filename"), "size_b64": len(part["raw"])})
                print(
                    f"[AGENT]            part[{idx}] type=raw    "
                    f"media={media:20s}  filename={part.get('filename', '?')}  size_b64={len(part['raw'])}"
                )
            elif "url" in part:
                url_parts.append({"url": part["url"], "filename": part.get("filename")})
                print(
                    f"[AGENT]            part[{idx}] type=url    "
                    f"media={media:20s}  value={part['url']}"
                )
            else:
                print(f"[AGENT]            part[{idx}] type=?  unrecognized part shape")

        # Pull scenario context out of the inbound task (if any), otherwise
        # fall back to the HVS2 demo defaults so the agent still produces a
        # coherent triage stream.
        attrs: dict = {}
        env_ctx: dict = {}
        if task:
            attrs = (task.target_object.attributes or {}) if task.target_object else {}
            env_ctx = (
                (task.environmental_info.additional_context or {})
                if task.environmental_info
                else {}
            )
            priority = task.constraints.priority if task.constraints else "n/a"
            print(
                f"[AGENT]   <- Adapter  DELEGATE  "
                f"desc={task.task_description!r}  type={task.target_type}  priority={priority}"
            )
        else:
            print("[AGENT]   <- Adapter  DELEGATE  (no Task-T metadata)")

        backbone_hint  = env_ctx.get("backboneHint",  "BACKBONE-TRK-07-segment")
        correlation_id = env_ctx.get("correlationId", "COMPL-2026-04871")
        kpi_breaches   = attrs.get("kpiBreaches", {})

        # Allocate identifiers for this task (canonical A2A-T fields)
        task_id    = f"task-{uuid.uuid4().hex[:8]}"
        context_id = msg.get("context_id") or msg.get("contextId") or f"ctx-{uuid.uuid4().hex[:8]}"

        # Begin SSE stream — same connection carries all TaskStatusUpdateEvent frames
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        # 1) SUBMITTED — acknowledge receipt, no work yet
        self._send_sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_SUBMITTED",
            text="Task acknowledged",
            metadata={"in_reply_to": original_msg_id},
        ))
        print(f"[AGENT]   -> stream  TASK_STATE_SUBMITTED  task={task_id}")

        # 2) WORKING — Phase C: Network triaging
        time.sleep(1)
        triage_evidence = _run_triage(backbone_hint, kpi_breaches, correlation_id)
        phase_c_text = (
            f"Phase C network triaging complete. "
            f"{triage_evidence['congestedTrunk']} ({triage_evidence['interface']}) "
            f"identified as congested link: Tx utilisation "
            f"{triage_evidence['txUtilisationPct']}%, EF queue depth "
            f"{triage_evidence['efQueueDepthMs']}ms, output drops "
            f"{triage_evidence['outputDropsPps']:,} pps. MPLS TE tunnel "
            f"{triage_evidence['mplsTeTunnel']} bandwidth reservation exceeded "
            f"({triage_evidence['mplsTeBwUtilisationPct']}% of reserved BW). "
            f"{len(triage_evidence['alarms'])} CRITICAL alarms raised 8 minutes "
            f"before complaint. Fault hypothesis: IP backbone trunk congestion, "
            f"{int(triage_evidence['confidence']*100)}% confidence. Invoking RCA."
        )
        self._send_sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_WORKING",
            text=phase_c_text,
            metadata={
                "phase": "C_NETWORK_TRIAGING",
                "phaseStatus": "COMPLETED",
                "nextPhase": "D_RCA",
                "triageEvidence": triage_evidence,
            },
        ))
        print(f"[AGENT]   -> stream  TASK_STATE_WORKING  Phase C (triage)")

        # 3) WORKING — Phase D RCA: causal chain + remediation plan
        time.sleep(1)
        rca_result = _run_rca(triage_evidence)
        plan = rca_result["remediationPlan"]
        phase_d_rca_text = (
            f"Phase D RCA complete. Root cause: sustained IP backbone congestion "
            f"on {rca_result['congestedTrunk']}. Causal chain: gradual traffic "
            "surge from 08:20Z → trunk Tx >75% at 08:31Z → EF queue "
            "drops at 08:53Z → MPLS-TE BW reservation exceeded at 08:58Z "
            "→ RSVP-TE auto re-optimisation suppressed (no alternate path "
            f"with headroom at the time). Alternate path {plan['alternatePath']} "
            f"now confirms {plan['alternatePathHeadroomPct']}% headroom. "
            f"Remediation plan: {plan['playbook']} playbook — re-signal "
            f"{plan['tunnel']} via {plan['alternatePath']}. Pre-approved for "
            "auto-execution. Executing."
        )
        self._send_sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_WORKING",
            text=phase_d_rca_text,
            metadata={
                "phase": "D_RCA",
                "phaseStatus": "COMPLETED",
                "nextPhase": "D_REMEDIATION",
                "rcaResult": rca_result,
            },
        ))
        print(f"[AGENT]   -> stream  TASK_STATE_WORKING  Phase D RCA")

        # 4) WORKING — Phase D Remediation: MPLS-TE reroute executed
        time.sleep(1)
        remed_result = _run_remediation(rca_result)
        phase_d_remed_text = (
            f"Phase D remediation executed via NETCONF op "
            f"{remed_result['operationId']}. {remed_result['tunnel']} "
            f"successfully re-signalled across {remed_result['newPath']}. "
            f"Convergence confirmed: TRK-07 Tx dropped from "
            f"{int(remed_result['trk07TxBeforePct'])}% to "
            f"{int(remed_result['trk07TxAfterPct'])}% within "
            f"{remed_result['convergenceSeconds']} seconds. EF queue depth "
            "recovering. Beginning post-remediation KPI validation window."
        )
        self._send_sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_WORKING",
            text=phase_d_remed_text,
            metadata={
                "phase": "D_REMEDIATION",
                "phaseStatus": "EXECUTED",
                "nextPhase": "E_KPI_VALIDATION",
                "remediationResult": remed_result,
            },
        ))
        print(f"[AGENT]   -> stream  TASK_STATE_WORKING  Phase D Remediation")

        # 5) COMPLETED — Phase E: KPI recovery validated, service restored
        time.sleep(1)
        kpi_recovery = _kpi_recovery()
        phase_e_text = (
            "Phase E resolution complete. All 5 service KPIs restored to within "
            "SLA-BIP-VIDEO-PLAT thresholds. Latency 12ms (SLA ≤80ms), "
            "jitter 1.8ms (≤5ms), packet loss 0.004% (≤0.05%), "
            "MOS 4.2 (≥3.5), throughput 47Mbps (≥40Mbps). Resolution "
            "time T+21min from A2A-T request. Capacity planning ticket "
            f"TRK-CAP-2026-0142 opened for {remed_result['previousPath']} "
            "bandwidth upgrade review."
        )
        self._send_sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_COMPLETED",
            text=phase_e_text,
            metadata={
                "phase": "E_CLOSURE",
                "phaseStatus": "COMPLETED",
                "correlationId": correlation_id,
                "resolution": {
                    "status":             "RESOLVED",
                    "rootCauseCode":      remed_result["rootCauseCode"],
                    "remediationApplied": remed_result["operationId"],
                    "resolutionTime":     "PT21M",
                    "resolutionTimestamp": "2026-05-06T09:21:00Z",
                    "kpiRecovery":        kpi_recovery,
                    "openAction": {
                        "id": "TRK-CAP-2026-0142",
                        "type": "CAPACITY_PLANNING",
                        "description": (
                            f"Bandwidth upgrade review for "
                            f"{remed_result['previousPath']} — gradual "
                            "growth pattern indicates structural capacity need"
                        ),
                        "owner": "transport-planning-team",
                    },
                },
                "evidence": {
                    "summary": (
                        f"received {len(parts)} part(s): "
                        f"{len(text_parts)} text, {len(data_parts)} data, "
                        f"{len(raw_parts)} raw, {len(url_parts)} url"
                    ),
                    "text_parts": text_parts,
                    "data_parts": data_parts,
                    "raw_parts": raw_parts,
                    "url_parts": url_parts,
                },
            },
        ))
        print(f"[AGENT]   -> stream  TASK_STATE_COMPLETED  (stream closed)")

    def log_message(self, fmt, *args):
        pass


def bootstrap_registration() -> None:
    """Auto-register at startup with self-healing reconciliation.

    Lookup key is AGENT_INTERNAL_URL (host:port we listen on). Decisions:
      1. Query agent_proxy DB by internal_url.
      2. If ACTIVE row: verify with Fabric (via Adapter).
           - Fabric ACTIVE       -> reuse existing kid, no re-register.
           - Fabric MISSING/INACTIVE -> proxy DB is stale; soft-delete the
                                       row and re-register.
           - Fabric UNREACHABLE  -> fail-open: trust the DB, reuse kid. The
                                    GCP Adapter may simply not be reachable
                                    yet; operator can hit GET /status later.
      3. If INACTIVE / 404      -> first-time / post-deregister; full
                                    Fabric registration via Adapter.

    Never fatal: on any error we log and let the server start anyway so the
    operator can hit POST /register manually.
    """
    global MY_KID, MY_AGENT_ID

    lookup = f"{PROXY_LOOKUP_URL}?url={AGENT_INTERNAL_URL}"
    existing: dict | None = None
    try:
        print(f"[AGENT]   bootstrap: GET {lookup}")
        with request.urlopen(lookup, timeout=10) as resp:
            existing = json.loads(resp.read())
        print(f"[AGENT]   bootstrap: proxy returned status={existing.get('status')} kid={existing.get('kid')}")
    except error.HTTPError as e:
        if e.code == 404:
            print("[AGENT]   bootstrap: no prior registration found")
        else:
            print(f"[AGENT]   WARNING: lookup failed HTTP {e.code}; will attempt re-registration")
    except Exception as exc:
        print(f"[AGENT]   WARNING: lookup failed: {exc}; will attempt re-registration")

    if existing and existing.get("status") == "ACTIVE":
        proxy_kid = existing.get("kid")
        proxy_agent_id = existing.get("agent_id")
        if proxy_agent_id:
            state, _body = check_fabric_status(proxy_agent_id)
            print(f"[AGENT]   bootstrap: Fabric status for agent_id={proxy_agent_id} -> {state}")
            if state == "active" or state == "unreachable":
                # Reuse: Fabric agrees, or we couldn't reach it (fail-open).
                MY_KID = proxy_kid
                MY_AGENT_ID = proxy_agent_id
                reason = "Fabric agrees" if state == "active" else "Fabric unreachable, trusting DB"
                print(f"[AGENT]   bootstrap: reusing kid={MY_KID} ({reason})")
                return
            print(f"[AGENT]   bootstrap: DB row is stale (Fabric={state}); soft-deleting and re-registering")
            deregister_with_proxy(proxy_kid)
        else:
            # ACTIVE row with no agent_id — predates this code path. Trust it.
            MY_KID = proxy_kid
            print(f"[AGENT]   bootstrap: reusing kid={MY_KID} (no agent_id stored, skipping Fabric check)")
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


def main():
    bootstrap_registration()
    server = ThreadingHTTPServer((AGENT_HOST, AGENT_PORT), AgentHandler)
    print(f"[AGENT]   Listening on {AGENT_URL}")
    print(f"[AGENT]   POST {AGENT_URL}/register     idempotent (re-)register via Adapter")
    print(f"[AGENT]   POST {AGENT_URL}/deregister   delete from Fabric + proxy DB")
    print(f"[AGENT]   GET  {AGENT_URL}/status       diagnostic: in_sync flag")
    print(f"[AGENT]   POST {AGENT_URL}/a2a          receives delegated tasks (SSE response)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[AGENT]   shutting down")


if __name__ == "__main__":
    main()
