import json

import pytest

from executor.config import Config
from executor.jobspec import (
    GPU_RESOURCE,
    PERMANENT_EXIT_CODE,
    ValidationError,
    job_name,
    render_job,
    render_secrets,
    storage_secret_name,
    token_secret_name,
)

RUN = "8f6c1a2b-3d4e-5f60-7a8b-9c0d1e2f3a4b"


def request(**over):
    body = {
        "runId": RUN, "attempt": 1, "projectId": 42,
        "image": "essedum/train-hf:1.0",
        "entrypoint": ["python", "-m", "essedum_train.run"],
        "resources": {"gpus": 2, "gpuType": "A100", "cpu": "8", "memory": "64Gi"},
        "callbackUrl": "http://icip-service:8082/api/aip/training/internal/runs/x/events",
        "callbackToken": "tok",
        "resumeFromUri": "s3://essedum-training/42/x/ckpt/000012000/",
        "params": {"learning_rate": 0.0002, "epochs": 3},
    }
    body.update(over)
    return body


@pytest.fixture
def cfg():
    return Config()


def test_job_name_matches_contract_example():
    assert job_name(RUN, 1) == "tr-8f6c1a2b-a1"


def test_job_name_is_dns_safe_and_short():
    name = job_name("ABC-DEF-" + "x" * 80, 12)
    assert name == name.lower() and len(name) < 63
    assert all(c.isalnum() or c == "-" for c in name)


def test_job_name_rejects_empty_run_id():
    with pytest.raises(ValidationError):
        job_name("---", 1)


def test_render_job_matches_contract_spec(cfg):
    job = render_job(request(), cfg)
    assert job["apiVersion"] == "batch/v1" and job["kind"] == "Job"
    assert job["metadata"]["name"] == "tr-8f6c1a2b-a1"
    assert job["metadata"]["namespace"] == "essedum-training"
    assert job["metadata"]["labels"] == {"essedum/run": RUN, "essedum/attempt": "1",
                                         "essedum/project": "42"}
    spec = job["spec"]
    assert spec["backoffLimit"] == 0
    assert spec["activeDeadlineSeconds"] == 86400
    assert spec["ttlSecondsAfterFinished"] == 3600
    rule = spec["podFailurePolicy"]["rules"][0]
    assert rule["action"] == "FailJob"
    assert rule["onExitCodes"]["operator"] == "In"
    assert rule["onExitCodes"]["values"] == [PERMANENT_EXIT_CODE]


def test_pod_spec_gpu_scheduling_and_limits(cfg):
    pod = render_job(request(), cfg)["spec"]["template"]["spec"]
    assert pod["restartPolicy"] == "Never"
    assert pod["priorityClassName"] == "essedum-training-normal"
    assert pod["nodeSelector"] == {"essedum/gpu-pool": "a100"}
    assert {"key": GPU_RESOURCE, "operator": "Exists", "effect": "NoSchedule"} in pod["tolerations"]
    trainer = next(c for c in pod["containers"] if c["name"] == "trainer")
    assert trainer["resources"]["limits"] == {"cpu": "8", "memory": "64Gi", GPU_RESOURCE: 2}
    assert trainer["command"] == ["python", "-m", "essedum_train.run"]


def test_env_passes_references_not_secret_values(cfg):
    pod = render_job(request(), cfg)["spec"]["template"]["spec"]
    trainer = next(c for c in pod["containers"] if c["name"] == "trainer")
    env = {e["name"]: e for e in trainer["env"]}
    assert env["ESSEDUM_RUN_ID"]["value"] == RUN
    assert env["ESSEDUM_ATTEMPT"]["value"] == "1"
    assert env["ESSEDUM_RESUME_FROM"]["value"].endswith("ckpt/000012000/")
    assert env["ESSEDUM_CALLBACK_TOKEN"]["valueFrom"]["secretKeyRef"]["name"] == token_secret_name("tr-8f6c1a2b-a1")
    assert env["AWS_SECRET_ACCESS_KEY"]["valueFrom"]["secretKeyRef"]["key"] == "secret_key"
    # The raw token must never appear inline in the manifest.
    assert "tok" not in [e.get("value") for e in trainer["env"]]
    assert '"learning_rate": 0.0002' in env["ESSEDUM_PARAMS"]["value"]
    assert env["ESSEDUM_PROJECT_ID"]["value"] == "42"


def test_sdk_settings_passed_through_when_given(cfg):
    body = request(workflow="train_mod:workflow", imageDigest="sha256:abc", codeCommit="f2077564",
                   evalGates=[{"metric": "f1", "min": 0.5}])
    pod = render_job(body, cfg)["spec"]["template"]["spec"]
    env = {e["name"]: e.get("value") for e in pod["containers"][0]["env"]}
    assert env["ESSEDUM_WORKFLOW"] == "train_mod:workflow"
    assert env["ESSEDUM_IMAGE_DIGEST"] == "sha256:abc"
    assert env["ESSEDUM_CODE_COMMIT"] == "f2077564"
    assert json.loads(env["ESSEDUM_EVAL_GATES"]) == [{"metric": "f1", "min": 0.5}]


def test_sdk_settings_absent_by_default(cfg):
    pod = render_job(request(), cfg)["spec"]["template"]["spec"]
    names = {e["name"] for e in pod["containers"][0]["env"]}
    assert not names & {"ESSEDUM_WORKFLOW", "ESSEDUM_IMAGE_DIGEST", "ESSEDUM_CODE_COMMIT",
                        "ESSEDUM_EVAL_GATES"}


def test_resume_env_absent_on_first_attempt(cfg):
    pod = render_job(request(resumeFromUri=None), cfg)["spec"]["template"]["spec"]
    names = {e["name"] for c in pod["containers"] for e in c["env"]}
    assert "ESSEDUM_RESUME_FROM" not in names


def test_trainer_hardening(cfg):
    pod = render_job(request(), cfg)["spec"]["template"]["spec"]
    assert pod["securityContext"]["runAsNonRoot"] is True
    trainer = next(c for c in pod["containers"] if c["name"] == "trainer")
    sc = trainer["securityContext"]
    assert sc["readOnlyRootFilesystem"] is True
    assert sc["allowPrivilegeEscalation"] is False
    assert sc["capabilities"]["drop"] == ["ALL"]
    mounts = {m["mountPath"] for m in trainer["volumeMounts"]}
    assert {"/workspace", "/tmp", "/dev/shm"} <= mounts


def test_cpu_only_drops_gpu_limits_and_scheduling(cfg):
    cpu = Config(cpu_only=True)
    pod = render_job(request(), cpu)["spec"]["template"]["spec"]
    trainer = next(c for c in pod["containers"] if c["name"] == "trainer")
    assert GPU_RESOURCE not in trainer["resources"]["limits"]
    assert "nodeSelector" not in pod and "tolerations" not in pod


def test_priority_class_from_request(cfg):
    pod = render_job(request(priorityClass="high"), cfg)["spec"]["template"]["spec"]
    assert pod["priorityClassName"] == "essedum-training-high"


@pytest.mark.parametrize("bad", [
    {"runId": ""},
    {"attempt": 0},
    {"attempt": "1"},
    {"attempt": True},
    {"entrypoint": "python train.py"},
    {"entrypoint": [1, 2]},
    {"resources": {"gpus": -1}},
    {"resources": {"gpus": 1.5}},
    {"resources": "2 gpus"},
    {"callbackToken": None},
])
def test_invalid_requests_rejected(cfg, bad):
    with pytest.raises(ValidationError):
        render_job(request(**bad), cfg)


def test_render_secrets_hold_token_and_storage_creds(cfg):
    name = "tr-8f6c1a2b-a1"
    tok, sto = render_secrets(name, cfg, token="t0k", access_key="AK", secret_key="SK")
    assert tok["metadata"]["name"] == token_secret_name(name)
    assert tok["stringData"] == {"token": "t0k"}
    assert sto["metadata"]["name"] == storage_secret_name(name)
    assert sto["stringData"] == {"access_key": "AK", "secret_key": "SK"}
