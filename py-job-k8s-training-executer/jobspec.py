"""Request validation and Kubernetes Job / Secret construction (training contract v1)."""
import json
import re
import uuid

from kubernetes import client as k

import config as C

_QTY = re.compile(r"^\d+(\.\d+)?(m|Ki|Mi|Gi|Ti|K|M|G|T)?$")
_PRIORITIES = {"low", "normal", "high"}
_URI = re.compile(r"^s3://[A-Za-z0-9._-]+(/.*)?$")


class ValidationError(ValueError):
    pass


def job_name(run_id: str, attempt: int) -> str:
    return f"tr-{run_id.replace('-', '')[:8]}-a{attempt}"


def validate(body: dict) -> dict:
    """Return a normalised request or raise ValidationError."""
    if not isinstance(body, dict):
        raise ValidationError("body must be a JSON object")
    try:
        run_id = str(uuid.UUID(str(body.get("runId", ""))))
    except ValueError:
        raise ValidationError("runId must be a UUID")
    attempt = body.get("attempt", 1)
    if not isinstance(attempt, int) or isinstance(attempt, bool) or not 1 <= attempt <= 99:
        raise ValidationError("attempt must be an integer 1..99")
    project = str(body.get("projectId", ""))
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,63}", project):
        raise ValidationError("projectId is required (alphanumeric, _ . -, max 63)")
    entry = body.get("entrypoint") or C.DEFAULT_ENTRYPOINT
    if not (isinstance(entry, list) and entry and all(isinstance(s, str) for s in entry)):
        raise ValidationError("entrypoint must be a non-empty list of strings")
    params = body.get("params") or {}
    if not isinstance(params, dict):
        raise ValidationError("params must be an object")
    res = body.get("resources") or {}
    gpu = res.get("gpu", 0)
    if not isinstance(gpu, int) or isinstance(gpu, bool) or not 0 <= gpu <= 64:
        raise ValidationError("resources.gpu must be an integer 0..64")
    for key in ("cpu", "memory", "workspaceSize", "shmSize"):
        if key in res and not _QTY.match(str(res[key])):
            raise ValidationError(f"resources.{key} is not a valid Kubernetes quantity")
    priority = res.get("priority", "normal")
    if priority not in _PRIORITIES:
        raise ValidationError(f"resources.priority must be one of {sorted(_PRIORITIES)}")
    if gpu and not res.get("gpuPool"):
        raise ValidationError("resources.gpuPool is required when gpu > 0")
    for key in ("inputUri", "outputUri", "resumeCheckpointUri"):
        if body.get(key) and not _URI.match(body[key]):
            raise ValidationError(f"{key} must be an s3:// URI")
    cb = body.get("callbackUrl", "")
    if not re.match(r"^https?://", cb):
        raise ValidationError("callbackUrl must be an http(s) URL")
    return {
        "run_id": run_id, "attempt": attempt, "project": project,
        "image": body.get("image") or C.DEFAULT_IMAGE, "entrypoint": entry, "params": params,
        "gpu": gpu, "gpu_pool": res.get("gpuPool"), "cpu": str(res.get("cpu", "4")),
        "memory": str(res.get("memory", "16Gi")), "workspace": str(res.get("workspaceSize", C.WORKSPACE_SIZE)),
        "shm": str(res.get("shmSize", C.SHM_SIZE)), "priority": priority,
        "input_uri": body.get("inputUri", ""), "output_uri": body.get("outputUri", ""),
        "resume_uri": body.get("resumeCheckpointUri", ""), "callback_url": cb,
        "callback_token": body.get("callbackToken", ""),
    }


def _env(name, value):
    return k.V1EnvVar(name=name, value=str(value))


def build_secrets(req: dict, name: str, labels: dict, token: str):
    """Callback-token/params secret (referenced by env) and storage-credentials secret (mounted)."""
    meta = lambda n: k.V1ObjectMeta(name=n, namespace=C.NAMESPACE, labels=labels)
    run_secret = k.V1Secret(metadata=meta(f"{name}-token"), type="Opaque",
                            string_data={"token": token, "params": json.dumps(req["params"])})
    storage = k.V1Secret(metadata=meta(f"{name}-storage"), type="Opaque", string_data={
        "AWS_ACCESS_KEY_ID": C.STORAGE_ACCESS_KEY, "AWS_SECRET_ACCESS_KEY": C.STORAGE_SECRET_KEY,
        "AWS_ENDPOINT_URL": C.STORAGE_ENDPOINT, "AWS_DEFAULT_REGION": C.STORAGE_REGION})
    return run_secret, storage


def build_job(req: dict, name: str, labels: dict) -> k.V1Job:
    ws_mounts = [k.V1VolumeMount(name="workspace", mount_path="/workspace")]
    storage_mount = k.V1VolumeMount(name="storage-creds", mount_path="/var/run/essedum/storage", read_only=True)

    def secret_env(var, secret, key):
        return k.V1EnvVar(name=var, value_from=k.V1EnvVarSource(
            secret_key_ref=k.V1SecretKeySelector(name=secret, key=key)))

    base_env = [
        _env("ESSEDUM_RUN_ID", req["run_id"]), _env("ESSEDUM_ATTEMPT", req["attempt"]),
        _env("ESSEDUM_PROJECT", req["project"]), _env("ESSEDUM_STORAGE_BUCKET", C.STORAGE_BUCKET),
        _env("ESSEDUM_INPUT_URI", req["input_uri"]), _env("ESSEDUM_OUTPUT_URI", req["output_uri"]),
        _env("ESSEDUM_CALLBACK_URL", req["callback_url"]),
    ]
    if req["resume_uri"]:
        base_env.append(_env("ESSEDUM_RESUME_FROM", req["resume_uri"]))
    base_env += [secret_env("ESSEDUM_CALLBACK_TOKEN", f"{name}-token", "token"),
                 secret_env("ESSEDUM_PARAMS", f"{name}-token", "params")]
    storage_env = [secret_env(v, f"{name}-storage", v) for v in
                   ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_ENDPOINT_URL", "AWS_DEFAULT_REGION")]

    limits = {"cpu": req["cpu"], "memory": req["memory"]}
    if req["gpu"]:
        limits["nvidia.com/gpu"] = str(req["gpu"])

    init = k.V1Container(name=C.FETCHER, image=C.FETCHER_IMAGE, env=base_env + storage_env,
                         volume_mounts=ws_mounts + [storage_mount])
    trainer = k.V1Container(
        name=C.TRAINER, image=req["image"], command=req["entrypoint"], env=base_env + storage_env,
        resources=k.V1ResourceRequirements(limits=limits),
        volume_mounts=ws_mounts + [k.V1VolumeMount(name="dshm", mount_path="/dev/shm"), storage_mount])
    volumes = [
        k.V1Volume(name="workspace", empty_dir=k.V1EmptyDirVolumeSource(size_limit=req["workspace"])),
        k.V1Volume(name="dshm", empty_dir=k.V1EmptyDirVolumeSource(medium="Memory", size_limit=req["shm"])),
        k.V1Volume(name="storage-creds", secret=k.V1SecretVolumeSource(secret_name=f"{name}-storage")),
    ]
    pod_spec = k.V1PodSpec(
        restart_policy="Never", priority_class_name=f"{C.PRIORITY_PREFIX}{req['priority']}",
        init_containers=[init], containers=[trainer], volumes=volumes,
        image_pull_secrets=[k.V1LocalObjectReference(name=C.IMAGE_PULL_SECRET)] if C.IMAGE_PULL_SECRET else None)
    if req["gpu"]:
        pod_spec.node_selector = {C.GPU_POOL_LABEL: req["gpu_pool"]}
        pod_spec.tolerations = [k.V1Toleration(key="nvidia.com/gpu", operator="Exists", effect="NoSchedule")]
    return k.V1Job(
        api_version="batch/v1", kind="Job",
        metadata=k.V1ObjectMeta(name=name, namespace=C.NAMESPACE, labels=labels),
        spec=k.V1JobSpec(
            backoff_limit=0,  # retries are owned by ICIP
            active_deadline_seconds=C.ACTIVE_DEADLINE, ttl_seconds_after_finished=C.TTL_AFTER_FINISHED,
            pod_failure_policy=k.V1PodFailurePolicy(rules=[k.V1PodFailurePolicyRule(
                action="FailJob", on_exit_codes=k.V1PodFailurePolicyOnExitCodesRequirement(
                    operator="In", values=[C.EXIT_PERMANENT], container_name=C.TRAINER))]),
            template=k.V1PodTemplateSpec(metadata=k.V1ObjectMeta(labels=labels), spec=pod_spec)))
