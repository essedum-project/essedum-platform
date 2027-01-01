"""Map Kubernetes Job/Pod objects to the contract's reported state (pure functions)."""
import config as C


def _iso(ts):
    return ts.isoformat().replace("+00:00", "Z") if ts else None


def _cs(statuses, name):
    return next((s for s in (statuses or []) if s.name == name), None)


def _latest_pod(pods):
    return max(pods, key=lambda p: p.metadata.creation_timestamp.timestamp()) if pods else None


def _result(state, pod_phase=None, reason=None, exit_code=None, started=None, finished=None, failure_class=None):
    return {"state": state, "podPhase": pod_phase, "reason": reason, "exitCode": exit_code,
            "startedAt": _iso(started), "finishedAt": _iso(finished), "failureClass": failure_class}


def _cond(job, kind):
    return next((c for c in (job.status.conditions or []) if c.type == kind and c.status == "True"), None)


def _classify_failure(job, pod, term):
    """Return (state, reason, failureClass) for a failed trainer."""
    code = term.exit_code if term else None
    reason = (term.reason if term else None) or None
    if code == C.EXIT_PERMANENT:
        return "FAILED_PERMANENT", "UserError", None
    if code == C.EXIT_GATE_FAILED:
        return "FAILED_PERMANENT", "EvaluationGateFailed", None
    if code == C.EXIT_STORAGE_FULL:  # the trainer found a full bucket or disk; a retry would hit the same wall
        return "FAILED_PERMANENT", "StorageFull", None
    if reason == "OOMKilled":
        return "FAILED_RETRYABLE", "OOMKilled", "OOM"
    if pod is not None:
        if pod.status.reason == "Evicted":
            return "FAILED_RETRYABLE", "Evicted", "EVICTED"
        if pod.status.reason == "NodeLost" or (pod.metadata.deletion_timestamp and pod.status.phase != "Succeeded"):
            return "FAILED_RETRYABLE", "NodeLost", "NODE_LOST"
        if any(c.type == "DisruptionTarget" and c.status == "True" for c in (pod.status.conditions or [])):
            return "FAILED_RETRYABLE", "Evicted", "EVICTED"
    jf = _cond(job, "Failed")
    return "FAILED_RETRYABLE", reason or (jf.reason if jf else None) or "Error", "ERROR"


def compute(job, pods) -> dict:
    """job: V1Job, pods: list of V1Pod belonging to it."""
    pod = _latest_pod(pods)
    phase = pod.status.phase if pod else None
    trainer = _cs(pod.status.container_statuses, C.TRAINER) if pod else None
    term = trainer.state.terminated if trainer and trainer.state else None
    run = trainer.state.running if trainer and trainer.state else None
    started = (term and term.started_at) or (run and run.started_at) or job.status.start_time
    finished = (term and term.finished_at) or job.status.completion_time
    code = term.exit_code if term else None

    if job.metadata.deletion_timestamp:  # stop in progress (Foreground delete) or externally deleted
        return _result("CANCELLED", phase, "Stopped", code, started, finished)
    if _cond(job, "Complete"):
        return _result("SUCCEEDED", phase, None, code if code is not None else 0, started, finished)
    if _cond(job, "Failed") or phase == "Failed":
        state, reason, cls = _classify_failure(job, pod, term)
        return _result(state, phase, reason, code, started, finished or job.status.completion_time, cls)
    if pod is None:
        return _result("PENDING", None, "PodNotCreated")
    if run:
        return _result("RUNNING", phase, None, None, started)
    init = _cs(pod.status.init_container_statuses, C.FETCHER)
    if init and init.state and init.state.running:
        return _result("PREPARING", phase, "FetchingInputs")
    if phase == "Pending":
        for c in pod.status.conditions or []:
            if c.type == "PodScheduled" and c.status == "False" and c.reason == "Unschedulable":
                return _result("PENDING", phase, "Unschedulable")
        # init finished, trainer container still starting (image pull etc.)
        if init and init.state and init.state.terminated and init.state.terminated.exit_code == 0:
            return _result("PREPARING", phase, "StartingTrainer")
        return _result("PENDING", phase, "Scheduling")
    return _result("RUNNING" if phase in ("Running", "Succeeded") else "PENDING", phase, None)
