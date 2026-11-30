from executor.status import (
    FAILED_PERMANENT,
    FAILED_RETRYABLE,
    PENDING,
    PREPARING,
    RUNNING,
    SUCCEEDED,
    map_status,
)


def job(conds=None, start="2026-11-16T09:00:00Z"):
    return {"status": {"startTime": start, "conditions": conds or []}}


def cond(t, reason=None):
    c = {"type": t, "status": "True", "lastTransitionTime": "2026-11-16T10:00:00Z"}
    if reason:
        c["reason"] = reason
    return c


def pod(phase="Running", init_running=False, trainer=None, conditions=None, reason=None):
    p = {"phase": phase, "conditions": conditions or [], "containerStatuses": [],
         "initContainerStatuses": []}
    if reason:
        p["reason"] = reason
    if init_running:
        p["initContainerStatuses"] = [{"name": "fetch-inputs", "state": {"running": {}}}]
    if trainer is not None:
        p["containerStatuses"] = [{"name": "trainer", "state": trainer}]
    return p


def test_no_pod_yet_is_pending():
    assert map_status(job(), None)["state"] == PENDING


def test_unschedulable_pod_reason():
    p = pod(phase="Pending", conditions=[
        {"type": "PodScheduled", "status": "False", "reason": "Unschedulable"}])
    out = map_status(job(), {"status": p})
    assert out["state"] == PENDING and out["reason"] == "Unschedulable"


def test_init_container_running_is_preparing():
    assert map_status(job(), {"status": pod(phase="Pending", init_running=True)})["state"] == PREPARING


def test_trainer_running():
    out = map_status(job(), {"status": pod(trainer={"running": {}})})
    assert out["state"] == RUNNING


def test_job_complete_is_succeeded():
    out = map_status(job([cond("Complete")]), {"status": pod(phase="Succeeded")})
    assert out["state"] == SUCCEEDED
    assert out["startedAt"] == "2026-11-16T09:00:00Z"


def test_exit_42_is_permanent_without_retry():
    p = pod(phase="Failed", trainer={"terminated": {"exitCode": 42, "reason": "Error"}})
    out = map_status(job([cond("Failed", "PodFailurePolicy")]), {"status": p})
    assert out["state"] == FAILED_PERMANENT and out["exitCode"] == 42


def test_pod_failure_policy_reason_is_permanent():
    out = map_status(job([cond("Failed", "PodFailurePolicy")]), {"status": pod(phase="Failed")})
    assert out["state"] == FAILED_PERMANENT


def test_other_nonzero_exit_is_retryable():
    p = pod(phase="Failed", trainer={"terminated": {"exitCode": 1, "reason": "Error"}})
    out = map_status(job([cond("Failed", "BackoffLimitExceeded")]), {"status": p})
    assert out["state"] == FAILED_RETRYABLE and out["exitCode"] == 1


def test_oom_is_retryable_with_reason():
    p = pod(phase="Failed", trainer={"terminated": {"exitCode": 137, "reason": "OOMKilled"}})
    out = map_status(job([cond("Failed")]), {"status": p})
    assert out["state"] == FAILED_RETRYABLE and out["reason"] == "OOM"


def test_evicted_pod_is_retryable_with_reason():
    p = pod(phase="Failed", reason="Evicted")
    out = map_status(job([cond("Failed")]), {"status": p})
    assert out["state"] == FAILED_RETRYABLE and out["reason"] == "EVICTED"


def test_deadline_exceeded_is_retryable():
    out = map_status(job([cond("Failed", "DeadlineExceeded")]), {"status": pod(phase="Failed")})
    assert out["state"] == FAILED_RETRYABLE and out["reason"] == "DEADLINE_EXCEEDED"

