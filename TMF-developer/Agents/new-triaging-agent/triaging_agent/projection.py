"""Pure projection helpers that map real RCA / Remediation / MCP-tool
responses onto the dummy supervisor's SSE metadata schema.

Per the SWAP_PLAN: real data only - if the real agent didn't return a field,
we omit it (we don't fabricate fixtures).
"""
from __future__ import annotations

from typing import Any


def _drop_none(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


# ---------------------------------------------------------------------------
# Phase C - triageEvidence
# ---------------------------------------------------------------------------

def project_triage_evidence(
    *,
    attrs: dict[str, Any],
    env_ctx: dict[str, Any],
    topology: dict[str, Any],
    telemetry: dict[str, Any],
    alarms_resp: dict[str, Any],
) -> dict[str, Any]:
    """Build the Phase C `triageEvidence` payload from MCP tool outputs.

    ``topology``     - output of resolveNetworkPath
    ``telemetry``    - output of getInterfaceTelemetry
    ``alarms_resp``  - output of getAlarms
    """
    metrics = telemetry.get("metrics", {}) if isinstance(telemetry, dict) else {}

    def _val(metric_key: str) -> Any:
        m = metrics.get(metric_key)
        if isinstance(m, dict):
            return m.get("value")
        return m

    segment = topology.get("segment") if isinstance(topology, dict) else None
    congested_trunk = None
    if segment:
        congested_trunk = segment.rsplit("-segment", 1)[0]

    mpls_te = topology.get("mplsTeTunnel", {}) if isinstance(topology, dict) else {}

    alarm_ids: list[str] = []
    for a in (alarms_resp or {}).get("alarms", []) or []:
        if isinstance(a, dict) and a.get("alarmId"):
            alarm_ids.append(a["alarmId"])

    out: dict[str, Any] = {
        "backboneHint":            env_ctx.get("backboneHint") or attrs.get("backboneHint"),
        "correlationId":           env_ctx.get("correlationId") or attrs.get("correlationId"),
        "kpiBreaches":             attrs.get("kpiBreaches"),
        "congestedTrunk":          congested_trunk,
        "interface":               telemetry.get("interface") if isinstance(telemetry, dict) else None,
        "node":                    telemetry.get("node") if isinstance(telemetry, dict) else None,
        "txUtilisationPct":        _val("tx_util_pct"),
        "efQueueDepthMs":          _val("ef_queue_depth_ms"),
        "outputDropsPps":          _val("drop_rate_pps"),
        "mplsTeBwUtilisationPct":  _val("mpls_te_load_pct"),
        "mplsTeTunnel":            mpls_te.get("name") if isinstance(mpls_te, dict) else None,
        "alarms":                  alarm_ids or None,
        "topologyPath":            topology.get("hops") if isinstance(topology, dict) else None,
    }
    return _drop_none(out)


# ---------------------------------------------------------------------------
# Phase D - rcaResult
# ---------------------------------------------------------------------------

def project_rca_result(
    *,
    real_rca: dict[str, Any],
    triage_evidence: dict[str, Any],
) -> dict[str, Any]:
    """Project the rca_agent JSON onto the dummy's `rcaResult` schema."""
    plan = _drop_none({
        "playbook":      real_rca.get("recommendedPlaybook"),
        "tunnel":        real_rca.get("targetTunnel"),
        "alternatePath": real_rca.get("alternatePath"),
        "authorityRef": real_rca.get("authorityRef"),
        "preApproved":  True if real_rca.get("riskLabel") == "LOW" else None,
    })
    out = {
        "correlationId":         real_rca.get("correlationId"),
        "congestedTrunk":        triage_evidence.get("congestedTrunk"),
        "rootCauseCode":         real_rca.get("rootCauseCode"),
        "causalChain":           real_rca.get("causalChain"),
        "confidence":            real_rca.get("confidence"),
        "hypothesesEliminated":  real_rca.get("hypothesesEliminated"),
        "remediationPlan":       plan or None,
        "riskScore":             real_rca.get("riskScore"),
        "riskLabel":             real_rca.get("riskLabel"),
    }
    return _drop_none(out)


# ---------------------------------------------------------------------------
# Phase D - remediationResult
# ---------------------------------------------------------------------------

def project_remediation_result(
    *,
    real_remed: dict[str, Any],
    rca_proj: dict[str, Any],
) -> dict[str, Any]:
    plan = rca_proj.get("remediationPlan", {}) if isinstance(rca_proj, dict) else {}
    out = {
        "correlationId":      real_remed.get("correlationId"),
        "rootCauseCode":      rca_proj.get("rootCauseCode"),
        "playbook":           plan.get("playbook"),
        "tunnel":             plan.get("tunnel"),
        "alternatePath":      plan.get("alternatePath"),
        "operationId":        real_remed.get("changeId"),
        "previousPath":       rca_proj.get("congestedTrunk"),
        "newPath":            plan.get("alternatePath"),
        "convergenceSeconds": real_remed.get("switchoverSeconds"),
        "trk07TxAfterPct":    real_remed.get("trk07TxAfterPct"),
        "trk11TxAfterPct":    real_remed.get("trk11TxAfterPct"),
        "efQueueAfterMs":     real_remed.get("efQueueAfterMs"),
        "commitAt":           real_remed.get("commitAt"),
        "allWithinSla":       real_remed.get("allWithinSla"),
        "rollbackTriggered":  real_remed.get("rollbackTriggered"),
    }
    return _drop_none(out)


# ---------------------------------------------------------------------------
# Phase E - resolution + evidence
# ---------------------------------------------------------------------------

def project_resolution(
    *,
    real_remed: dict[str, Any],
    rca_proj: dict[str, Any],
) -> dict[str, Any]:
    open_action = None
    cap_ticket = real_remed.get("capacityTicket")
    if cap_ticket:
        open_action = {"id": cap_ticket, "type": "CAPACITY_PLANNING"}

    out = {
        "status":             real_remed.get("status"),
        "rootCauseCode":      rca_proj.get("rootCauseCode"),
        "remediationApplied": real_remed.get("changeId"),
        "kpiRecovery":        real_remed.get("kpiRecovery"),
        "openAction":         open_action,
    }
    return _drop_none(out)


def build_parts_inventory(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """Compose the `evidence` block the dummy emits in its terminal frame.

    Mirrors proxy_flow/agent.py:741-751 - classifies inbound parts as
    text / data / raw / url and reports counts + values.
    """
    text_parts: list[str] = []
    data_parts: list[Any] = []
    raw_parts: list[dict[str, Any]] = []
    url_parts: list[dict[str, Any]] = []

    for p in parts or []:
        if not isinstance(p, dict):
            continue
        if "text" in p:
            text_parts.append(p["text"])
        elif "data" in p:
            data_parts.append(p["data"])
        elif "raw" in p:
            raw_parts.append({"filename": p.get("filename"),
                              "size_b64": len(p.get("raw") or "")})
        elif "url" in p:
            url_parts.append({"url": p["url"], "filename": p.get("filename")})

    return {
        "summary": (
            f"received {len(parts or [])} part(s): "
            f"{len(text_parts)} text, {len(data_parts)} data, "
            f"{len(raw_parts)} raw, {len(url_parts)} url"
        ),
        "text_parts": text_parts,
        "data_parts": data_parts,
        "raw_parts":  raw_parts,
        "url_parts":  url_parts,
    }


# ---------------------------------------------------------------------------
# Narration helpers (concise, used for the `parts[0].text` of each SSE frame)
# ---------------------------------------------------------------------------

def narrate_phase_c(t: dict[str, Any]) -> str:
    parts = ["Phase C network triaging complete."]
    if t.get("congestedTrunk"):
        loc = t["congestedTrunk"]
        if t.get("interface"):
            loc = f"{loc} ({t['interface']})"
        parts.append(f"{loc} identified as congested link.")
    metrics = []
    if t.get("txUtilisationPct") is not None:
        metrics.append(f"Tx utilisation {t['txUtilisationPct']}%")
    if t.get("efQueueDepthMs") is not None:
        metrics.append(f"EF queue depth {t['efQueueDepthMs']}ms")
    if t.get("outputDropsPps") is not None:
        metrics.append(f"output drops {t['outputDropsPps']:,} pps")
    if metrics:
        parts.append(", ".join(metrics) + ".")
    if t.get("mplsTeTunnel") and t.get("mplsTeBwUtilisationPct") is not None:
        parts.append(
            f"MPLS TE tunnel {t['mplsTeTunnel']} bandwidth reservation at "
            f"{t['mplsTeBwUtilisationPct']}% of reserved BW."
        )
    if t.get("alarms"):
        parts.append(f"{len(t['alarms'])} CRITICAL alarms correlated.")
    parts.append("Invoking RCA.")
    return " ".join(parts)


def narrate_phase_d_rca(r: dict[str, Any]) -> str:
    parts = ["Phase D RCA complete."]
    if r.get("rootCauseCode"):
        parts.append(f"Root cause code: {r['rootCauseCode']}.")
    if r.get("causalChain"):
        cc = r["causalChain"]
        parts.append(f"Causal chain: {cc}.")
    plan = r.get("remediationPlan", {})
    if plan.get("playbook"):
        parts.append(
            f"Remediation plan: {plan['playbook']} playbook "
            f"(tunnel={plan.get('tunnel','?')}, alt={plan.get('alternatePath','?')})."
        )
    if r.get("confidence") is not None:
        parts.append(f"Confidence {r['confidence']}.")
    parts.append("Executing.")
    return " ".join(parts)


def narrate_phase_d_remed(rm: dict[str, Any]) -> str:
    parts = ["Phase D remediation executed."]
    if rm.get("operationId"):
        parts.append(f"Change {rm['operationId']}.")
    if rm.get("tunnel") and rm.get("newPath"):
        parts.append(f"{rm['tunnel']} re-signalled across {rm['newPath']}.")
    if rm.get("convergenceSeconds") is not None:
        parts.append(f"Convergence in {rm['convergenceSeconds']}s.")
    if rm.get("trk07TxAfterPct") is not None:
        parts.append(f"Previous trunk Tx now {rm['trk07TxAfterPct']}%.")
    parts.append("Beginning post-remediation KPI validation.")
    return " ".join(parts)


def narrate_phase_e(resolution: dict[str, Any]) -> str:
    parts = ["Phase E resolution complete."]
    if resolution.get("status"):
        parts.append(f"Status: {resolution['status']}.")
    kpi = resolution.get("kpiRecovery") or {}
    if kpi:
        summary = []
        for name, vals in kpi.items():
            if isinstance(vals, dict) and "after" in vals:
                summary.append(f"{name}={vals['after']}")
        if summary:
            parts.append("KPI recovery: " + ", ".join(summary) + ".")
    if resolution.get("remediationApplied"):
        parts.append(f"Remediation applied: {resolution['remediationApplied']}.")
    if resolution.get("openAction"):
        parts.append(
            f"Open action: {resolution['openAction'].get('id')} "
            f"({resolution['openAction'].get('type')})."
        )
    return " ".join(parts)


def narrate_existing_execution(exec_info: dict[str, Any],
                               triggered: bool = False) -> str:
    """One-line summary stating the issue is being handled by our system,
    surfacing the in-flight execution_id and its approval/lifecycle status.

    ``triggered`` distinguishes a pre-existing investigation (the issue was
    already detected autonomously) from one the triaging agent just kicked off
    because nothing was running yet."""
    execution_id = exec_info.get("execution_id")
    status = exec_info.get("status")
    if triggered:
        parts = ["No existing investigation was running, so the TMF supervisor "
                 "has been triggered to troubleshoot this issue."]
    else:
        parts = ["This issue has already been detected and is being handled by "
                 "our system."]
    if status == "awaiting_approval":
        parts.append(
            f"The automated remediation plan is waiting for operator approval "
            f"(execution_id={execution_id})."
        )
        reason = exec_info.get("interrupt_reason")
        if reason:
            parts.append(f"Pending: {reason}.")
    elif status == "running":
        parts.append(f"Investigation is in progress (execution_id={execution_id}).")
    elif status == "completed":
        parts.append(f"Investigation has completed (execution_id={execution_id}).")
    elif status == "failed":
        parts.append(f"The earlier investigation failed (execution_id={execution_id}).")
    else:
        parts.append(f"Reference execution_id={execution_id}.")
    parts.append("Relaying the conversation log of that execution.")
    return " ".join(parts)


def narrate_conversation_item(item: dict[str, Any]) -> str:
    """One-line narration of a single audit-log conversation/intermediate item."""
    who = (item.get("agent_id") or item.get("agent_name")
           or item.get("user_id") or "system")
    text = item.get("message_content") or item.get("description") or ""
    text = " ".join(str(text).split())  # collapse whitespace/newlines
    if len(text) > 500:
        text = text[:497] + "..."
    return f"[{who}] {text}" if text else f"[{who}] (no message content)"


def build_summary_source(items: list[dict[str, Any]], max_chars: int = 40000) -> str:
    """Flatten the meaningful conversation messages into one transcript blob to
    feed an LLM summariser. Keeps full (untruncated) message bodies; if the blob
    exceeds ``max_chars`` the OLDEST lines are dropped so the trailing RCA verdict
    and remediation report (which appear last) are always retained."""
    lines: list[str] = []
    for it in items:
        if it.get("message_type") not in (
                "conversation_message", "intermediate_message"):
            continue
        who = (it.get("agent_id") or it.get("agent_name")
               or it.get("user_id") or "system")
        text = (it.get("message_content") or it.get("description") or "").strip()
        if text:
            lines.append(f"[{who}] {text}")
    blob = "\n".join(lines)
    if len(blob) > max_chars:
        blob = blob[-max_chars:]
    return blob
