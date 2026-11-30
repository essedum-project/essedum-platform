"""Map Kubernetes Job/Pod observations to contract states."""
from typing import Any, Dict, List, Optional

from .jobspec import PERMANENT_EXIT_CODE

PENDING = "PENDING"
PREPARING = "PREPARING"
RUNNING = "RUNNING"
SUCCEEDED = "SUCCEEDED"
FAILED_PERMANENT = "FAILED_PERMANENT"
FAILED_RETRYABLE = "FAILED_RETRYABLE"
CANCELLED = "CANCELLED"
TERMINAL = {SUCCEEDED, FAILED_PERMANENT, FAILED_RETRYABLE, CANCELLED}


def _trainer_exit(pstat: Dict[str, Any], name: str = "trainer"):
    for cs in pstat.get("containerStatuses") or []:
        if cs.get("name") == name:
            term = (cs.get("state") or {}).get("terminated") or \
                   (cs.get("lastState") or {}).get("terminated")
            if term:
                return term.get("exitCode"), term.get("reason")
    return None, None


def _any_running(statuses: Optional[List[Dict[str, Any]]]) -> bool:
    return any("running" in (s.get("state") or {}) for s in statuses or [])


def map_status(job: Dict[str, Any], pod: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """job / pod are plain dicts (ApiClient.sanitize_for_serialization output)."""
    jstat = job.get("status") or {}
    conds = {c["type"]: c for c in jstat.get("conditions") or [] if c.get("status") == "True"}
    pstat = (pod or {}).get("status") or {}
    phase = pstat.get("phase")
    exit_code, term_reason = _trainer_exit(pstat)
    out: Dict[str, Any] = {"podPhase": phase, "exitCode": exit_code, "reason": None,
                           "startedAt": jstat.get("startTime"),
                           "finishedAt": jstat.get("completionTime")}

    if "Complete" in conds:
        out["state"] = SUCCEEDED
        return out

    if "Failed" in conds or phase == "Failed":
        failed = conds.get("Failed", {})
        reason = failed.get("reason") or term_reason or pstat.get("reason")
        out["finishedAt"] = out["finishedAt"] or failed.get("lastTransitionTime")
        if exit_code == PERMANENT_EXIT_CODE or reason == "PodFailurePolicy":
            out["state"], out["reason"] = FAILED_PERMANENT, "USER_ERROR"
            return out
        out["state"] = FAILED_RETRYABLE
        if term_reason == "OOMKilled":
            out["reason"] = "OOM"
        elif pstat.get("reason") == "Evicted":
            out["reason"] = "EVICTED"
        elif reason == "DeadlineExceeded":
            out["reason"] = "DEADLINE_EXCEEDED"
        else:
            out["reason"] = reason or "ERROR"
        return out

    init_running = _any_running(pstat.get("initContainerStatuses"))
    trainer_running = _any_running(pstat.get("containerStatuses"))
    if init_running and not trainer_running:
        out["state"] = PREPARING
    elif phase == "Running" or trainer_running:
        out["state"] = RUNNING
    else:
        out["state"] = PENDING
        for c in pstat.get("conditions") or []:
            if c.get("type") == "PodScheduled" and c.get("status") == "False":
                out["reason"] = c.get("reason") or "Unschedulable"
    return out
