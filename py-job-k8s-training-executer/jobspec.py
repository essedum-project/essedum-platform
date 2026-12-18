"""Request validation and Kubernetes Job / Secret construction (training contract v1).

Request body is the one ICIP's K8sGpuExecutorClient sends (AdmissionScheduler.buildRequest):
  runId, attempt, projectId, image, entrypoint[], params{}, resources{gpus, gpuType, cpu, memory},
  nodeSelector{}, priority (0-100), dataset{id, version}, inputUri, outputUri, resumeCheckpointUri,
  callbackUrl, callbackToken.
"""
import json
import re
import uuid

from kubernetes import client as k

import config as C

_QTY = re.compile(r"^\d+(\.\d+)?(m|Ki|Mi|Gi|Ti|K|M|G|T)?$")
_URI = re.compile(r"^s3://[A-Za-z0-9._-]+(/.*)?$")
_LABEL_KEY = re.compile(r"^[A-Za-z0-9._/-]{1,253}$")


class ValidationError(ValueError):
    pass


def job_name(run_id: str, attempt: int) -> str:
    return f"tr-{run_id.replace('-', '')[:8]}-a{attempt}"


def priority_class(priority: int) -> str:
    """Design: priority 0-100 is capped by ICIP; the executor only maps it onto the three PriorityClasses."""
    if priority >= 75:
        return f"{C.PRIORITY_PREFIX}high"
    if priority < 25:
        return f"{C.PRIORITY_PREFIX}low"
    return f"{C.PRIORITY_PREFIX}normal"


def _int_in(value, lo, hi, name):
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise ValidationError(f"{name} must be an integer {lo}..{hi}")
    return value


def validate(body: dict) -> dict:
    """Return a normalised request or raise ValidationError."""
    if not isinstance(body, dict):
        raise ValidationError("body must be a JSON object")
    try:
        run_id = str(uuid.UUID(str(body.get("runId", ""))))
    except ValueError:
        raise ValidationError("runId must be a UUID")
    attempt = _int_in(body.get("attempt", 1), 1, 99, "attempt")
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
    if not isinstance(res, dict):
        raise ValidationError("resources must be an object")
    gpus = _int_in(res.get("gpus", 0), 0, 64, "resources.gpus")
    for key in ("cpu", "memory"):
        if key in res and not _QTY.match(str(res[key])):
            raise ValidationError(f"resources.{key} is not a valid Kubernetes quantity")
    node_selector = body.get("nodeSelector") or {}
    if not isinstance(node_selector, dict) or not all(
            isinstance(k_, str) and _LABEL_KEY.match(k_) and isinstance(v, str) for k_, v in node_selector.items()):
        raise ValidationError("nodeSelector must be an object of string label keys and values")
    if gpus and not node_selector:
        raise ValidationError("nodeSelector (the GPU pool label from the compute target) is required when gpus > 0")
    priority = _int_in(body.get("priority", 50), 0, 100, "priority")
    for key in ("inputUri", "outputUri", "resumeCheckpointUri"):
        if body.get(key) and not _URI.match(body[key]):
            raise ValidationError(f"{key} must be an s3:// URI")
    cb = body.get("callbackUrl", "")
    if not isinstance(cb, str) or not re.match(r"^https?://", cb):
        raise ValidationError("callbackUrl must be an http(s) URL")
    token = body.get("callbackToken", "")
    if not isinstance(token, str) or len(token) < 32:
        raise ValidationError("callbackToken is required (at least 32 characters, issued by ICIP)")
    dataset = body.get("dataset") or {}
    if not isinstance(dataset, dict):
        raise ValidationError("dataset must be an object")
    return {
        "run_id": run_id, "attempt": attempt, "project": project,
        "image": body.get("image") or C.DEFAULT_IMAGE, "entrypoint": entry, "params": params,
        "gpus": gpus, "node_selector": node_selector, "gpu_type": str(res.get("gpuType", "")),
        "cpu": str(res.get("cpu", "4")), "memory": str(res.get("memory", "16Gi")),
        "workspace": str(res.get("workspaceSize", C.WORKSPACE_SIZE)), "shm": str(res.get("shmSize", C.SHM_SIZE)),
        "priority": priority, "dataset_id": str(dataset.get("id") or ""), "dataset_version": str(dataset.get("version") or ""),
        # Java sends null for absent optional fields; normalise so the pod never receives the text "None".
        "input_uri": body.get("inputUri") or "", "output_uri": body.get("outputUri") or "",
        "resume_uri": body.get("resumeCheckpointUri") or "", "callback_url": cb, "callback_token": token,
    }


def _env(name, value):
    return k.V1EnvVar(name=name, value=str(value))


def build_secrets(req: dict, name: str, labels: dict):
    """Callback-token/params secret (referenced by env) and storage-credentials secret (mounted)."""
    meta = lambda n: k.V1ObjectMeta(name=n, namespace=C.NAMESPACE, labels=labels)
    run_secret = k.V1Secret(metadata=meta(f"{name}-token"), type="Opaque",
                            string_data={"token": req["callback_token"], "params": json.dumps(req["params"])})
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
        _env("ESSEDUM_DATASET_ID", req["dataset_id"]), _env("ESSEDUM_DATASET_VERSION", req["dataset_version"]),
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
    if req["gpus"]:
        limits["nvidia.com/gpu"] = str(req["gpus"])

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
        restart_policy="Never", priority_class_name=priority_class(req["priority"]),
        init_containers=[init], containers=[trainer], volumes=volumes,
        image_pull_secrets=[k.V1LocalObjectReference(name=C.IMAGE_PULL_SECRET)] if C.IMAGE_PULL_SECRET else None)
    if req["node_selector"]:
        pod_spec.node_selector = dict(req["node_selector"])
    if req["gpus"]:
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
