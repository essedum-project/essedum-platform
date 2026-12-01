"""Map MCP tool names + results to (step_name, narration) pairs.

Used by all three agents to keep streaming-step labels consistent. Each entry
is `tool_name -> (step_name, narrate_fn)` where ``narrate_fn`` produces a
one-line human-readable sentence from the tool's structured result.
"""
from __future__ import annotations

from typing import Any, Callable


def _metric(result: dict[str, Any], key: str) -> Any:
    """Pull the .value off a {key: {value: x}} telemetry metric."""
    m = (result or {}).get("metrics", {}).get(key)
    if isinstance(m, dict):
        return m.get("value")
    return m


def _len(result: Any, key: str) -> int:
    v = (result or {}).get(key) if isinstance(result, dict) else None
    return len(v) if isinstance(v, (list, tuple)) else 0


# -------------------------------------------------------------------------
# Tool -> step mapping
# -------------------------------------------------------------------------

TOOL_TO_STEP: dict[str, tuple[str, Callable[[Any], str]]] = {
    # Phase C - supervisor's MCP tools ------------------------------------
    "resolveNetworkPath": (
        "topology_resolved",
        lambda r: (
            f"Resolved IP/MPLS path: {_len(r, 'hops')} hops via tunnel "
            f"{((r or {}).get('mplsTeTunnel') or {}).get('name', '?')}."
        ),
    ),
    "getInterfaceTelemetry": (
        "telemetry_retrieved",
        lambda r: (
            f"gNMI telemetry on {(r or {}).get('node','?')}/{(r or {}).get('interface','?')}: "
            f"Tx {_metric(r, 'tx_util_pct')}%, EF queue {_metric(r, 'ef_queue_depth_ms')}ms, "
            f"drops {_metric(r, 'drop_rate_pps')} pps."
        ),
    ),
    "getAlarms": (
        "alarms_correlated",
        lambda r: (
            f"{(r or {}).get('alarmCount', 0)} CRITICAL alarm(s) correlated "
            f"on {(r or {}).get('node','?')} (earliest "
            f"{(r or {}).get('earliest','?')})."
        ),
    ),

    # Phase D RCA - rca_agent's MCP tools ---------------------------------
    "getUtilisationTrend": (
        "utilization_trend",
        lambda r: (
            f"Utilisation trend: {(r or {}).get('shape','?')} - "
            f"{(r or {}).get('verdict','?')}"
        ),
    ),
    "querySyslog": (
        "syslog_correlated",
        lambda r: (
            f"Syslog timeline: {_len(r, 'events')} matching event(s). "
            f"{(r or {}).get('verdict','')}"
        ),
    ),
    "getCMDBChanges": (
        "cmdb_clean",
        lambda r: (
            f"CMDB check: {_len(r,'approvedChanges')} approved + "
            f"{_len(r,'emergencyChanges')} emergency changes in window. "
            f"{(r or {}).get('verdict','')}"
        ),
    ),
    "getQoSPolicy": (
        "qos_policy_audited",
        lambda r: (
            f"QoS policy audit: policy-map {(r or {}).get('policyMap','?')} on "
            f"{(r or {}).get('interface','?')}. "
            f"matchesLastKnownGood={(r or {}).get('matchesLastKnownGood','?')}."
        ),
    ),
    "lookupPlaybook": (
        "playbook_selected",
        lambda r: (
            f"Playbook {(r or {}).get('playbookId','?')} "
            f"{(r or {}).get('version','')} selected. "
            f"riskScore={(r or {}).get('riskScore','?')} "
            f"({(r or {}).get('riskLabel','?')}). "
            f"changeAuthority={(r or {}).get('changeAuthority','?')}."
        ),
    ),
    "getAlternatePaths": (
        "alternate_path_validated",
        lambda r: (
            f"Alternate-path search returned {_len(r, 'candidates')} "
            "candidate(s)."
        ),
    ),

    # Phase D Remediation - remediation_agent's MCP tools -----------------
    "getMaintenanceWindows": (
        "maintenance_window_clear",
        lambda r: (
            f"Maintenance window check: {(r or {}).get('verdict','?')} "
            f"({_len(r,'windows')} scheduled in next "
            f"{(r or {}).get('windowHours','?')}h)."
        ),
    ),
    "preFlightCheck": (
        "preflight_passed",
        lambda r: (
            f"Pre-flight gate: {(r or {}).get('overall','?')} "
            f"({_len(r,'checks')} checks)."
        ),
    ),
    "netconfEditConfig": (
        "config_pushed",
        lambda r: (
            f"NETCONF edit-config committed at "
            f"{(r or {}).get('commitAt','?')}; "
            f"switchover {(r or {}).get('switchoverSeconds','?')}s "
            f"(make-before-break={(r or {}).get('makeBeforeBreak','?')})."
        ),
    ),
    "validateServiceKPIs": (
        "kpi_validated",
        lambda r: (
            f"Post-change KPI gate: "
            f"allWithinSla={(r or {}).get('allWithinSla','?')}."
        ),
    ),
    "raiseCapacityTicket": (
        "capacity_ticket_raised",
        lambda r: (
            f"Capacity-planning ticket raised: "
            f"{(r or {}).get('ticketId','?')}."
        ),
    ),

    # BSS / Phase A & B - if ever called from a streaming context ---------
    "lookupCustomer": (
        "customer_resolved",
        lambda r: (
            f"Customer {(r or {}).get('customerId','?')} resolved "
            f"({(r or {}).get('accountTier','?')} tier)."
        ),
    ),
    "getServices": (
        "services_listed",
        lambda r: (
            f"Service inventory: {_len(r,'services')} service(s) for "
            f"{(r or {}).get('customerId','?')}."
        ),
    ),
    "getServiceKPIs": (
        "service_kpis_fetched",
        lambda r: (
            f"Service KPIs: {(r or {}).get('breachCount',0)} of "
            f"{(r or {}).get('totalKpis',0)} in breach."
        ),
    ),
    "getServiceNetworkPath": (
        "service_path_resolved",
        lambda r: (
            f"Service path resolved (backboneHint="
            f"{(r or {}).get('backboneHint','?')})."
        ),
    ),
    "scanRegionalKPIs": (
        "regional_scan_complete",
        lambda r: (
            f"Regional scan: {(r or {}).get('totalCustomers','?')} "
            "customer(s) impacted on segment."
        ),
    ),
    "get_latest_execution_id": (
        "execution_lookup",
        lambda r: (
            f"Existing investigation "
            f"{'found' if (r or {}).get('found') else 'not found'}"
            + (f" (execution_id={(r or {}).get('execution_id')}, "
               f"status={(r or {}).get('status')})."
               if (r or {}).get('found') else ".")
        ),
    ),
}


def lookup_step(tool_name: str) -> tuple[str, Callable[[Any], str]]:
    """Look up the (step_name, narrate_fn) pair for an MCP tool.

    Unknown tools degrade to a generic step_name + narration so the stream
    still flows if a new tool is added without updating this table.
    """
    entry = TOOL_TO_STEP.get(tool_name)
    if entry:
        return entry
    return (
        f"tool_{tool_name}",
        lambda r: f"Tool {tool_name} returned ("
                  f"{len(str(r))} bytes).",
    )


def narrate_tool_result(tool_name: str, result: Any) -> tuple[str, str]:
    """Convenience: returns (step_name, narration) for a tool result."""
    step, fn = lookup_step(tool_name)
    try:
        return step, fn(result)
    except Exception:
        return step, f"Tool {tool_name} completed."
