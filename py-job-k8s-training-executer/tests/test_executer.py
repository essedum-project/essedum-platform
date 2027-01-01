import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import jobspec  # noqa: E402
import status  # noqa: E402
from kubernetes.client.rest import ApiException  # noqa: E402

RUN = "8f6c1a2b-1111-4222-8333-444455556666"
TOKEN = "t" * 43
# Same shape as ICIP's K8sGpuExecutorClient / AdmissionScheduler.buildRequest sends.
BODY = {
    "runId": RUN, "attempt": 1, "projectId": 42, "image": "essedum/train-hf:1.0",
    "entrypoint": ["python", "-m", "essedum_train.run"], "params": {"learning_rate": 0.0002},
    "resources": {"gpus": 2, "gpuType": "A100", "cpu": "8", "memory": "64Gi"},
    "nodeSelector": {"essedum/gpu-pool": "a100"}, "priority": 50,
    "dataset": {"id": "ds-cell-kpi", "version": "2026-11-10"},
    "outputUri": "s3://essedum-training/42/" + RUN + "/",
    "resumeCheckpointUri": "s3://essedum-training/42/r/ckpt/000012000/",
    "callbackUrl": "http://icip-service:8082/api/aip/training/internal/runs/" + RUN + "/events",
    "callbackToken": TOKEN,
}
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_name_and_validation():
    assert jobspec.job_name(RUN, 1) == "tr-8f6c1a2b-a1"
    assert jobspec.validate(BODY)["gpus"] == 2
    bad_cases = [
        {"runId": "x"},
        {"attempt": 0},
        {"callbackUrl": "ftp://x"},
        {"callbackToken": "short"},
        {"callbackToken": None},
        {"resources": {"gpus": 1}, "nodeSelector": {}},          # GPU run without a pool selector
        {"resources": {"cpu": "lots"}},
        {"resumeCheckpointUri": "http://x"},
        {"priority": 101},
        {"entrypoint": "python -m x"},                             # must be a list
    ]
    for patch in bad_cases:
        with pytest.raises(jobspec.ValidationError):
            jobspec.validate({**BODY, **patch})


def test_priority_maps_to_priority_class():
    assert jobspec.priority_class(90) == "essedum-training-high"
    assert jobspec.priority_class(50) == "essedum-training-normal"
    assert jobspec.priority_class(10) == "essedum-training-low"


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
    assert t.command == ["python", "-m", "essedum_train.run"]
    assert t.resources.limits["nvidia.com/gpu"] == "2"
    env = {e.name: e for e in t.env}
    assert env["ESSEDUM_RESUME_FROM"].value.endswith("000012000/")
    assert env["ESSEDUM_DATASET_ID"].value == "ds-cell-kpi"
    assert env["ESSEDUM_CALLBACK_TOKEN"].value_from.secret_key_ref.name == f"{name}-token"
    assert pod.init_containers[0].name == "fetch-inputs"
    assert {v.name for v in pod.volumes} >= {"workspace", "dshm"}


def test_cpu_job_has_no_gpu_selector_or_toleration():
    body = {**BODY, "resources": {"cpu": "2", "memory": "4Gi"}, "nodeSelector": {}}
    job = jobspec.build_job(jobspec.validate(body), jobspec.job_name(RUN, 1), {})
    assert job.spec.template.spec.tolerations is None
    assert job.spec.template.spec.node_selector is None


def pipeline_body(mode="SDK"):
    root = BODY["outputUri"] + "snapshot/"
    pipeline = {"name": "my-training", "entrypoint": "train.py:main" if mode == "SDK" else "train.py",
                "mode": mode, "codeUri": root + "code/", "inputUri": root + "inputs/", "datasetFile": "data.json"}
    return {**BODY, "pipeline": pipeline, "inputUri": pipeline["inputUri"],
            "resumeCheckpointUri": BODY["resumeCheckpointUri"] if mode == "SDK" else None}


def test_pipeline_job_uses_saved_code_and_data_without_changing_template_job():
    body = pipeline_body()
    job = jobspec.build_job(jobspec.validate(body), "pipeline", {})
    pod = job.spec.template.spec
    trainer = pod.containers[0]
    assert trainer.command == ["python", "-m", "essedum_train.pipeline", "SDK", "train.py:main"]
    assert trainer.working_dir == "/workspace/code"
    assert pod.security_context.fs_group == 10001
    env = {v.name: v.value for v in trainer.env}
    assert env["ESSEDUM_DATASET_PATH"] == "/workspace/inputs/data.json"
    assert env["ESSEDUM_RESUME_FROM"] == BODY["resumeCheckpointUri"]
    assert {v.name: v.value for v in pod.init_containers[0].env}["ESSEDUM_CODE_URI"] == body["pipeline"]["codeUri"]


@pytest.mark.parametrize("patch", [
    {"entrypoint": "../train.py:main"}, {"entrypoint": "/train.py:main"},
    {"entrypoint": "train.py:not-a-function"}, {"codeUri": "s3://essedum-training/99/other/code/"},
    {"codeUri": BODY["outputUri"] + "snapshot/../../other/"}, {"datasetFile": "../data.json"},
    {"mode": "SHELL"}, {"name": None}, {"inputUri": None},
])
def test_pipeline_validation_rejects_bad_paths_and_cross_project_sources(patch):
    body = pipeline_body()
    body["pipeline"] = {**body["pipeline"], **patch}
    with pytest.raises(jobspec.ValidationError):
        jobspec.validate(body)


def test_script_retries_are_not_checkpoint_resumes():
    body = pipeline_body("SCRIPT")
    assert jobspec.validate(body)["entrypoint"][-2:] == ["SCRIPT", "train.py"]
    with pytest.raises(jobspec.ValidationError):
        jobspec.validate({**body, "resumeCheckpointUri": BODY["resumeCheckpointUri"]})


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
    (_job(["Failed"]), [_pod("Failed", trainer=_term(44))], "FAILED_PERMANENT", "StorageFull"),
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


def test_capacity_totals_and_pools():
    import k8s_service

    def node(name, pool, gpus):
        return NS(metadata=NS(name=name, labels={"essedum/gpu-pool": pool, "nvidia.com/gpu.product": "A100"}),
                  status=NS(allocatable={"nvidia.com/gpu": str(gpus)}))

    def pod(node_name, gpus):
        return NS(spec=NS(node_name=node_name, containers=[
            NS(resources=NS(limits={"nvidia.com/gpu": str(gpus)}))]))

    class Core:
        def list_node(self, label_selector):
            return NS(items=[node("n1", "a100", 8), node("n2", "a100", 8)])

        def list_pod_for_all_namespaces(self, field_selector):
            return NS(items=[pod("n1", 3)])

    out = k8s_service.K8sService(batch=object(), core=Core())._compute_capacity()
    assert out["totalGpus"] == 16 and out["freeGpus"] == 13
    assert out["pools"][0]["pool"] == "a100" and out["pools"][0]["used"] == 3


def test_cluster_info_nodes_pools_and_server():
    import k8s_service

    def node(name, labels, alloc, ready="True"):
        return NS(metadata=NS(name=name, labels=labels), spec=NS(unschedulable=None),
                  status=NS(allocatable=alloc, conditions=[NS(type="Ready", status=ready)],
                            node_info=NS(kubelet_version="v1.30.3", os_image="Ubuntu 22.04",
                                         container_runtime_version="containerd://1.7")))

    def pod(node_name, cpu, mem, gpus=0):
        return NS(spec=NS(node_name=node_name, containers=[NS(resources=NS(
            requests={"cpu": cpu, "memory": mem}, limits={"nvidia.com/gpu": str(gpus)} if gpus else {}))]))

    class Core:
        def list_node(self):
            return NS(items=[
                node("aks-gpu-1", {"kubernetes.azure.com/agentpool": "gpupool", "nvidia.com/gpu.product": "Tesla-T4",
                                   "node.kubernetes.io/instance-type": "Standard_NC4as_T4_v3"},
                     {"cpu": "3860m", "memory": "28Gi", "nvidia.com/gpu": "1"}),
                node("aks-sys-1", {"kubernetes.azure.com/agentpool": "system"}, {"cpu": "2", "memory": "8Gi"}, "False"),
            ])

        def list_pod_for_all_namespaces(self, field_selector):
            return NS(items=[pod("aks-gpu-1", "500m", "2Gi", 1), pod(None, "1", "1Gi")])

    version = NS(get_code=lambda: NS(git_version="v1.30.3", platform="linux/amd64"))
    out = k8s_service.K8sService(batch=object(), core=Core(), version=version,
                                 api_host="https://aks.example:443")._compute_cluster_info()
    assert out["server"]["version"] == "v1.30.3" and out["server"]["apiServer"] == "https://aks.example:443"
    assert (out["nodeCount"], out["readyNodes"], out["totalGpus"], out["freeGpus"]) == (2, 1, 1, 0)
    assert out["gpuTypes"] == ["Tesla-T4"]
    gpu = next(p for p in out["pools"] if p["pool"] == "gpupool")
    assert gpu["gpusUsed"] == 1 and gpu["cpu"] == 3.86 and gpu["instanceType"] == "Standard_NC4as_T4_v3"
    assert out["nodes"][0]["cpuRequested"] == 0.5 and out["nodes"][0]["memoryRequestedGi"] == 2.0


def test_cluster_info_usage_cpu_memory_and_vram():
    import k8s_service

    gpu_node = NS(metadata=NS(name="g1", labels={"nvidia.com/gpu.memory": "16384"}), spec=NS(unschedulable=None),
                  status=NS(allocatable={"cpu": "4", "memory": "16Gi", "nvidia.com/gpu": "2"},
                            conditions=[NS(type="Ready", status="True")], node_info=None))

    class Core:
        def list_node(self):
            return NS(items=[gpu_node])

        def list_pod_for_all_namespaces(self, field_selector):
            return NS(items=[])

    class Custom:
        def list_cluster_custom_object(self, group, version, plural):
            assert (group, plural) == ("metrics.k8s.io", "nodes")
            return {"items": [{"usage": {"cpu": "1500000000n", "memory": "4Gi"}},
                              {"usage": {"cpu": "500m", "memory": "2Gi"}}]}

    out = k8s_service.K8sService(batch=object(), core=Core(), custom=Custom())._compute_cluster_info()
    assert out["usage"] == {"cpuUsedCores": 2.0, "memoryUsedGi": 6.0, "gpuVramTotalGi": 32.0, "gpuVramUsedGi": None}


def test_cluster_info_usage_unavailable_is_null_not_zero():
    import k8s_service

    class Core:
        def list_node(self):
            return NS(items=[])

        def list_pod_for_all_namespaces(self, field_selector):
            return NS(items=[])

    class Custom:
        def list_cluster_custom_object(self, *a):
            raise RuntimeError("metrics-server not installed")

    out = k8s_service.K8sService(batch=object(), core=Core(), custom=Custom())._compute_cluster_info()
    assert out["usage"] == {"cpuUsedCores": None, "memoryUsedGi": None, "gpuVramTotalGi": None, "gpuVramUsedGi": None}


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
        def create_namespaced_secret(self, ns, s):
            created["secrets"].append(s.metadata.name)

        def patch_namespaced_secret(self, n, ns, body):
            created["patched"].append((n, body))

    svc = k8s_service.K8sService(Batch(), Core())
    req = jobspec.validate(BODY)
    r = svc.create_run(req)
    assert r == {"taskId": "tr-8f6c1a2b-a1", "created": True}
    assert len(created["patched"]) == 2
    assert created["patched"][0][1]["metadata"]["ownerReferences"][0]["uid"] == "uid-1"
    assert svc.create_run(req)["created"] is False


def test_http_contract_and_auth(monkeypatch):
    import app as appmod
    fake = NS(status=lambda t: {"state": "RUNNING"}, capacity=lambda: {"totalGpus": 0, "freeGpus": 0, "pools": []},
              health=lambda: {"ok": False}, stop=lambda t: None,
              create_run=lambda req: {"taskId": "tr-8f6c1a2b-a1", "created": True})
    monkeypatch.setattr(appmod, "_svc", fake)
    monkeypatch.setattr(appmod.C, "API_TOKEN", "secret-token-for-tests")
    c = appmod.app.test_client()
    auth = {"Authorization": "Bearer secret-token-for-tests"}

    assert c.get("/training/runs/tr-8f6c1a2b-a1/status").status_code == 401
    assert c.get("/training/runs/tr-8f6c1a2b-a1/status", headers=auth).json == {"state": "RUNNING"}
    assert c.get("/training/runs/bad/status", headers=auth).status_code == 400
    assert c.post("/training/runs/tr-8f6c1a2b-a1/stop", headers=auth).status_code == 202
    assert c.get("/capacity", headers=auth).json["freeGpus"] == 0
    assert c.get("/health").status_code == 503
    assert c.post("/training/runs", json={"runId": "x"}, headers=auth).status_code == 422
    resp = c.post("/training/runs", json=BODY, headers=auth)
    assert resp.status_code == 201 and resp.json == {"taskId": "tr-8f6c1a2b-a1"}


def test_list_tasks_returns_labelled_jobs():
    import k8s_service
    created = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    job = NS(metadata=NS(name="tr-8f6c1a2b-a1", labels={"essedum/run": RUN, "essedum/attempt": "1"},
                         creation_timestamp=created))

    class Batch:
        def list_namespaced_job(self, ns, label_selector):
            assert label_selector == "essedum/run"
            return NS(items=[job])

    out = k8s_service.K8sService(batch=Batch(), core=object()).list_tasks()
    assert out == [{"taskId": "tr-8f6c1a2b-a1", "runId": RUN, "attempt": 1, "createdAt": "2026-01-01T12:00:00Z"}]


def test_auth_fails_closed_without_configured_token(monkeypatch):
    import app as appmod
    monkeypatch.setattr(appmod.C, "API_TOKEN", "")
    c = appmod.app.test_client()
    assert c.get("/capacity", headers={"Authorization": "Bearer "}).status_code == 503
    assert c.get("/health").status_code in (200, 503)  # health is not behind the token


def test_auth_disabled_flag_allows_unauthenticated_calls(monkeypatch):
    import app as appmod
    monkeypatch.setattr(appmod.C, "API_TOKEN", "")
    monkeypatch.setattr(appmod.C, "AUTH_DISABLED", True)

    class Stub:
        def capacity(self):
            return {"totalGpus": 0, "freeGpus": 0, "pools": []}

    monkeypatch.setattr(appmod, "svc", lambda: Stub())
    c = appmod.app.test_client()
    assert c.get("/capacity").status_code == 200  # no Authorization header, no configured token
