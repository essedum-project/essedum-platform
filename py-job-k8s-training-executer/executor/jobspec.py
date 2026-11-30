"""Pure rendering of a training-contract run request into Kubernetes objects.

No cluster access here, so everything is unit-testable.
"""
import json
import re
from typing import Any, Dict, Tuple

from .config import Config

PERMANENT_EXIT_CODE = 42
GPU_RESOURCE = "nvidia.com/gpu"
_NON_DNS = re.compile(r"[^a-z0-9]")


class ValidationError(ValueError):
    pass


def job_name(run_id: str, attempt: int) -> str:
    """tr-<first 8 chars of run uuid>-a<attempt>; DNS-1123 safe, < 63 chars."""
    prefix = _NON_DNS.sub("", str(run_id).lower())[:8]
    if not prefix:
        raise ValidationError("runId must contain alphanumerics")
    return f"tr-{prefix}-a{int(attempt)}"


def token_secret_name(name: str) -> str:
    return f"{name}-token"


def storage_secret_name(name: str) -> str:
    return f"{name}-creds"


def validate_request(body: Dict[str, Any]) -> None:
    required = ("runId", "attempt", "image", "entrypoint", "resources", "callbackUrl", "callbackToken")
    missing = [k for k in required if body.get(k) in (None, "", [])]
    if missing:
        raise ValidationError(f"missing fields: {', '.join(missing)}")
    if not isinstance(body["attempt"], int) or isinstance(body["attempt"], bool) or body["attempt"] < 1:
        raise ValidationError("attempt must be an integer >= 1")
    ep = body["entrypoint"]
    if not isinstance(ep, list) or not all(isinstance(x, str) for x in ep):
        raise ValidationError("entrypoint must be a list of strings")
    if not isinstance(body["resources"], dict):
        raise ValidationError("resources must be an object")
    gpus = body["resources"].get("gpus", 0)
    if not isinstance(gpus, int) or isinstance(gpus, bool) or gpus < 0:
        raise ValidationError("resources.gpus must be a non-negative integer")


def _env(name: str, value: Any) -> Dict[str, Any]:
    return {"name": name, "value": str(value)}


def _secret_env(name: str, secret: str, key: str) -> Dict[str, Any]:
    return {"name": name, "valueFrom": {"secretKeyRef": {"name": secret, "key": key}}}


def render_job(body: Dict[str, Any], cfg: Config) -> Dict[str, Any]:
    """Return a batch/v1 Job manifest (dict) for the request."""
    validate_request(body)
    run_id, attempt = body["runId"], body["attempt"]
    name = job_name(run_id, attempt)
    res = body["resources"]
    gpus = 0 if cfg.cpu_only else int(res.get("gpus", 0))
    pool = res.get("gpuPool") or str(res.get("gpuType") or cfg.default_pool).lower()
    priority = body.get("priorityClass", "normal")

    limits: Dict[str, Any] = {}
    if res.get("cpu"):
        limits["cpu"] = str(res["cpu"])
    if res.get("memory"):
        limits["memory"] = str(res["memory"])
    if gpus:
        limits[GPU_RESOURCE] = gpus

    storage_env = [
        _env("ESSEDUM_STORAGE_ENDPOINT", cfg.storage_endpoint),
        _env("ESSEDUM_STORAGE_BUCKET", cfg.storage_bucket),
        _secret_env("AWS_ACCESS_KEY_ID", storage_secret_name(name), "access_key"),
        _secret_env("AWS_SECRET_ACCESS_KEY", storage_secret_name(name), "secret_key"),
    ]
    env = [
        _env("ESSEDUM_RUN_ID", run_id),
        _env("ESSEDUM_ATTEMPT", attempt),
        _env("ESSEDUM_CALLBACK_URL", body["callbackUrl"]),
        _secret_env("ESSEDUM_CALLBACK_TOKEN", token_secret_name(name), "token"),
        *storage_env,
    ]
    if body.get("resumeFromUri"):
        env.append(_env("ESSEDUM_RESUME_FROM", body["resumeFromUri"]))
    if body.get("inputUri"):
        env.append(_env("ESSEDUM_INPUT_URI", body["inputUri"]))
    if body.get("outputUri"):
        env.append(_env("ESSEDUM_OUTPUT_URI", body["outputUri"]))
    if body.get("params") is not None:
        env.append(_env("ESSEDUM_PARAMS", json.dumps(body["params"], sort_keys=True)))
    # Read by essedum-train: project scopes storage paths and the step cache.
    if body.get("projectId") is not None:
        env.append(_env("ESSEDUM_PROJECT_ID", body["projectId"]))
    for key, env_name in (("workflow", "ESSEDUM_WORKFLOW"),
                          ("imageDigest", "ESSEDUM_IMAGE_DIGEST"),
                          ("codeCommit", "ESSEDUM_CODE_COMMIT")):
        if body.get(key):
            env.append(_env(env_name, body[key]))
    if body.get("evalGates") is not None:
        env.append(_env("ESSEDUM_EVAL_GATES", json.dumps(body["evalGates"], sort_keys=True)))

    labels = {
        "essedum/run": str(run_id),
        "essedum/attempt": str(attempt),
        "essedum/project": str(body.get("projectId", "")),
    }
    init_env = [_env("ESSEDUM_RUN_ID", run_id), *storage_env]
    if body.get("inputUri"):
        init_env.append(_env("ESSEDUM_INPUT_URI", body["inputUri"]))

    pod_spec: Dict[str, Any] = {
        "restartPolicy": "Never",
        "priorityClassName": f"{cfg.priority_class_prefix}{priority}",
        "securityContext": {"runAsNonRoot": True, "runAsUser": 1000, "fsGroup": 1000},
        "initContainers": [{
            "name": "fetch-inputs",
            "image": cfg.fetcher_image,
            "env": init_env,
            "volumeMounts": [{"name": "workspace", "mountPath": "/workspace"}],
            "securityContext": {"readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False},
        }],
        "containers": [{
            "name": "trainer",
            "image": body["image"],
            "command": body["entrypoint"],
            "env": env,
            "resources": {"limits": limits},
            "volumeMounts": [
                {"name": "workspace", "mountPath": "/workspace"},
                {"name": "tmp", "mountPath": "/tmp"},
                {"name": "dshm", "mountPath": "/dev/shm"},
            ],
            "securityContext": {"readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False,
                                "capabilities": {"drop": ["ALL"]}},
        }],
        "volumes": [
            {"name": "workspace", "emptyDir": {"sizeLimit": "200Gi"}},
            {"name": "tmp", "emptyDir": {}},
            {"name": "dshm", "emptyDir": {"medium": "Memory", "sizeLimit": "16Gi"}},
        ],
    }
    if gpus:
        pod_spec["nodeSelector"] = {cfg.gpu_pool_label: pool}
        pod_spec["tolerations"] = [{"key": GPU_RESOURCE, "operator": "Exists", "effect": "NoSchedule"}]

    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": name, "namespace": cfg.namespace, "labels": labels},
        "spec": {
            "backoffLimit": 0,  # retries are owned by ICIP, not Kubernetes
            "activeDeadlineSeconds": cfg.max_job_seconds,
            "ttlSecondsAfterFinished": cfg.ttl_after_finished,
            "podFailurePolicy": {"rules": [{
                "action": "FailJob",
                "onExitCodes": {"containerName": "trainer", "operator": "In",
                                "values": [PERMANENT_EXIT_CODE]},
            }]},
            "template": {"metadata": {"labels": labels}, "spec": pod_spec},
        },
    }


def render_secrets(name: str, cfg: Config, token: str, access_key: str,
                   secret_key: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Return (callback-token secret, storage-credentials secret).

    The executor attaches an ownerReference to the Job after creating it,
    so both are garbage-collected with the Job.
    """
    meta = {"namespace": cfg.namespace, "labels": {"essedum/job": name}}
    token_secret = {"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
                    "metadata": {**meta, "name": token_secret_name(name)},
                    "stringData": {"token": token}}
    storage_secret = {"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
                      "metadata": {**meta, "name": storage_secret_name(name)},
                      "stringData": {"access_key": access_key, "secret_key": secret_key}}
    return token_secret, storage_secret
