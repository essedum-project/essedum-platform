"""MCP server exposing the 18 OSS/BSS, telemetry, and remediation tools
used by the Network Triaging, RCA, and Remediation agents.

Run with:
    python -m mcp_server.server

The server listens on http://127.0.0.1:8800/mcp using the streamable-HTTP
transport from the official MCP Python SDK.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

# Make `shared` importable when run as `python -m mcp_server.server` from the
# Agents/ folder, and also when launched from elsewhere.
_AGENTS_ROOT = Path(__file__).resolve().parent.parent
if str(_AGENTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_AGENTS_ROOT))

import httpx  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402

from shared import data_store as ds  # noqa: E402

# --- OpenSearch (agent observability) config for execution-id lookup ---------
OPENSEARCH_URL = os.environ.get("OPENSEARCH_URL", "https://100.88.3.85:30920")
OPENSEARCH_USER = os.environ.get("OPENSEARCH_USER","admin")
OPENSEARCH_PASSWORD = os.environ.get("OPENSEARCH_PASSWORD","admin")
# Audit events (execution_start / execution_complete / messages) carry agent_name +
# execution_id + timestamp for ALL agents, including the orchestrator/supervisor (which
# does not write to agent-observability-contexts). Use this for the latest execution_id.
AUDIT_EVENTS_INDEX = os.environ.get("AUDIT_EVENTS_INDEX", "agent-audit-events")

mcp = FastMCP(
    name="contoso-network-ops",
    instructions=(
        "Tools for diagnosing and remediating an IP/MPLS backbone congestion "
        "incident on service BIP-VIDEO-001 owned by Contoso Manufacturing "
        "(ENT-001). Includes BSS/CRM, service KPI, topology, telemetry, "
        "alarms, RCA evidence, playbook lookup, and NETCONF remediation."
    ),
    host=os.environ.get("MCP_HOST", "0.0.0.0"),
    port=int(os.environ.get("MCP_PORT", "8800")),
)


# =========================================================================
# Phase A - BSS / CRM lookup tools (used by Complaint & Service Assurance)
# These are kept here for completeness even though the demo's 3 agents start
# from the Network Triaging Agent onward.
# =========================================================================

@mcp.tool()
def lookupCustomer(customer_id: str) -> dict[str, Any]:
    """Resolve a customer identity from BSS/CRM."""
    return ds.CUSTOMERS.get(customer_id, {"error": f"unknown customer {customer_id}"})


@mcp.tool()
def getServices(customer_id: str) -> dict[str, Any]:
    """Return the service inventory for a customer."""
    cust = ds.CUSTOMERS.get(customer_id)
    if not cust:
        return {"error": f"unknown customer {customer_id}"}
    services = [ds.SERVICES[s] for s in cust["services"] if s in ds.SERVICES]
    return {"customerId": customer_id, "services": services,
            "slaProfile": "SLA-BIP-VIDEO-PLAT"}


@mcp.tool()
def getServiceKPIs(service_id: str, window: str = "last_15m") -> dict[str, Any]:
    """Return the SLA KPI snapshot for the service vs its SLA profile."""
    if service_id != "BIP-VIDEO-001":
        return {"error": f"no KPI data for {service_id}"}
    return ds.KPI_SNAPSHOT_BEFORE


@mcp.tool()
def getServiceNetworkPath(service_id: str) -> dict[str, Any]:
    """Return the service-to-network mapping (data-plane path + hints)."""
    if service_id != "BIP-VIDEO-001":
        return {"error": f"no path data for {service_id}"}
    return ds.SERVICE_NETWORK_PATH


@mcp.tool()
def scanRegionalKPIs(segment: str) -> dict[str, Any]:
    """Regional blast-radius scan for a backbone segment."""
    return ds.REGIONAL_SCAN


# =========================================================================
# Phase C - Network Triaging tools (topology / telemetry / alarms)
# =========================================================================

@mcp.tool()
def resolveNetworkPath(segment: str, service_id: str) -> dict[str, Any]:
    """Resolve a backbone segment to its full IP/MPLS path for a service."""
    return ds.RESOLVED_NETWORK_PATH


@mcp.tool()
def getInterfaceTelemetry(
    node: str,
    interface: str,
    metrics: list[str] | None = None,
) -> dict[str, Any]:
    """Pull real-time gNMI telemetry counters from a router interface.

    Supported metrics: tx_util, ef_queue_depth, drop_rate, mpls_te_load,
    ecmp_balance, device_cpu.
    """
    snap = ds.INTERFACE_TELEMETRY
    if metrics:
        wanted = set(metrics)
        # Map short metric names to full keys in INTERFACE_TELEMETRY
        alias = {
            "tx_util": "tx_util_pct",
            "ef_queue_depth": "ef_queue_depth_ms",
            "drop_rate": "drop_rate_pps",
            "mpls_te_load": "mpls_te_load_pct",
            "ecmp_balance": "ecmp_balance",
            "device_cpu": "device_cpu_pct",
        }
        filtered = {
            alias[m]: snap["metrics"][alias[m]]
            for m in wanted if m in alias and alias[m] in snap["metrics"]
        }
        if filtered:
            return {**snap, "metrics": filtered}
    return snap


@mcp.tool()
def getAlarms(
    node: str,
    interface: str | None = None,
    window: str = "last_30m",
    severity: str = "CRITICAL",
) -> dict[str, Any]:
    """Query the NMS alarm inventory.

    Returns active alarms matching node + (optional) interface + severity,
    within the named time window.
    """
    out = [a for a in ds.ACTIVE_ALARMS if a["node"] == node]
    if severity:
        out = [a for a in out if a["severity"] == severity]
    if interface:
        out = [a for a in out if interface in a["interface"]
               or a["interface"] in interface]
    return {
        "node": node, "window": window, "severity": severity,
        "alarmCount": len(out), "alarms": out,
        "earliest": out[0]["timestamp"] if out else None,
        "unactionedNote": ("Alarms predate the customer complaint by 8+ minutes"
                            " and were not actioned by NOC."),
    }


# =========================================================================
# Phase D - RCA evidence tools
# =========================================================================

@mcp.tool()
def getUtilisationTrend(
    node: str,
    interface: str,
    start: str = "08:00Z",
    end: str = "09:05Z",
    granularity: str = "5min",
) -> dict[str, Any]:
    """60-minute interface utilisation history from the KPI anomaly engine.

    Used to distinguish gradual surges from sudden micro-bursts.
    """
    return ds.UTILISATION_TREND


@mcp.tool()
def querySyslog(
    node: str,
    start: str,
    end: str,
    severity: str = "WARNING|ERROR|CRITICAL",
    facility: list[str] | None = None,
) -> dict[str, Any]:
    """Structured syslog timeline for a router across selected facilities."""
    out = dict(ds.SYSLOG_TIMELINE)
    if facility:
        out["events"] = [e for e in ds.SYSLOG_TIMELINE["events"]
                         if e["facility"] in set(facility)]
    return out


@mcp.tool()
def getCMDBChanges(node: str, window: str = "last_24h") -> dict[str, Any]:
    """Approved or emergency config changes on a node from CMDB."""
    return ds.CMDB_CHANGES


@mcp.tool()
def getQoSPolicy(
    node: str,
    interface: str,
    direction: str = "output",
) -> dict[str, Any]:
    """NETCONF get-config audit of the QoS policy on an interface."""
    return ds.QOS_POLICY


@mcp.tool()
def lookupPlaybook(
    root_cause_code: str,
    device_type: str | None = None,
    tunnel_type: str | None = None,
) -> dict[str, Any]:
    """Look up a remediation playbook by root cause code + device class."""
    if root_cause_code == "TMF-NET-IP-CONGESTION-001":
        return {"match": True, **ds.PLAYBOOK}
    return {"match": False, "rootCauseCode": root_cause_code}


@mcp.tool()
def getAlternatePaths(
    tunnel: str,
    min_bw_mbps: int = 500,
    max_latency_add_ms: int = 10,
    exclude_maintenance: bool = True,
) -> dict[str, Any]:
    """Candidate alternate MPLS-TE paths satisfying BW + latency constraints."""
    return ds.ALTERNATE_PATHS


# =========================================================================
# Phase D2 - Remediation tools
# =========================================================================

@mcp.tool()
def getMaintenanceWindows(
    node: str,
    segment: str | None = None,
    window: str = "now+2h",
) -> dict[str, Any]:
    """Active or scheduled maintenance windows for a node / segment."""
    return ds.MAINTENANCE_WINDOWS


@mcp.tool()
def preFlightCheck(
    node: str,
    alternate_path: str,
    playbook: str,
) -> dict[str, Any]:
    """Pre-flight safety gate before pushing a config change.

    Runs 5 checks: interface state, NETCONF reachability, maintenance window,
    config lock acquisition, and current tunnel state.
    """
    return ds.PREFLIGHT


@mcp.tool()
def netconfEditConfig(
    target: str,
    node: str,
    config_fragment: str,
) -> dict[str, Any]:
    """Push a NETCONF <edit-config> RPC and monitor RSVP-TE re-signal."""
    return ds.NETCONF_EDIT_CONFIG_RESULT


@mcp.tool()
def validateServiceKPIs(
    service_id: str,
    sla_profile: str = "SLA-BIP-VIDEO-PLAT",
    assert_all_within: bool = True,
) -> dict[str, Any]:
    """Post-change KPI validation against an SLA profile.

    If any KPI is outside SLA and ``assert_all_within`` is true, the caller is
    expected to trigger rollback.
    """
    return ds.KPI_SNAPSHOT_AFTER


@mcp.tool()
def raiseCapacityTicket(
    trunk: str,
    reason: str = "post-incident capacity review",
) -> dict[str, Any]:
    """Raise a capacity-planning ticket for proactive recurrence prevention."""
    return ds.CAPACITY_TICKET


# =========================================================================
# Observability lookups
# =========================================================================

def _derive_execution_status(execution_id: str, agent_name: str) -> dict[str, Any]:
    """Derive the lifecycle status of a single execution from its audit events.

    Sub-agent (e.g. RCA / planning) executions share the orchestrator's
    execution_id, so a sub-agent finishing does NOT mean the whole execution is
    done. Only count execution_complete / execution_failed events that belong to
    the orchestrator itself (matched by agent_name or by the description text):

        orchestrator execution_failed   -> "failed"
        orchestrator execution_complete -> "completed"
        plan_approval_required (any)    -> "awaiting_approval"  (operator pending)
        (none of the above)             -> "running"

    Returns ``{"status": str | None, "interrupt_reason": str | None}``. On any
    OpenSearch error ``status`` is ``None`` so the caller can degrade gracefully.
    """
    # execution_id has different mappings across audit indices (text+.keyword vs
    # plain keyword vs nested under metadata), so OR over all variants - matching
    # how the observability API queries it - instead of assuming `.keyword`.
    query = {
        "size": 200,
        "sort": [{"timestamp": {"order": "desc"}}],
        "query": {
            "bool": {
                "should": [
                    {"term": {"execution_id": execution_id}},
                    {"term": {"execution_id.keyword": execution_id}},
                    {"term": {"metadata.execution_id": execution_id}},
                    {"term": {"metadata.execution_id.keyword": execution_id}},
                ],
                "minimum_should_match": 1,
            }
        },
        "_source": ["action_type", "agent_name", "agent_id", "description",
                    "timestamp"],
    }
    url = f"{OPENSEARCH_URL.rstrip('/')}/{AUDIT_EVENTS_INDEX}/_search"
    auth = (OPENSEARCH_USER, OPENSEARCH_PASSWORD) if OPENSEARCH_USER else None
    try:
        resp = httpx.post(url, json=query, auth=auth, verify=False, timeout=10.0)
        resp.raise_for_status()
        hits = resp.json().get("hits", {}).get("hits", [])
        completed = failed = approval = False
        interrupt_reason = None
        for h in hits:
            src = h.get("_source", {})
            action = src.get("action_type") or ""
            desc = src.get("description") or ""
            agent = src.get("agent_name") or src.get("agent_id") or ""
            is_self = agent == agent_name or agent_name in desc
            if action == "execution_failed" and is_self:
                failed = True
            elif action == "execution_complete" and is_self:
                completed = True
            elif action == "plan_approval_required":
                approval = True
                if interrupt_reason is None:
                    interrupt_reason = desc
        if failed:
            status = "failed"
        elif completed:
            status = "completed"
        elif approval:
            status = "awaiting_approval"
        else:
            status = "running"
        return {"status": status,
                "interrupt_reason": interrupt_reason if status == "awaiting_approval"
                else None}
    except Exception as e:  # noqa: BLE001
        print(f"[get_latest_execution_id] status query failed: {e}", flush=True)
        return {"status": None, "interrupt_reason": None}


@mcp.tool()
def get_latest_execution_id(agent_name: str = "tmf-supervisor-agent") -> dict[str, Any]:
    """Fetch the most recent execution of an agent and its lifecycle status.

    Queries the OpenSearch observability audit-events index, filters by
    agent_name, sorts by timestamp descending to find the latest execution_id,
    then derives the execution's lifecycle status from its audit events.
    Defaults to 'tmf-supervisor-agent'.

    Args:
        agent_name: Agent id to look up (default 'tmf-supervisor-agent').

    Returns:
        {
            "agent_name": str,
            "execution_id": str | None,
            "timestamp": str | None,
            "found": bool,
            "status": str | None,        # "awaiting_approval" | "running" |
                                         #  "completed" | "failed" | None on error
            "interrupt_reason": str | None,  # present when awaiting_approval
            "error": str                 # only present on failure
        }
    """
    query = {
        "size": 1,
        "sort": [{"timestamp": {"order": "desc"}}],
        # agent_name is indexed as analyzed text with a `.keyword` sub-field;
        # term-match the keyword sub-field for an exact agent-id match.
        "query": {"term": {"agent_name.keyword": agent_name}},
        "_source": ["execution_id", "agent_name", "timestamp", "action_type"],
    }
    url = f"{OPENSEARCH_URL.rstrip('/')}/{AUDIT_EVENTS_INDEX}/_search"
    auth = (OPENSEARCH_USER, OPENSEARCH_PASSWORD) if OPENSEARCH_USER else None
    try:
        resp = httpx.post(url, json=query, auth=auth, verify=False, timeout=10.0)
        resp.raise_for_status()
        hits = resp.json().get("hits", {}).get("hits", [])
        if not hits:
            return {"agent_name": agent_name, "execution_id": None,
                    "timestamp": None, "found": False, "status": None,
                    "interrupt_reason": None,
                    "message": f"No executions found for agent '{agent_name}'"}
        hit = hits[0]
        src = hit.get("_source", {})
        # execution_id is also the document _id (store_execution_context uses it as id).
        execution_id = src.get("execution_id") or hit.get("_id")
        status_info = _derive_execution_status(execution_id, agent_name)
        return {
            "agent_name": agent_name,
            "execution_id": execution_id,
            "timestamp": src.get("timestamp"),
            "found": True,
            "status": status_info["status"],
            "interrupt_reason": status_info["interrupt_reason"],
        }
    except Exception as e:  # noqa: BLE001 - surface a clean error to the caller
        print(f"[get_latest_execution_id] OpenSearch query failed: {e}", flush=True)
        return {"agent_name": agent_name, "execution_id": None,
                "timestamp": None, "found": False, "status": None,
                "interrupt_reason": None, "error": str(e)}


# =========================================================================
# Entry point
# =========================================================================

class _DropClientDisconnect(logging.Filter):
    """The MCP SDK logs a full traceback ("Error in standalone SSE writer")
    every time a client closes its stream after a request, e.g. after the agent
    lists tools. It is a normal disconnect (anyio.ClosedResourceError), not a
    server fault, so drop exactly that record and keep every other error."""

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        return type(exc).__name__ != "ClosedResourceError"


def main() -> None:
    logging.getLogger("mcp.server.streamable_http").addFilter(_DropClientDisconnect())
    transport = os.environ.get("MCP_TRANSPORT", "streamable-http")
    print(f"[mcp_server] Starting on http://127.0.0.1:8800/mcp "
          f"(transport={transport})", flush=True)
    mcp.run(transport=transport)


if __name__ == "__main__":
    main()
