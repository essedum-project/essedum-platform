import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import jobspec  # noqa: E402
import reconciler  # noqa: E402
import status  # noqa: E402
from kubernetes.client.rest import ApiException  # noqa: E402

RUN = "8f6c1a2b-1111-4222-8333-444455556666"
BODY = {"runId": RUN, "attempt": 1, "projectId": "42", "callbackUrl": "http://icip:8082/x",
        "resources": {"gpu": 2, "gpuPool": "a100", "cpu": "8", "memory": "64Gi"},
        "resumeCheckpointUri": "s3://essedum-training/42/r/ckpt/000012000/"}
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_name_and_validation():
    assert jobspec.job_name(RUN, 1) == "tr-8f6c1a2b-a1"
    for bad in ({**BODY, "runId": "x"}, {**BODY, "attempt": 0}, {**BODY, "callbackUrl": "ftp://x"},
                {**BODY, "resources": {"gpu": 1}}, {**BODY, "resources": {"cpu": "lots"}},
                {**BODY, "inputUri": "http://x"}):
        with pytest.raises(jobspec.ValidationError):
            jobspec.validate(bad)


def test_job_spec_matches_contract():
    req = jobspec.validate(BODY)
    name = jobspec.job_name(RUN, 1)
    job = jobspec.build_job(req, name, {"essedum/run": RUN})
    s = job.spec
    assert (s.backoff_limit, s.active_deadline_seconds, s.ttl_seconds_after_finished) == (0, 86400, 3600)
    assert s.pod_failure_policy.rules[0].on_exit_codes.values == [42]
    pod = s.template.spec
    assert pod.node_selector == {"essedum/gpu-pool": "a100"}
    assert pod.priority_class_name == "essedum-training-normal"
    t = pod.containers[0]
    assert t.resources.limits["nvidia.com/gpu"] == "2"
    env = {e.name: e for e in t.env}
    assert env["ESSEDUM_RESUME_FROM"].value.endswith("000012000/")
    assert env["ESSEDUM_CALLBACK_TOKEN"].value_from.secret_key_ref.name == f"{name}-token"
    assert pod.init_containers[0].name == "fetch-inputs"
    assert {v.name for v in pod.volumes} >= {"workspace", "dshm"}


def _pod(phase="Running", trainer=None, init=None, reason=None, conds=None, deleted=None, t=0):
    cs = [NS(name="trainer", state=trainer)] if trainer else []
    ics = [NS(name="fetch-inputs", state=init)] if init else []
    return NS(metadata=NS(creation_timestamp=datetime.fromtimestamp(1e9 + t, timezone.utc), deletion_timestamp=deleted),
              status=NS(phase=phase, reason=reason, container_statuses=cs, init_container_statuses=ics,
                        conditions=conds or []))


def _job(conds=(), deleted=None):
    return NS(metadata=NS(name="tr-8f6c1a2b-a1", deletion_timestamp=deleted),
              status=NS(conditions=[NS(type=c, status="True", reason=None) for c in conds], start_time=NOW, completion_time=None))


def _term(code, reason=None):
    return NS(running=None, terminated=NS(exit_code=code, reason=reason, started_at=NOW, finished_at=NOW))


@pytest.mark.parametrize("job,pods,state,reason", [
    (_job(), [_pod("Pending", conds=[NS(type="PodScheduled", status="False", reason="Unschedulable")])], "PENDING", "Unschedulable"),
    (_job(), [_pod("Pending", init=NS(running=NS(), terminated=None))], "PREPARING", "FetchingInputs"),
    (_job(), [_pod(trainer=NS(running=NS(started_at=NOW), terminated=None))], "RUNNING", None),
    (_job(["Complete"]), [_pod("Succeeded", trainer=_term(0))], "SUCCEEDED", None),
    (_job(["Failed"]), [_pod("Failed", trainer=_term(42))], "FAILED_PERMANENT", "UserError"),
    (_job(["Failed"]), [_pod("Failed", trainer=_term(43))], "FAILED_PERMANENT", "EvaluationGateFailed"),
    (_job(["Failed"]), [_pod("Failed", trainer=_term(1))], "FAILED_RETRYABLE", "Error"),
    (_job(["Failed"]), [_pod("Failed", trainer=_term(137, "OOMKilled"))], "FAILED_RETRYABLE", "OOMKilled"),
    (_job(["Failed"]), [_pod("Failed", reason="Evicted")], "FAILED_RETRYABLE", "Evicted"),
    (_job(["Failed"]), [_pod("Failed", reason="NodeLost")], "FAILED_RETRYABLE", "NodeLost"),
    (_job(deleted=NOW), [_pod()], "CANCELLED", "Stopped"),
])
def test_status_mapping(job, pods, state, reason):
    r = status.compute(job, pods)
    assert r["state"] == state and r["reason"] == reason


def test_oom_class_and_exit_code():
    r = status.compute(_job(["Failed"]), [_pod("Failed", trainer=_term(137, "OOMKilled"))])
    assert r["failureClass"] == "OOM" and r["exitCode"] == 137


def test_reconciler_posts_and_survives_icip_down(monkeypatch):
    monkeypatch.setattr(reconciler.C, "ICIP_BASE_URL", "http://icip")
    job = _job()
    job.metadata.labels = {"essedum/run": RUN, "essedum/attempt": "1"}
    svc = NS(list_runs=lambda: [(job, {"state": "RUNNING", "reason": None})])
    calls = []

    class S:
        def post(self, url, json, headers, timeout):
            calls.append((url, json))
            return NS(raise_for_status=lambda: None)
    assert reconciler.reconcile_once(svc, S()) == 1
    assert calls[0][0].endswith(f"/runs/{RUN}/events") and calls[0][1]["idempotencyKey"].startswith(RUN)

    class Down:
        def post(self, *a, **k):
            raise ConnectionError()
    assert reconciler.reconcile_once(svc, Down()) == 0


def test_create_idempotent_and_secret_ownership():
    import k8s_service
    created = {"secrets": [], "patched": []}

    class Batch:
        exists = False

        def read_namespaced_job(self, n, ns):
            if not self.exists:
                raise ApiException(status=404)
        def create_namespaced_job(self, ns, job):
            self.exists = True
            return NS(metadata=NS(uid="uid-1"))

    class Core:
        def create_namespaced_secret(self, ns, s): created["secrets"].append(s.metadata.name)
        def patch_namespaced_secret(self, n, ns, body): created["patched"].append((n, body))

    svc = k8s_service.K8sService(Batch(), Core())
    req = jobspec.validate(BODY)
    r = svc.create_run(req)
    assert r["created"] and r["taskId"] == "tr-8f6c1a2b-a1" and r["callbackToken"]
    assert len(created["patched"]) == 2
    assert created["patched"][0][1]["metadata"]["ownerReferences"][0]["uid"] == "uid-1"
    assert svc.create_run(req)["created"] is False


def test_http_endpoints(monkeypatch):
    import app as appmod
    fake = NS(status=lambda t: {"state": "RUNNING"}, capacity=lambda: {"pools": []},
              health=lambda: {"ok": False}, stop=lambda t: None)
    monkeypatch.setattr(appmod, "_svc", fake)
    c = appmod.app.test_client()
    assert c.get("/training/runs/tr-8f6c1a2b-a1/status").json == {"state": "RUNNING"}
    assert c.get("/training/runs/bad/status").status_code == 400
    assert c.post("/training/runs/tr-8f6c1a2b-a1/stop").status_code == 202
    assert c.get("/capacity").status_code == 200
    assert c.get("/health").status_code == 503
    assert c.post("/training/runs", json={"runId": "x"}).status_code == 422
